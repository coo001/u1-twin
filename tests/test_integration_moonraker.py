"""Runs Snapmaker's real u1-moonraker against the stand-in Klippy. Skipped unless
U1_MOONRAKER_DIR (checkout) and U1_MOONRAKER_PYTHON (venv python with its deps) are set."""
import asyncio
import json
import os
import socket
import tempfile
import threading
import time
import unittest
import urllib.request

from u1twin import recorder
from u1twin.cli import SAMPLE_BODY, place_sample, prepare_data_dir, start_moonraker
from u1twin.klippy_twin import KlippyTwin
from u1twin.scenarios import SCENARIOS
from u1twin.state import PrinterState
from u1twin.wsclient import WSClient

MR = os.environ.get("U1_MOONRAKER_DIR")
PY = os.environ.get("U1_MOONRAKER_PYTHON")
SHIM = os.environ.get("U1_TWIN_SHIM")


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


@unittest.skipUnless(MR and PY, "set U1_MOONRAKER_DIR and U1_MOONRAKER_PYTHON")
class RealMoonrakerTest(unittest.TestCase):
    SNAPMAKER = False
    SCENARIO = "print_4color"

    @classmethod
    def setUpClass(cls):
        cls.data = tempfile.mkdtemp(prefix="u1t")
        cls.port = free_port()
        uds, conf = prepare_data_dir(cls.data, cls.port, cls.SNAPMAKER)
        state = PrinterState()
        place_sample(cls.data, state)
        cls.twin = KlippyTwin(uds, state, SCENARIOS[cls.SCENARIO](layer_s=0.5), tick=0.1, layer_s=0.5)
        cls.loop = asyncio.new_event_loop()
        cls.thread = threading.Thread(target=cls.loop.run_forever, daemon=True)
        cls.thread.start()
        asyncio.run_coroutine_threadsafe(cls.twin.start(), cls.loop).result(5)
        cls.proc = start_moonraker(MR, cls.data, conf, PY, SHIM)
        deadline = time.time() + 40
        cls.info = {}
        while time.time() < deadline:
            try:
                cls.info = cls.get("/server/info")
                if cls.info.get("klippy_state") == "ready":
                    break
            except OSError:
                pass
            time.sleep(0.5)

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate(); cls.proc.wait(10)
        asyncio.run_coroutine_threadsafe(cls.twin.stop(), cls.loop).result(5)
        cls.loop.call_soon_threadsafe(cls.loop.stop)
        cls.thread.join(5)
        cls.loop.close()

    @classmethod
    def get(cls, path, method="GET"):
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (cls.port, path), method=method)
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read().decode())["result"]

    def test_1_moonraker_reports_klippy_ready(self):
        self.assertTrue(self.info.get("klippy_connected"))
        self.assertEqual(self.info.get("klippy_state"), "ready")
        self.assertEqual(self.info.get("failed_components"), [])
        self.assertEqual(self.info.get("missing_klippy_requirements"), [])

    def test_2_objects_come_through_http(self):
        objs = self.get("/printer/objects/list")["objects"]
        self.assertIn("extruder3", objs)
        self.assertIn("machine_state_manager", objs)
        st = self.get("/printer/objects/query?print_stats&toolhead=extruder")["status"]
        self.assertIn(st["print_stats"]["state"], ("printing", "complete"))
        self.assertTrue(st["toolhead"]["extruder"].startswith("extruder"))

    def test_3_pause_goes_through_moonraker_to_the_twin(self):
        self.get("/printer/print/pause", "POST")
        st = self.get("/printer/objects/query?pause_resume&print_stats")["status"]
        self.assertTrue(st["pause_resume"]["is_paused"])
        methods = [m for m, _ in self.twin.requests]
        self.assertIn("pause_resume/pause", methods)
        print("\nKlippy API calls u1-moonraker made:", sorted(set(methods)),
              "unsupported:", self.twin.unsupported)

    def test_4_metadata_of_the_sample_file_is_served(self):
        deadline = time.time() + 15
        meta = None
        while time.time() < deadline and meta is None:
            try:
                meta = self.get("/server/files/metadata?filename=twin_4color_cube.gcode")
            except OSError:
                time.sleep(0.5)
        self.assertIsNotNone(meta)
        self.assertEqual(meta["slicer"], "SnapmakerOrca")

    def test_5_no_moonraker_warnings(self):
        self.assertEqual(self.get("/server/info").get("warnings"), [])


