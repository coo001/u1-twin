"""Attach a real app to the twin, drive the app's own API, and write what it called.

Pass the U1 Print Hub checkout or the Moontop executable as app_path.
The app talks to a temporary u1-moonraker process over loopback.
"""
import argparse
import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from u1twin import trace                                    # noqa: E402
from u1twin.cli import SAMPLE_BODY, prepare_data_dir, sample_steps, start_moonraker  # noqa: E402
from u1twin.klippy_twin import KlippyTwin                   # noqa: E402
from u1twin.state import PrinterState                       # noqa: E402


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def http(url, method="GET", body=None, timeout=8):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode() or "null")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:200]


def wait(fn, seconds, step=0.5):
    end = time.time() + seconds
    while time.time() < end:
        try:
            v = fn()
            if v:
                return v
        except OSError:
            pass
        time.sleep(step)
    return None


class Rig:
    """twin + real u1-moonraker, one scenario."""

    def __init__(self, args, scenario, layer_s=2.0):
        self.data = tempfile.mkdtemp(prefix="u1c")
        self.port = free_port()
        uds, conf = prepare_data_dir(self.data, self.port, args.snapmaker)
        state = PrinterState()
        steps = sample_steps(self.data, state, scenario, layer_s=layer_s)
        self.twin = KlippyTwin(uds, state, steps, tick=0.1)
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        asyncio.run_coroutine_threadsafe(self.twin.start(), self.loop).result(5)
        self.proc = start_moonraker(args.moonraker, self.data, conf, args.python, args.shim, verbose=True)
        self.base = "http://127.0.0.1:%d" % self.port
        self.logpath = os.path.join(self.data, "logs", "moonraker.log")
        try:
            def ready_info():
                code, body = http(self.base + "/server/info?u1twin_probe=ready")
                if code == 200 and body["result"]["klippy_state"] == "ready":
                    return body["result"]

            self.info = wait(ready_info, 40)
            if not self.info:
                raise RuntimeError("u1-moonraker did not reach klippy_state ready")
        except BaseException:
            self.stop()
            raise

    def stop(self):
        try:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        finally:
            asyncio.run_coroutine_threadsafe(self.twin.stop(), self.loop).result(5)
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.thread.join(5)
            self.loop.close()

    def app_calls(self):
        calls = trace.parse(self.logpath)
        calls.pop(("HTTP", "GET /server/info", "params: u1twin_probe"), None)
        return calls


def run_u1hub(args, scenario, flow):
    rig = Rig(args, scenario)
    hub_dir = tempfile.mkdtemp(prefix="u1hub")
    hub_port = free_port()
    with open(os.path.join(hub_dir, "config.json"), "w") as f:
        json.dump({"gcodeFolder": os.path.join(hub_dir, "gcode"), "port": hub_port,
                   "printers": [{"name": "U1 Twin", "url": rig.base, "type": "u1"}]}, f)
    os.makedirs(os.path.join(hub_dir, "gcode"), exist_ok=True)
    with open(os.path.join(hub_dir, "gcode", SEND_NAME), "w") as f:   # header-only fixture, not sliced output
        f.write(SAMPLE_BODY)
    env = dict(os.environ, U1HUB_DIR=hub_dir, U1HUB_PORT=str(hub_port))
    hub = "http://127.0.0.1:%d" % hub_port
    results = []
    app = None
    try:
        with open(os.path.join(hub_dir, "hub.out"), "w") as log:
            app = subprocess.Popen(["node", os.path.join(args.app_path, "server.js")], cwd=args.app_path,
                                   env=env, stdout=log, stderr=subprocess.STDOUT)
        def fleet():
            code, body = http(hub + "/api/fleet")
            if code != 200:
                return None
            ps = body if isinstance(body, list) else (body or {}).get("printers", [])
            return ps[0] if ps else None

        def check(name, fn, seconds=25):
            got = wait(fn, seconds)
            results.append((scenario, name, bool(got)))
            return got
        check("app lists the twin as online", lambda: (fleet() or {}).get("online"))
        flow(check, fleet, hub, rig)
        time.sleep(2)
    finally:
        try:
            if app is not None:
                app.terminate()
                try:
                    app.wait(10)
                except subprocess.TimeoutExpired:
                    app.kill()
                    app.wait()
        finally:
            rig.stop()
    return results, rig


