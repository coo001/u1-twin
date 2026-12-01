import asyncio
import json
import os
import tempfile
import unittest

from u1twin import recorder
from u1twin.klippy_twin import GcodeError, KlippyTwin, ENDPOINTS
from u1twin.scenarios import SCENARIOS
from u1twin.state import PrinterState, TOOLS


class Client:
    def __init__(self, r, w):
        self.r, self.w, self.n, self.pushed = r, w, 0, []

    async def call(self, method, **params):
        self.n += 1
        self.w.write(json.dumps({"id": self.n, "method": method, "params": params}).encode() + b"\x03")
        await self.w.drain()
        while True:
            msg = json.loads((await asyncio.wait_for(self.r.readuntil(b"\x03"), 2))[:-1])
            if msg.get("id") == self.n:
                return msg
            self.pushed.append(msg)

    async def drain(self, wait=0.05):
        try:
            while True:
                self.pushed.append(json.loads((await asyncio.wait_for(self.r.readuntil(b"\x03"), wait))[:-1]))
        except asyncio.TimeoutError:
            return self.pushed


def with_twin(scenario="idle"):
    def deco(fn):
        def run(self):
            async def go():
                uds = os.path.join(tempfile.mkdtemp(prefix="u1t"), "k.sock")
                twin = KlippyTwin(uds, PrinterState(), SCENARIOS[scenario](), tick=3600)
                await twin.start()
                try:
                    c = Client(*await asyncio.open_unix_connection(uds))
                    try:
                        await fn(self, twin, c)
                    finally:
                        c.w.close()
                        await c.w.wait_closed()
                finally:
                    await twin.stop()
            asyncio.run(go())
        return run
    return deco


class ProtocolTest(unittest.TestCase):
    @with_twin()
    async def test_handshake_like_moonraker(self, twin, c):
        info = (await c.call("info", client_info={"program": "test"}))["result"]
        self.assertEqual(info["state"], "ready")
        self.assertEqual((await c.call("list_endpoints"))["result"]["endpoints"], ENDPOINTS)
        objs = (await c.call("objects/list"))["result"]["objects"]
        for need in ["virtual_sdcard", "display_status", "pause_resume", "machine_state_manager"] + TOOLS:
            self.assertIn(need, objs)
        cfg = (await c.call("objects/query", objects={"configfile": None}))["result"]["status"]
        self.assertIn("path", cfg["configfile"]["config"]["virtual_sdcard"])

    @with_twin()
    async def test_unknown_endpoint_is_an_error_and_counted(self, twin, c):
        msg = await c.call("no/such")
        self.assertEqual(msg["error"]["error"], "WebRequestError")
        self.assertEqual(twin.unsupported, {"no/such": 1})

    @with_twin("print_4color")
    async def test_subscription_sends_only_changes(self, twin, c):
        first = await c.call("objects/subscribe", objects={"print_stats": None, "toolhead": ["extruder"]},
                             response_template={"method": "process_status_update"})
        self.assertEqual(first["result"]["status"]["print_stats"]["state"], "standby")
        twin.advance(0.0); twin.push_status()
        twin.push_status()                      # nothing changed: nothing more is sent
        twin.advance(1.0); twin.push_status()
        pushed = await c.drain()
        self.assertEqual(len(pushed), 2)
        self.assertEqual(pushed[0]["method"], "process_status_update")
        self.assertEqual(pushed[0]["params"]["status"]["print_stats"]["state"], "printing")
        self.assertEqual(pushed[1]["params"]["status"]["toolhead"], {"extruder": "extruder1"})
        self.assertNotIn("state", pushed[1]["params"]["status"]["print_stats"])

    @with_twin("print_4color")
    async def test_all_four_tools_used_and_print_completes(self, twin, c):
        seen = set()
        for _ in range(40):
            twin.advance(0.5)
            seen.add(twin.state.objects["toolhead"]["extruder"])
        self.assertEqual(seen, set(TOOLS))
        self.assertEqual(twin.state.objects["print_stats"]["state"], "complete")
        self.assertEqual(twin.state.objects["virtual_sdcard"]["progress"], 1.0)

    @with_twin("filament_runout")
    async def test_runout_pauses_and_clock_stops(self, twin, c):
        await c.call("gcode/subscribe_output", response_template={"method": "process_gcode_response"})
        for _ in range(30):
            twin.advance(0.5)
        st = twin.state.objects
        self.assertFalse(st["filament_motion_sensor e2_filament"]["filament_detected"])
        self.assertEqual(st["print_stats"]["state"], "paused")
        self.assertLess(twin.clock, 6.5)
        msgs = [m["params"]["response"] for m in await c.drain()]
        self.assertIn("!! filament runout on e2", msgs)

    @with_twin("print_4color")
    async def test_pause_resume_cancel_via_gcode(self, twin, c):
        twin.advance(2.0)
        await c.call("gcode/script", script="PAUSE")
        at = twin.clock
        twin.advance(5.0)
        self.assertEqual(twin.clock, at)
        await c.call("pause_resume/resume")
        twin.advance(1.0)
        self.assertEqual(twin.state.objects["print_stats"]["state"], "printing")
        await c.call("gcode/script", script="M104 T2 S245\nCANCEL_PRINT")
        self.assertEqual(twin.state.objects["extruder2"]["target"], 245.0)
        self.assertEqual(twin.state.objects["print_stats"]["state"], "cancelled")

    @with_twin("klippy_shutdown")
    async def test_shutdown_is_reported_by_info(self, twin, c):
        for _ in range(10):
            twin.advance(0.5)
        self.assertEqual((await c.call("info"))["result"]["state"], "shutdown")