@unittest.skipUnless(MR and PY, "set U1_MOONRAKER_DIR and U1_MOONRAKER_PYTHON")
class SnapmakerComponentsTest(RealMoonrakerTest):
    """Same server with Snapmaker's own components loaded, then recorded the way an owner would."""
    SNAPMAKER = True
    SCENARIO = "idle"

    def test_1_moonraker_reports_klippy_ready(self):
        super().test_1_moonraker_reports_klippy_ready()
        for name in ("snapmakercloud", "mqtt", "zeroconf"):
            self.assertIn(name, self.info["components"])

    def test_2_objects_come_through_http(self):
        st = self.get("/printer/objects/query?print_task_config&machine_state_manager")["status"]
        self.assertEqual(len(st["print_task_config"]["extruder_map_table"]), 32)
        self.assertEqual(st["machine_state_manager"]["main_state"], 0)

    def test_3_pause_goes_through_moonraker_to_the_twin(self):
        """Record the twin through real u1-moonraker (HTTP + websocket), then compare it with itself."""
        base = "http://127.0.0.1:%d" % self.port
        out = os.path.join(self.data, "self.jsonl")

        def poke():
            time.sleep(1.2)
            self.twin.state.update("toolhead", extruder="extruder2")
        threading.Thread(target=poke, daemon=True).start()
        n, n_ws = recorder.record(base, out, seconds=3, interval=0.5, open_ws=recorder._open_ws)
        self.assertGreaterEqual(n, 3)
        self.assertGreaterEqual(n_ws, 1)
        first, steps = recorder.load(out)
        self.assertIn(("toolhead", {"extruder": "extruder2"}), [(s[1], s[2]) for s in steps])
        tot, rows = recorder.compare(out, out)
        self.assertEqual(tot["keys_real"], tot["keys_both"])
        self.assertEqual(rows, [])
        self.assertEqual(self.twin.gcode_seen, {})      # the recorder sent no G-code
        print("\nself-recording: %d polls, %d websocket notifications, %d objects, %d keys"
              % (n, n_ws, tot["objects_real"], tot["keys_real"]))


