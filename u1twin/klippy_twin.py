"""A stand-in Klippy that speaks the Klippy API (JSON + 0x03 over a Unix socket).

Snapmaker's u1-moonraker connects here exactly as it connects to klippy.sock on a
real U1, so every HTTP/websocket answer an app sees is produced by Snapmaker's code.
Protocol reference: u1-klipper klippy/webhooks.py.
"""
import asyncio
import json
import os
import re
import time

from . import __version__
from .scenarios import SCENARIOS, loaded_filament
from .state import PrinterState, TOOLS, U1_KLIPPER_COMMIT

# Error texts copied from u1-klipper klippy/extras/virtual_sdcard.py:321,328,503 and
# klippy/extras/print_task_config.py:543,732,820.
ERR_SD_BUSY = '{"coded": "0001-0531-0000-0001", "msg":"SD busy", "action": "none"}'
ERR_BAD_NAME = ('{"coded": "0003-0531-0000-0028", "msg":"Confirm whether the filename is legal, '
                'for example, it cannot contain # ", "action": "none"}')
ERR_OPEN = '{"coded": "0001-0531-0000-0004", "msg":"Unable to open file", "action": "none"}'
ERR_MAP_PRINTING = "[print_task_config] not allowed to set extruder map during printing!"
ERR_USED_PRINTING = "[print_task_config] not allow to set used_extruders during printing!"
ERR_PREF_PRINTING = "[print_task_config] not allow to set preferences during printing!"
PREFERENCES = {"BED_LEVEL": "auto_bed_leveling", "FLOW_CALIBRATE": "flow_calibrate",
               "SHAPER_CALIBRATE": "shaper_calibrate", "TIME_LAPSE_CAMERA": "time_lapse_camera",
               "AUTO_REPLENISH_FILAMENT": "auto_replenish_filament",
               "REPLENISH_IGNORE_COLOR": "replenish_ignore_color",
               "FILAMENT_ENTANGLE_DETECT": "filament_entangle_detect", "END_LED_TURN_OFF": "end_led_turn_off"}
LOCKED_PREFERENCES = ("BED_LEVEL", "FLOW_CALIBRATE", "SHAPER_CALIBRATE", "TIME_LAPSE_CAMERA", "END_UNLOAD_FILAMENT")


class GcodeError(Exception):
    """Klippy answers a failed gcode/script with a WebRequestError carrying the command's message."""


def gcode_params(line):
    """KEY=value and KEY="value with spaces" pairs of an extended G-code command."""
    return {k.upper(): (q if q else v) for k, q, v in re.findall(r'(\w+)=(?:"((?:[^"\\]|\\.)*)"|(\S+))', line)}


def read_job_file(path):
    """Read the job size, layer count and Moonraker's reported G-code bounds."""
    # Match the pinned metadata extractor's 1 MiB windows and G/M command patterns.
    # Clients use these bounds to turn virtual_sdcard.file_position into progress.
    limit = 1024 * 1024
    with open(path, encoding="utf-8", errors="replace") as f:
        size = os.fstat(f.fileno()).st_size
        header = f.read(limit)
        if size > 2 * limit:
            f.seek(size - limit)
            footer = f.read(limit)
        elif size > limit:
            footer = header[size - 2 * limit:] + f.read(limit)
        else:
            footer = header
    layers = re.search(r"^; *total layers? (?:number|count) *[:=] *([0-9]{1,9})(?![0-9])",
                       header + "\n" + footer, re.M)
    first = re.search(r"\n[MG]\d+\s.*\n", header)
    last = re.search(r"\n.*\s\d+[MG]\n", footer[::-1])
    start, end = (first.start() if first else 0), (size - last.start() if last else 0)
    bounds = (start, end) if 0 <= start < end <= size else (0, size)
    return size, (int(layers.group(1)) if layers else None), bounds

ENDPOINTS = ["info", "emergency_stop", "list_endpoints", "objects/list", "objects/query",
             "objects/subscribe", "gcode/script", "gcode/subscribe_output", "gcode/restart",
             "gcode/firmware_restart", "register_remote_method",
             "pause_resume/pause", "pause_resume/resume", "pause_resume/cancel"]