class RecorderTest(unittest.TestCase):
    def test_refuses_anything_but_read_only_paths(self):
        for path in ("/printer/gcode/script?script=M112", "/printer/print/start", "/server/files/upload"):
            with self.assertRaises(ValueError):
                recorder._get("http://127.0.0.1:1", path)

    def test_record_redacts_and_replay_round_trips(self):
        t = [0.0]
        samples = iter([{"print_stats": {"state": "printing", "filename": "secret_part.gcode"},
                         "toolhead": {"extruder": "extruder"}},
                        {"print_stats": {"state": "printing", "filename": "secret_part.gcode"},
                         "toolhead": {"extruder": "extruder3"}}])

        def get(base, path):
            self.assertTrue(path.startswith(recorder.READ_ONLY_PATHS))
            if path == "/server/info":
                return {"klippy_state": "ready"}
            if path == "/printer/info":
                return {"hostname": "my-u1", "state": "ready"}
            if path == "/printer/objects/list":
                return {"objects": ["print_stats", "toolhead"]}
            return {"status": next(samples)}

        out = os.path.join(tempfile.mkdtemp(), "r.jsonl")
        n = recorder.record("http://x", out, seconds=1, interval=1, get=get,
                            clock=lambda: t[0], sleep=lambda s: t.__setitem__(0, t[0] + s))
        self.assertEqual(n, (2, 0))
        with open(out) as f:
            text = f.read()
        self.assertNotIn("secret_part", text)
        self.assertNotIn("my-u1", text)
        first, steps = recorder.load(out)
        self.assertEqual(first["toolhead"]["extruder"], "extruder")
        self.assertEqual(steps, [(1.0, "toolhead", {"extruder": "extruder3"}, None)])

    def test_recorder_takes_websocket_notifications_and_replays_them_in_order(self):
        t = [0.0]
        st = {"print_stats": {"state": "printing"}, "toolhead": {"extruder": "extruder"}}

        def get(base, path):
            if path.startswith("/printer/objects/list"):
                return {"objects": ["print_stats", "toolhead"]}
            return {"status": st} if "query" in path else {}

        class FakeWS:
            def __init__(self):
                self.batches = [[json.dumps({"method": "notify_proc_stat_update", "params": [{}]}),
                                 json.dumps({"method": "notify_gcode_response", "params": ["// loading benchy_v2.gcode"]}),
                                 json.dumps({"method": "notify_status_update",
                                             "params": [{"toolhead": {"extruder": "extruder2"}}, 12.5]}),
                                 json.dumps({"id": 1, "result": {}})]]

            def recv_texts(self, wait):
                t[0] += wait
                return self.batches.pop(0) if self.batches else []

            def close(self):
                pass
        out = os.path.join(tempfile.mkdtemp(), "r.jsonl")
        n = recorder.record("http://x", out, seconds=1, interval=1, get=get, clock=lambda: t[0],
                            sleep=lambda s: t.__setitem__(0, t[0] + s), open_ws=lambda base, names: FakeWS())
        self.assertEqual(n[1], 2)          # proc_stat noise and RPC replies are not recorded
        with open(out) as f:
            self.assertNotIn("benchy_v2", f.read())   # file names are stripped from gcode text too
        first, steps = recorder.load(out)
        self.assertEqual([(s[1], s[2], s[3]) for s in steps],
                         [("webhooks", {}, "// loading <file>"), ("toolhead", {"extruder": "extruder2"}, None)])

    def test_recorder_refuses_other_websocket_methods(self):
        self.assertIn("printer.objects.subscribe", recorder.ws_request("printer.objects.subscribe", {}))
        for method in ("printer.gcode.script", "printer.print.pause", "machine.reboot", "server.files.delete_file"):
            with self.assertRaises(ValueError):
                recorder.ws_request(method, {})

    def test_websocket_frames_round_trip(self):
        from u1twin.wsclient import encode_frame, decode_frames
        for size in (5, 300, 70000):
            payload = bytes(range(256)) * (size // 256) + b"x" * (size % 256)
            frames, rest = decode_frames(encode_frame(payload) + b"\x81")
            self.assertEqual(frames, [(True, 1, payload)])
            self.assertEqual(rest, b"\x81")

    def test_compare_reports_missing_keys(self):
        d = tempfile.mkdtemp()

        def write(name, status):
            p = os.path.join(d, name)
            with open(p, "w") as f:
                f.write(json.dumps({"t": 0, "kind": "status", "data": status}) + "\n")
            return p
        real = write("real.jsonl", {"print_stats": {"state": "standby", "filename": ""}, "purifier": {"speed": 0}})
        twin = write("twin.jsonl", {"print_stats": {"state": "standby", "extra": 1}})
        tot, rows = recorder.compare(real, twin)
        self.assertEqual((tot["objects_real"], tot["objects_both"], tot["keys_real"], tot["keys_both"]), (2, 1, 3, 1))
        self.assertIn(("purifier", "-", "MISSING in twin"), rows)
        self.assertIn(("print_stats", "filename", "MISSING in twin"), rows)
        self.assertIn("| status keys on the real U1 | 3 |", recorder.compare_markdown(real, twin))

    def test_u1_values_match_the_public_firmware_files(self):
        """Check selected printer.cfg values and the full U1 print task defaults."""
        root = os.environ.get("U1_KLIPPER_DIR")
        if not root:
            self.skipTest("set U1_KLIPPER_DIR")
        import ast
        with open(os.path.join(root, "lava", "printer.cfg")) as f:
            cfg = f.read().splitlines()
        for line_no, text in ((109, "max_velocity: 500"), (110, "max_accel: 20000"), (115, "max_physical_extruder_num: 4"),
                              (128, "position_max: 271"), (149, "position_max: 335"), (171, "position_max: 275"),
                              (234, "max_temp: 100"), (672, "nozzle_diameter: 0.400"), (689, "max_temp: 300")):
            self.assertEqual(cfg[line_no - 1].strip(), text)
        with open(os.path.join(root, "klippy", "extras", "print_task_config.py")) as f:
            src = f.read()
        tree = ast.parse(src)
        consts = {"PHYSICAL_EXTRUDER_NUM": 4, "LOGICAL_EXTRUDER_NUM": 32, "ENTANGLE_SENSITIVITY_MEDIUM": "medium"}
        node = [n for n in tree.body if isinstance(n, ast.Assign) and n.targets[0].id == "DEFAULT_PRINT_TASK_CONFIG"][0]
        default = eval(compile(ast.Expression(node.value), "x", "eval"), consts)
        from u1twin.state import default_print_task_config
        self.assertEqual(default_print_task_config(), default)

    def test_firmware_restart_returns_to_power_on_state(self):
        twin = KlippyTwin(os.path.join(tempfile.mkdtemp(prefix="u1t"), "c", "k.sock"), PrinterState(),
                          SCENARIOS["klippy_shutdown"]())
        twin.advance(10)
        self.assertEqual(twin.state.objects["webhooks"]["state"], "shutdown")
        twin._gcode("FIRMWARE_RESTART")
        self.assertEqual(twin.state.objects["webhooks"]["state"], "ready")
        self.assertEqual(twin.state.objects["print_stats"]["state"], "standby")
        self.assertEqual(twin.calls_summary()["restarts"], 1)

    def test_trace_counts_calls_from_a_moonraker_log(self):
        from u1twin import trace
        p = os.path.join(tempfile.mkdtemp(), "m.log")
        with open(p, "w") as f:
            f.write("x [application.py:log_request()] - 200 GET /printer/objects/query?print_stats&webhooks (127.0.0.1) [u] 1ms\n"
                    "x [application.py:log_request()] - 404 GET /server/files/metadata?filename=a.gcode (127.0.0.1) [u] 1ms\n"
                    "x [application.py:log_request()] - 101 GET /websocket (127.0.0.1) [u] 1ms\n"
                    'x [common.py:_log_request()] - TransportType.WEBSOCKET Received::{"method": "camera.start_monitor", "params": {}}\n')
        calls = trace.parse(p)
        self.assertEqual(calls[("HTTP", "GET /printer/objects/query", "objects: print_stats, webhooks")], {"200": 1})
        self.assertIn("NOT supported (HTTP 404)", trace.table(calls))
        self.assertIn("camera.start_monitor", trace.table(calls))


class JobStartTest(unittest.TestCase):
    """An app starts a job the way U1 Print Hub does: head map, used heads, SDCARD_PRINT_FILE."""

    def _twin(self, body="; total layer number: 5\nG28\n", name="job.gcode", **kw):
        d = tempfile.mkdtemp(prefix="u1t")
        with open(os.path.join(d, name), "w") as f:
            f.write(body)
        return KlippyTwin(os.path.join(d, "k.sock"), PrinterState(gcodes_path=d), [], tick=3600, **kw), len(body)

    def test_start_reads_size_and_layers_from_the_file_and_uses_the_mapped_heads(self):
        twin, size = self._twin()
        twin._gcode("SET_PRINT_EXTRUDER_MAP CONFIG_EXTRUDER=0 MAP_EXTRUDER=1\n"
                    "SET_PRINT_EXTRUDER_MAP CONFIG_EXTRUDER=1 MAP_EXTRUDER=3\n"
                    "SET_PRINT_USED_EXTRUDERS EXTRUDERS=1,3\n"
                    "SET_PRINT_PREFERENCES BED_LEVEL=0 FLOW_CALIBRATE=0 TIME_LAPSE_CAMERA=0 END_UNLOAD_FILAMENT=[0,1,0,0]")
        cfg = twin.state.objects["print_task_config"]
        self.assertEqual(cfg["extruder_map_table"][:2], [1, 3])
        self.assertEqual(cfg["reprint_info"]["extruder_map_table"][:2], [1, 3])
        self.assertEqual(cfg["extruders_used"], [False, True, False, True])
        self.assertEqual(cfg["end_unload_filament"], [False, True, False, False])
        twin._gcode('SDCARD_PRINT_FILE FILENAME="job.gcode"')
        o = twin.state.objects
        self.assertEqual(o["print_stats"]["state"], "printing")
        self.assertEqual(o["print_stats"]["filename"], "job.gcode")
        self.assertEqual(o["virtual_sdcard"]["file_size"], size)
        self.assertEqual(o["print_task_config"]["extruders_used"], [False, True, False, True])  # kept
        self.assertEqual(o["print_task_config"]["filament_exist"], [True] * 4)
        seen = set()
        for _ in range(5):
            twin.advance(1.0)
            seen.add(o["toolhead"]["extruder"])
        self.assertEqual(seen, {"extruder1", "extruder3"})
        self.assertEqual(o["print_stats"]["info"], {"total_layer": 5, "current_layer": 5})
        twin.advance(1.0)
        self.assertEqual(o["print_stats"]["state"], "complete")
        self.assertEqual(twin.jobs_started[0]["layers"], 5)
        self.assertEqual(twin.gcode_unsimulated, {})

    def test_errors_are_the_firmware_texts(self):
        twin, _ = self._twin()
        with self.assertRaises(GcodeError) as e:
            twin._gcode('SDCARD_PRINT_FILE FILENAME="nope.gcode"')
        self.assertIn("Unable to open file", str(e.exception))
        self.assertEqual(twin.state.objects["print_stats"]["state"], "standby")
        twin._gcode('SDCARD_PRINT_FILE FILENAME="/JOB.GCODE"')      # leading slash, case-insensitive
        with self.assertRaises(GcodeError) as e:
            twin._gcode('SDCARD_PRINT_FILE FILENAME="job.gcode"')
        self.assertIn("SD busy", str(e.exception))
        with self.assertRaises(GcodeError) as e:
            twin._gcode("SET_PRINT_USED_EXTRUDERS EXTRUDERS=0")
        self.assertIn("during printing", str(e.exception))
        twin._gcode("CANCEL_PRINT")
        twin._gcode('SDCARD_PRINT_FILE FILENAME="job.gcode"')       # a cancelled job can be started again
        self.assertEqual(len(twin.jobs_started), 2)

    def test_started_job_can_follow_the_runout_scenario_and_long_files_are_compressed(self):
        twin, _ = self._twin(body="; total layers count = 600\nG28\n", on_start="filament_runout", max_job_s=60)
        twin._gcode('SDCARD_PRINT_FILE_WITH_PARAMETERS FILENAME="job.gcode"')
        for _ in range(12):
            twin.advance(0.1)
        o = twin.state.objects
        self.assertEqual(o["print_stats"]["state"], "paused")
        self.assertEqual(o["print_stats"]["info"]["total_layer"], 600)
        self.assertFalse(o["filament_motion_sensor e2_filament"]["filament_detected"])
        with self.assertRaisesRegex(GcodeError, "SD busy"):
            twin._gcode('SDCARD_PRINT_FILE FILENAME="job.gcode"')

    def test_print_start_resolves_nested_names_and_requires_a_local_gcode_file(self):
        twin, _ = self._twin()
        root = twin.state.gcodes_path
        folder = os.path.join(root, "batch 1")
        os.mkdir(folder)
        os.rename(os.path.join(root, "job.gcode"), os.path.join(folder, "part.gcode"))
        with tempfile.NamedTemporaryFile(suffix=".gcode") as outside:
            os.symlink(outside.name, os.path.join(root, "outside.gcode"))
            with self.assertRaisesRegex(GcodeError, "Unable to open file"):
                twin._gcode('SDCARD_PRINT_FILE FILENAME="outside.gcode"')
        twin._gcode('SDCARD_PRINT_FILE FILENAME="batch 1/PART.GCODE"')
        self.assertEqual(twin.state.objects["print_stats"]["filename"], "batch 1/part.gcode")

    @with_twin()
    async def test_new_subscription_replaces_previous_one_on_same_socket(self, twin, c):
        await c.call("objects/subscribe", objects={"toolhead": None}, response_template={"method": "old"})
        await c.call("objects/subscribe", objects={"print_stats": None}, response_template={"method": "new"})
        twin.state.update("toolhead", extruder="extruder2")
        twin.state.update("print_stats", state="printing")
        twin.push_status()
        pushed = await c.drain()
        self.assertEqual([msg["method"] for msg in pushed], ["new"])
        self.assertEqual(pushed[0]["params"]["status"], {"print_stats": {"state": "printing"}})

    @with_twin()
    async def test_failed_start_reaches_the_client_as_a_klippy_error(self, twin, c):
        await c.call("gcode/subscribe_output", response_template={"method": "process_gcode_response"})
        msg = await c.call("gcode/script", script='SDCARD_PRINT_FILE FILENAME="missing.gcode"')
        self.assertEqual(msg["error"]["error"], "WebRequestError")
        self.assertIn("0001-0531-0000-0004", msg["error"]["message"])
        self.assertEqual(twin.unsupported, {})
        self.assertTrue(any(m.get("params", {}).get("response", "").startswith("!! ") for m in c.pushed))


if __name__ == "__main__":
    unittest.main()