@unittest.skipUnless(MR and PY, "set U1_MOONRAKER_DIR and U1_MOONRAKER_PYTHON")
class UploadAndStartTest(RealMoonrakerTest):
    """The core flow of a farm app against an idle twin: upload a file, start it, watch it run."""
    SCENARIO = "idle"
    NAME = "uploaded_by_test.gcode"

    def post(self, path, body=None, headers=None):
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path), data=body or b"",
                                     method="POST", headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read().decode() or "{}")

    def test_2_objects_come_through_http(self):
        st = self.get("/printer/objects/query?print_stats")["status"]
        self.assertEqual(st["print_stats"]["state"], "standby")

    def upload(self, filename):
        body = SAMPLE_BODY.replace("total layer number: 12", "total layer number: 6") \
                          .replace("total layers count = 12", "total layers count = 6").encode()
        b = "u1twinboundary"
        payload = (("--%s\r\nContent-Disposition: form-data; name=\"file\"; filename=\"%s\"\r\n"
                    "Content-Type: application/octet-stream\r\n\r\n" % (b, filename)).encode()
                   + body + ("\r\n--%s--\r\n" % b).encode())
        code, out = self.post("/server/files/upload", payload,
                              {"Content-Type": "multipart/form-data; boundary=" + b})
        self.assertEqual(code, 201, out)
        self.assertEqual(out.get("result", out)["item"]["path"], filename)
        names = [f["path"] for f in self.get("/server/files/list?root=gcodes")]
        self.assertIn(filename, names)
        return len(body)

    def test_3_pause_goes_through_moonraker_to_the_twin(self):
        """Uploading without the print flag leaves the twin idle."""
        self.upload("stored_by_test.gcode")
        status = self.get("/printer/objects/query?print_stats")["status"]
        self.assertEqual(status["print_stats"]["state"], "standby")

    def test_6_a_missing_file_is_refused_with_the_firmware_error(self):
        code, out = self.post("/printer/print/start?filename=not_there.gcode")
        self.assertEqual(code, 400, out)
        self.assertIn("Unable to open file", json.dumps(out))
        self.assertEqual(self.get("/printer/objects/query?print_stats")["status"]["print_stats"]["state"], "standby")

    def test_7_print_start_runs_the_uploaded_file(self):
        size = self.upload(self.NAME)
        meta = self.get("/server/files/metadata?filename=" + self.NAME)
        start, end = meta["gcode_start_byte"], meta["gcode_end_byte"]
        self.assertLess(start, end)
        # The pinned Moonraker initially aliases the job-state snapshot and its
        # subscription cache. A dashboard subscription with an extra object
        # refreshes the cache, so history receives transitions in this flow.
        ws = WSClient("ws://127.0.0.1:%d/websocket" % self.port)
        self.addCleanup(ws.close)
        ws.send_text(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "printer.objects.subscribe",
                                 "params": {"objects": {"display_status": None, "print_stats": None}}}))
        reply = None
        deadline = time.monotonic() + 5
        while reply is None and time.monotonic() < deadline:
            reply = next((msg for msg in map(json.loads, ws.recv_texts()) if msg.get("id") == 1), None)
        self.assertIsNotNone(reply)
        self.assertEqual(reply["result"]["status"]["print_stats"]["state"], "standby")

        code, out = self.post("/printer/print/start?filename=" + self.NAME)
        self.assertEqual((code, out), (200, {"result": "ok"}))
        st = self.get("/printer/objects/query?print_stats&virtual_sdcard")["status"]
        self.assertEqual(st["print_stats"]["filename"], self.NAME)
        self.assertEqual(st["print_stats"]["state"], "printing")
        self.assertEqual(st["virtual_sdcard"]["file_size"], size)
        self.assertEqual(st["virtual_sdcard"]["file_position"], start)
        self.assertEqual(self.twin.jobs_started[0]["layers"], 6)
        # A second start while printing never reaches Klippy: u1-moonraker answers it itself.
        code, out = self.post("/printer/print/start?filename=" + self.NAME)
        self.assertEqual((code, out["result"]["state"]), (200, "error"), out)
        self.assertEqual(len(self.twin.jobs_started), 1)
        deadline = time.monotonic() + 20
        jobs, positions = [], []
        while time.monotonic() < deadline:
            sd = self.get("/printer/objects/query?virtual_sdcard")["status"]["virtual_sdcard"]
            if 0 < sd["progress"] < 1:
                positions.append(sd["file_position"])
                self.assertAlmostEqual((sd["file_position"] - start) / (end - start),
                                       sd["progress"], delta=1 / (end - start))
            jobs = self.get("/server/history/list")["jobs"]
            if jobs and jobs[0]["status"] == "completed":
                break
            time.sleep(0.25)
        self.assertGreaterEqual(len(set(positions)), 2, positions)
        self.assertEqual([(j["filename"], j["status"]) for j in jobs], [(self.NAME, "completed")])
        self.assertEqual(self.get("/printer/objects/query?print_stats")["status"]["print_stats"]["state"], "complete")

    def test_8_proc_stats_answers(self):
        self.assertIn("system_uptime", self.get("/machine/proc_stats"))


if __name__ == "__main__":
    unittest.main()