def flow_print(check, fleet, hub, rig):
    check("app shows state 'printing'", lambda: (fleet() or {}).get("state") == "printing")
    check("app shows progress above 0", lambda: ((fleet() or {}).get("progress") or 0) > 0)
    code, _ = http(hub + "/api/printctl", "POST", {"printer": 0, "action": "pause"})
    check("pause from the app is accepted (HTTP 200)", lambda: code == 200, 1)
    check("app shows state 'paused'", lambda: (fleet() or {}).get("state") == "paused")
    check("twin received PAUSE", lambda: rig.twin.gcode_seen.get("PAUSE"), 1)
    code, _ = http(hub + "/api/printctl", "POST", {"printer": 0, "action": "resume"})
    check("app shows state 'printing' after resume", lambda: (fleet() or {}).get("state") == "printing")
    check("app shows state 'complete' at the end", lambda: (fleet() or {}).get("state") == "complete", 60)


def flow_runout(check, fleet, hub, rig):
    check("app shows state 'paused' after the runout", lambda: (fleet() or {}).get("state") == "paused", 40)
    http(hub + "/api/printctl", "POST", {"printer": 0, "action": "cancel"})
    check("app API reports state 'cancelled' after cancel", lambda: (fleet() or {}).get("state") == "cancelled")


def flow_shutdown(check, fleet, hub, rig):
    check("app shows state 'error' after the shutdown", lambda: (fleet() or {}).get("state") == "error", 40)
    http(hub + "/api/printctl", "POST", {"printer": 0, "action": "restart"})
    check("twin restarted on the app's firmware restart", lambda: rig.twin.restarts > 0, 10)
    check("app shows the printer ready again (state 'standby')", lambda: (fleet() or {}).get("state") == "standby", 40)


SEND_NAME = "twin_sent_from_app.gcode"


def flow_send(check, fleet, hub, rig):
    """The app's own 'send to printer and start': upload, head mapping macros, SDCARD_PRINT_FILE."""
    code, body = http(hub + "/api/print", "POST",
                      {"file": SEND_NAME, "printer": 0, "start": True, "map": {"0": 1, "1": 3}})
    job = (body or {}).get("jobId") if isinstance(body, dict) else None
    check("app accepts 'send and start' (HTTP 200, job id)", lambda: code == 200 and job, 1)

    def status():
        return http(hub + "/api/print-status?job=%s" % job)[1]
    done = check("app reports the send finished without an error",
                 lambda: (lambda s: isinstance(s, dict) and s.get("done") and not s.get("error") and s)(status()), 40)
    if not done:
        print("print-status:", status())
    check("file is on the twin (u1-moonraker accepted the upload)",
          lambda: os.path.exists(os.path.join(rig.data, "gcodes", SEND_NAME)), 2)
    check("twin received the head map the app chose (T0->head 1, T1->head 3)",
          lambda: rig.twin.state.objects["print_task_config"]["extruder_map_table"][:2] == [1, 3], 2)
    check("twin started the uploaded file",
          lambda: [j["filename"] for j in rig.twin.jobs_started] == [SEND_NAME], 5)
    check("app shows state 'printing' for the file it sent",
          lambda: (lambda p: p.get("state") == "printing" and SEND_NAME in json.dumps(p))(fleet() or {}))
    check("app shows state 'complete' at the end", lambda: (fleet() or {}).get("state") == "complete", 60)