class KlippyTwin:
    def __init__(self, uds_path, state=None, steps=None, tick=0.25, on_start="print_4color",
                 layer_s=1.0, max_job_s=60.0):
        # on_start: the scenario a job follows when an app starts it (SDCARD_PRINT_FILE).
        self.on_start, self.layer_s, self.max_job_s = on_start, layer_s, max_job_s
        self.jobs_started = []
        self.uds_path = uds_path
        self.state = state or PrinterState()
        self.steps = sorted(steps or [], key=lambda s: s[0])
        self.tick = tick
        self.clients = {}       # writer -> {"status": (wanted, template), "gcode": template}
        self.requests = []      # (method, params) log, used by tests and the coverage report
        self.unsupported = {}   # method -> count
        self.gcode_seen = {}    # gcode command -> count
        self.gcode_unsimulated = {}
        self.restarts = 0
        self.config_file = os.path.join(os.path.dirname(os.path.dirname(uds_path)), "config", "printer.cfg")
        self._server = None
        self._task = None
        self.clock = 0.0

    def eventtime(self):
        return time.monotonic()

    async def start(self):
        if os.path.exists(self.uds_path):
            os.unlink(self.uds_path)
        os.makedirs(os.path.dirname(self.uds_path), exist_ok=True)
        self._server = await asyncio.start_unix_server(self._handle, path=self.uds_path)
        self._task = asyncio.ensure_future(self._run())

    async def stop(self):
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        if self._server:
            self._server.close()
        writers = list(self.clients)
        for w in writers:
            w.close()
        await asyncio.gather(*(w.wait_closed() for w in writers), return_exceptions=True)
        if self._server:
            await self._server.wait_closed()
        if os.path.exists(self.uds_path):
            os.unlink(self.uds_path)

    # ---- wire ----
    def _send(self, writer, obj):
        if not writer.is_closing():
            writer.write(json.dumps(obj, separators=(",", ":")).encode() + b"\x03")

    async def _handle(self, reader, writer):
        self.clients[writer] = {"status": None, "gcode": None}
        buf = b""
        try:
            while True:
                data = await reader.read(4096)
                if not data:
                    break
                buf += data
                *msgs, buf = buf.split(b"\x03")
                for raw in msgs:
                    if raw.strip():
                        self._dispatch(writer, raw)
                await writer.drain()
        except (ConnectionError, asyncio.CancelledError):
            pass
        finally:
            self.clients.pop(writer, None)
            self.state.unsubscribe(writer)
            writer.close()

    def _dispatch(self, writer, raw):
        try:
            req = json.loads(raw)
        except ValueError:
            return
        rid, method, params = req.get("id"), req.get("method"), req.get("params", {}) or {}
        self.requests.append((method, params))
        try:
            result = self._call(writer, method, params)
        except GcodeError as e:
            if rid is not None:
                self._send(writer, {"id": rid, "error": {"error": "WebRequestError", "message": str(e)}})
            return
        except KeyError:
            self.unsupported[method] = self.unsupported.get(method, 0) + 1
            if rid is not None:
                self._send(writer, {"id": rid, "error": {
                    "error": "WebRequestError", "message": "webhooks path %s not found" % method}})
            return
        if rid is not None:
            self._send(writer, {"id": rid, "result": result})

    # ---- endpoints ----
    def _call(self, writer, method, params):
        st = self.state
        if method == "info":
            wh = st.objects["webhooks"]
            return {"state": wh["state"], "state_message": wh["state_message"], "hostname": "u1-twin",
                    "klipper_path": "/home/lava/klipper", "python_path": "/usr/bin/python3",
                    "process_id": os.getpid(), "user_id": os.getuid(), "group_id": os.getgid(),
                    "log_file": "/tmp/klippy.log", "config_file": self.config_file,
                    "software_version": "u1twin-%s (u1-klipper %s)" % (__version__, U1_KLIPPER_COMMIT[:7]),
                    "cpu_info": "U1 Twin (simulated)"}
        if method == "list_endpoints":
            return {"endpoints": list(ENDPOINTS)}
        if method == "objects/list":
            return {"objects": st.names()}
        if method == "objects/query":
            return {"eventtime": self.eventtime(), "status": st.query(params.get("objects", {}))}
        if method == "objects/subscribe":
            wanted = params.get("objects", {})
            self.clients[writer]["status"] = (wanted, params.get("response_template", {}))
            st.diff(writer, wanted)
            return {"eventtime": self.eventtime(), "status": st.query(wanted)}
        if method == "gcode/subscribe_output":
            self.clients[writer]["gcode"] = params.get("response_template", {})
            return {}
        if method == "gcode/script":
            try:
                self._gcode(params.get("script", ""))
            except GcodeError as e:
                self.gcode_response("!! " + str(e))
                raise
            return {}
        if method == "register_remote_method":
            return {}
        if method in ("gcode/restart", "gcode/firmware_restart"):
            self._restart(); return {}
        if method == "emergency_stop":
            st.update("webhooks", state="shutdown", state_message="Shutdown due to webhooks request")
            return {}
        if method == "pause_resume/pause":
            self._gcode("PAUSE"); return {}
        if method == "pause_resume/resume":
            self._gcode("RESUME"); return {}
        if method == "pause_resume/cancel":
            self._gcode("CANCEL_PRINT"); return {}
        raise KeyError(method)

    def _gcode(self, script):
        """Only the handful of commands apps send most; everything else is echoed as unknown."""
        st = self.state
        for line in script.splitlines():
            cmd = line.strip().split(" ")[0].upper()
            if cmd:
                self.gcode_seen[cmd] = self.gcode_seen.get(cmd, 0) + 1
            if cmd == "PAUSE":
                st.update("pause_resume", is_paused=True); st.update("print_stats", state="paused")
            elif cmd == "RESUME":
                st.update("pause_resume", is_paused=False); st.update("print_stats", state="printing")
            elif cmd == "CANCEL_PRINT":
                self.steps = []
                st.update("pause_resume", is_paused=False); st.update("print_stats", state="cancelled")
                st.update("virtual_sdcard", is_active=False)
            elif cmd in ("M104", "M109", "M140", "M190"):
                args = dict((a[0].upper(), a[1:]) for a in line.split()[1:] if len(a) > 1)
                target = float(args.get("S", 0))
                name = "heater_bed" if cmd in ("M140", "M190") else \
                    ("extruder" if args.get("T", "0") == "0" else "extruder" + args["T"])
                if name in st.objects:
                    st.update(name, target=target)
            elif cmd in ("RESTART", "FIRMWARE_RESTART"):
                self._restart()
            elif cmd in ("SDCARD_PRINT_FILE", "SDCARD_PRINT_FILE_WITH_PARAMETERS"):
                self._start_job(gcode_params(line))
            elif cmd == "SDCARD_RESET_FILE":
                self._reset_file()
            elif cmd in ("SET_PRINT_EXTRUDER_MAP", "SET_PRINT_USED_EXTRUDERS", "SET_PRINT_PREFERENCES"):
                self._print_task(cmd, gcode_params(line))
            elif cmd:
                self.gcode_unsimulated[cmd] = self.gcode_unsimulated.get(cmd, 0) + 1
                self.gcode_response('// U1 Twin: "%s" is accepted but not simulated' % cmd)

    # ---- job start, as u1-klipper klippy/extras/virtual_sdcard.py:319 cmd_SDCARD_PRINT_FILE ----
    def _busy(self):
        o = self.state.objects
        return o.get("virtual_sdcard", {}).get("is_active") and o.get("print_stats", {}).get("state") in ("printing", "paused")

    def _find_file(self, filename):
        root = os.path.realpath(self.state.gcodes_path)
        want = filename.replace("\\", "/")
        fallback = (None, None)
        for dirpath, _, names in os.walk(root):
            for n in names:
                path = os.path.join(dirpath, n)
                rel = os.path.relpath(path, root).replace(os.sep, "/")
                if rel.lower() != want.lower() or os.path.splitext(n)[1].lower() not in (".gcode", ".g", ".gco"):
                    continue
                if not os.path.isfile(path) or os.path.commonpath((root, os.path.realpath(path))) != root:
                    continue
                if rel == want:
                    return rel, path
                fallback = (rel, path)
        return fallback

    def _reset_file(self):
        self.steps = []
        self.clock = 0.0
        st = self.state
        st.update("virtual_sdcard", file_path=None, progress=0.0, is_active=False, file_position=0, file_size=0)
        st.update("print_stats", filename="", total_duration=0.0, print_duration=0.0, filament_used=0.0,
                  state="standby", message="", info={"total_layer": None, "current_layer": None})
        st.update("pause_resume", is_paused=False)
        st.update("display_status", progress=0.0)

    def _start_job(self, params):
        if self._busy():
            raise GcodeError(ERR_SD_BUSY)
        filename = params.get("FILENAME", "")
        if not filename:
            raise GcodeError(ERR_BAD_NAME)
        rel, path = self._find_file(filename.lstrip("/"))
        if path is None:
            raise GcodeError(ERR_OPEN)
        try:
            size, layers, bounds = read_job_file(path)
        except OSError as exc:
            raise GcodeError(ERR_OPEN) from exc
        self._reset_file()
        layers = layers or 12
        layer_s = min(self.layer_s, self.max_job_s / layers)
        used = self.state.objects.get("print_task_config", {}).get("extruders_used") or []
        tools = [t for t, u in zip(TOOLS, used) if u] or None
        steps = SCENARIOS[self.on_start](layer_s=layer_s, fname=rel, layers=layers, file_size=size,
                                         gcode_bounds=bounds, tools=tools, task_config=loaded_filament())
        self.steps = sorted(steps, key=lambda s: s[0])
        self.jobs_started.append({"filename": rel, "file_size": size, "layers": layers, "scenario": self.on_start})
        self.gcode_response("File opened:%s Size:%d" % (rel, size))
        self.gcode_response("File selected")
        self.advance(0.0)

    # ---- as u1-klipper klippy/extras/print_task_config.py:535,713,813 ----
    def _print_task(self, cmd, p):
        st = self.state
        cfg = st.objects.get("print_task_config")
        if not cfg or "reprint_info" not in cfg or "extruder_map_table" not in cfg:
            raise GcodeError('Unknown command:"%s"' % cmd)
        printing = st.objects.get("print_stats", {}).get("state") in ("printing", "paused")
        re_info = dict(cfg["reprint_info"])
        if cmd == "SET_PRINT_EXTRUDER_MAP":
            if printing:
                raise GcodeError(ERR_MAP_PRINTING)
            try:
                logical, head = int(p["CONFIG_EXTRUDER"]), int(p["MAP_EXTRUDER"])
            except (KeyError, ValueError):
                raise GcodeError("[print_task_config] extruder map, incomplete parameters")
            if not (0 <= logical < 32 and 0 <= head < 4):
                raise GcodeError("[print_task_config] extruder map, invalid extruder index!!!")
            table = list(cfg["extruder_map_table"]); table[logical] = head
            re_info["extruder_map_table"] = list(table)
            st.update("print_task_config", extruder_map_table=table, reprint_info=re_info)
        elif cmd == "SET_PRINT_USED_EXTRUDERS":
            if printing:
                raise GcodeError(ERR_USED_PRINTING)
            if "EXTRUDERS" in p:
                used = [False] * 4
                try:
                    for head in map(int, p["EXTRUDERS"].split(",")):
                        if not 0 <= head < len(used):
                            raise ValueError("Invalid extruder index")
                        used[head] = True
                except ValueError as e:
                    raise GcodeError(str(e))
                re_info["extruders_used"] = list(used)
                st.update("print_task_config", extruders_used=used, reprint_info=re_info)
        else:
            if printing and any(k in p for k in LOCKED_PREFERENCES):
                raise GcodeError(ERR_PREF_PRINTING)
            vals = {}
            for k, key in PREFERENCES.items():
                if k in p:
                    vals[key] = bool(int(p[k]))
                    if key in re_info:
                        re_info[key] = vals[key]
            if "END_UNLOAD_FILAMENT" in p:
                flags = [bool(int(x)) for x in p["END_UNLOAD_FILAMENT"].strip("[]").split(",") if x.strip()]
                vals["end_unload_filament"] = (flags + [False] * 4)[:4]
                re_info["end_unload_filament"] = list(vals["end_unload_filament"])
            if "FILAMENT_ENTANGLE_SEN" in p:
                vals["filament_entangle_sen"] = p["FILAMENT_ENTANGLE_SEN"]
            st.update("print_task_config", reprint_info=re_info, **vals)

    def _restart(self):
        """Klippy restarts by exiting: state goes back to power-on and the socket drops, so
        moonraker reconnects exactly as it does on a printer."""
        self.steps = []
        self.clock = 0.0
        self.state.reset()
        self.restarts += 1
        try:
            asyncio.get_running_loop().call_later(0.2, self._drop_clients)
        except RuntimeError:
            pass

    def _drop_clients(self):
        for w in list(self.clients):
            w.close()

    def calls_summary(self):
        """What reached the Klippy side, for the compatibility report."""
        counts = {}
        for m, _ in self.requests:
            counts[m] = counts.get(m, 0) + 1
        return {"klippy_api_calls": counts, "klippy_api_unsupported": dict(self.unsupported),
                "gcode_commands": dict(self.gcode_seen), "gcode_not_simulated": dict(self.gcode_unsimulated),
                "restarts": self.restarts, "jobs_started": list(self.jobs_started)}

    def gcode_response(self, msg):
        for w, c in self.clients.items():
            if c["gcode"] is not None:
                out = dict(c["gcode"]); out["params"] = {"response": msg}
                self._send(w, out)

    # ---- clock ----
    def paused(self):
        return self.state.objects.get("pause_resume", {}).get("is_paused", False)

    def advance(self, dt):
        """Move the scenario clock by dt seconds (it stands still while paused) and apply due steps."""
        if self.paused():
            return
        self.clock += dt
        while self.steps and self.steps[0][0] <= self.clock:
            at, name, vals, msg = self.steps.pop(0)
            self.state.update(name, **vals)
            if msg:
                self.gcode_response(msg)
            if self.paused() and not (self.steps and self.steps[0][0] == at):
                self.clock = at   # the job stands still at the moment it paused
                break

    def push_status(self):
        for w, c in self.clients.items():
            if c["status"] is None:
                continue
            wanted, template = c["status"]
            changed = self.state.diff(w, wanted)
            if changed:
                out = dict(template)
                out["params"] = {"eventtime": self.eventtime(), "status": changed}
                self._send(w, out)

    async def _run(self):
        while True:
            await asyncio.sleep(self.tick)
            self.advance(self.tick)
            self.push_status()