def run_moontop(args, scenario, _flow):
    rig = Rig(args, scenario)
    results = []
    try:
        env = dict(os.environ, XDG_CONFIG_HOME=rig.data, XDG_STATE_HOME=rig.data)
        env.pop("MOONRAKER_API_KEY", None)

        def run(command, *arguments):
            return subprocess.run([args.app_path, command, "-host", "127.0.0.1:%d" % rig.port, *arguments],
                                  env=env, capture_output=True, text=True, timeout=20)

        def dump():
            result = run("dump", "-prefix", "print_stats")
            if result.returncode != 0:
                return {}
            return json.loads(result.stdout).get("print_stats", {})

        def check(name, value):
            results.append((scenario, name, bool(value)))

        check("moontop dump reports standby", dump().get("state") == "standby")
        with tempfile.TemporaryDirectory(prefix="moontop", dir=rig.data) as files:
            filename = "twin_moontop.gcode"
            sample = os.path.join(files, filename)
            with open(sample, "w") as f:
                f.write(SAMPLE_BODY)
            uploaded = run("upload", "-dir", "staged", sample)
            check("moontop upload reports success", uploaded.returncode == 0 and "uploaded staged/" in uploaded.stdout)
            with open(sample, "rb") as local:
                staged = os.path.join(rig.data, "gcodes", "staged", filename)
                check("the uploaded file is present", os.path.isfile(staged) and os.path.getsize(staged) == len(local.read()))
            check("upload alone leaves the printer idle", dump().get("state") == "standby" and not rig.twin.jobs_started)
            started = run("print", "-dir", "jobs", sample)
        check("moontop print reports it started", started.returncode == 0 and ", printing" in started.stdout)
        job_name = "jobs/" + filename
        check("the twin started the nested upload", [j["filename"] for j in rig.twin.jobs_started] == [job_name])
        state = dump()
        check("moontop dump reports that file printing", state.get("state") == "printing" and state.get("filename") == job_name)
        check("moontop dump reports completion", wait(lambda: dump().get("state") == "complete", 35, step=1))
    finally:
        rig.stop()
    return results, rig


FLOWS = {"u1hub": [("print_4color", flow_print), ("filament_runout", flow_runout),
                   ("klippy_shutdown", flow_shutdown), ("idle", flow_send)],
         "moontop": [("idle", None)]}
RUNNERS = {"u1hub": run_u1hub, "moontop": run_moontop}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("app", choices=sorted(FLOWS))
    ap.add_argument("app_path", help="U1 Print Hub checkout or Moontop executable")
    ap.add_argument("--moonraker", required=True)
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument("--shim")
    ap.add_argument("--snapmaker", action="store_true")
    ap.add_argument("--app-version", default="")
    ap.add_argument("--out", required=True)
    ap.add_argument("--keep-log", help="copy the last raw moonraker.log here (debugging)")
    args = ap.parse_args()
    args.app_path = os.path.abspath(args.app_path)
    all_results, calls, summary = [], {}, {}
    for scenario, flow in FLOWS[args.app]:
        results, rig = RUNNERS[args.app](args, scenario, flow)
        info = rig.info
        print(scenario, "components:", len(info["components"]), "failed:", info["failed_components"],
              "warnings:", len(info.get("warnings", [])),
              "snapmaker:", [c for c in info["components"] if c in ("snapmakercloud", "mqtt", "zeroconf")])
        all_results += results
        trace.merge(calls, rig.app_calls())
        trace.merge_summary(summary, rig.twin.calls_summary())
        if args.keep_log:
            import shutil; shutil.copy(rig.logpath, args.keep_log)
    md = trace.compat_markdown(args.app, args.app_version, all_results, calls, summary, args.snapmaker)
    with open(args.out, "w") as f:
        f.write(md)
    passed = sum(1 for r in all_results if r[2])
    print("%d/%d flow checks passed, report: %s" % (passed, len(all_results), args.out))
    return 0 if passed == len(all_results) else 1


if __name__ == "__main__":
    sys.exit(main())
