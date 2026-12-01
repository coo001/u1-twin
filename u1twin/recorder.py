"""Read-only recorder for a physical U1, loader for the recordings, and a field-by-field compare.

What record() sends, in full:
  HTTP GET  /server/info, /printer/info, /printer/objects/list, /printer/objects/query
  websocket printer.objects.subscribe   (asks moonraker to push status changes to this connection;
                                         it changes nothing on the printer and ends when we disconnect)
It never sends G-code, never uploads, never changes settings. Any other path or method raises.
Output: JSON Lines, one sample per line: {"t": seconds, "kind": ..., "data": ...}.
Serial numbers, network names and file names are removed before writing (REDACT_KEYS, FILE_RE).
"""
import json
import re
import time
import urllib.parse
import urllib.request

READ_ONLY_PATHS = ("/server/info", "/printer/info", "/printer/objects/list", "/printer/objects/query")
READ_ONLY_WS_METHODS = ("printer.objects.subscribe",)
REDACT_KEYS = {"hostname", "serial", "sn", "ssid", "ip", "mac", "token", "filename", "file_path",
               "device_id", "user", "email", "serial_number", "device_name", "mac_address", "ip_address"}
FILE_RE = re.compile(r"\S+\.(gcode|3mf|g|gco|bgcode|jpg|png|mp4)\b", re.I)
FORMAT = 2


def redact(value, key=None):
    if key is not None and str(key).lower() in REDACT_KEYS and value not in (None, "", [], {}):
        return "<redacted>"
    if isinstance(value, dict):
        return {k: redact(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    if isinstance(value, str):
        return FILE_RE.sub("<file>", value)
    return value


def _get(base, path, timeout=5):
    if not path.startswith(READ_ONLY_PATHS):
        raise ValueError("recorder refuses non read-only path: %s" % path)
    with urllib.request.urlopen(base.rstrip("/") + path, timeout=timeout) as r:
        return json.loads(r.read().decode())["result"]


def ws_request(method, params, rid=1):
    if method not in READ_ONLY_WS_METHODS:
        raise ValueError("recorder refuses websocket method: %s" % method)
    return json.dumps({"jsonrpc": "2.0", "method": method, "params": params, "id": rid})


def _open_ws(base, names):
    from .wsclient import WSClient
    ws = WSClient(base.rstrip("/").replace("http://", "ws://", 1) + "/websocket")
    ws.send_text(ws_request("printer.objects.subscribe", {"objects": {n: None for n in names}}))
    return ws


def record(base, out_path, seconds=60, interval=1.0, get=_get, clock=time.monotonic, sleep=time.sleep,
           open_ws=None):
    """open_ws: callable(base, object names) -> object with recv_texts(wait)/close(), or None for HTTP only."""
    start = clock()
    n = n_ws = 0
    with open(out_path, "w") as f:
        def put(kind, data):
            f.write(json.dumps({"t": round(clock() - start, 3), "kind": kind, "data": redact(data)}) + "\n")
        put("meta", {"format": FORMAT, "recorder": "u1twin"})
        put("server_info", get(base, "/server/info"))
        put("printer_info", get(base, "/printer/info"))
        names = get(base, "/printer/objects/list")["objects"]
        put("objects_list", names)
        query = "/printer/objects/query?" + "&".join(urllib.parse.quote(x) for x in names)
        ws = None
        if open_ws:
            try:
                ws = open_ws(base, names)
            except (OSError, ValueError) as e:
                put("ws_error", str(e))
        while True:
            put("status", get(base, query)["status"])
            n += 1
            if clock() - start >= seconds:
                break
            if ws is None:
                sleep(interval)
                continue
            until = clock() + interval
            while clock() < until:
                try:
                    texts = ws.recv_texts(min(0.2, max(0.01, until - clock())))
                except OSError as e:
                    put("ws_error", str(e)); ws = None
                    break
                for text in texts:
                    try:
                        msg = json.loads(text)
                    except ValueError:
                        continue
                    method = msg.get("method")
                    if method and method.startswith("notify_") and method != "notify_proc_stat_update":
                        put("ws", {"method": method, "params": msg.get("params")}); n_ws += 1
        if ws is not None:
            ws.close()
    return n, n_ws


def load(path):
    """Return (first full status, steps) usable by KlippyTwin.

    Uses the websocket notifications when the recording has them (exact order and timing of what
    moonraker pushed, including gcode responses); otherwise the once-a-second polls."""
    recs = []
    with open(path) as f:
        for line in f:
            if line.strip():
                recs.append(json.loads(line))
    polls = [r for r in recs if r["kind"] == "status"]
    if not polls:
        raise ValueError("no status samples in %s" % path)
    first, t0 = polls[0]["data"], polls[0]["t"]
    steps = []
    pushed = [r for r in recs if r["kind"] == "ws" and r["t"] >= t0 and
              r["data"]["method"] in ("notify_status_update", "notify_gcode_response")]
    if any(r["data"]["method"] == "notify_status_update" for r in pushed):
        for r in pushed:
            params = r["data"].get("params") or []
            if r["data"]["method"] == "notify_gcode_response":
                steps.append((r["t"] - t0, "webhooks", {}, str(params[0]) if params else ""))
            elif params and isinstance(params[0], dict):
                for name, vals in params[0].items():
                    steps.append((r["t"] - t0, name, vals, None))
        return first, steps
    prev = first
    for rec in polls[1:]:
        for name, vals in rec["data"].items():
            changed = {k: v for k, v in vals.items() if prev.get(name, {}).get(k) != v}
            if changed:
                steps.append((rec["t"] - t0, name, changed, None))
        prev = rec["data"]
    return first, steps


def _first_status(path):
    objs = None
    with open(path) as f:
        for line in f:
            rec = json.loads(line) if line.strip() else {}
            if rec.get("kind") == "status":
                objs = rec["data"]
                break
    if objs is None:
        raise ValueError("no status samples in %s" % path)
    return objs


def compare(real_path, twin_path):
    """Field-by-field: which objects and keys a real U1 reports that the twin lacks, and the reverse.
    Compares names and value types of the first full status in each file (values differ by nature)."""
    real, twin = _first_status(real_path), _first_status(twin_path)
    rows, tot = [], {"objects_real": len(real), "objects_twin": len(twin), "objects_both": 0,
                     "keys_real": 0, "keys_both": 0, "keys_same_type": 0}
    for name in sorted(set(real) | set(twin)):
        r, t = real.get(name), twin.get(name)
        if r is None or t is None:
            rows.append((name, "-", "only in twin" if r is None else "MISSING in twin"))
            if r is not None:
                tot["keys_real"] += len(r)
            continue
        tot["objects_both"] += 1
        tot["keys_real"] += len(r)
        for k in sorted(set(r) | set(t)):
            if k not in t:
                rows.append((name, k, "MISSING in twin"))
            elif k not in r:
                rows.append((name, k, "only in twin"))
            else:
                tot["keys_both"] += 1
                same = type(r[k]) is type(t[k]) or r[k] is None or t[k] is None or \
                    (isinstance(r[k], (int, float)) and isinstance(t[k], (int, float)))
                if same:
                    tot["keys_same_type"] += 1
                else:
                    rows.append((name, k, "type differs: real %s, twin %s" % (type(r[k]).__name__, type(t[k]).__name__)))
    return tot, rows


def compare_markdown(real_path, twin_path):
    tot, rows = compare(real_path, twin_path)
    pct = 100.0 * tot["keys_both"] / tot["keys_real"] if tot["keys_real"] else 0.0
    out = ["| | count |", "|---|---|",
           "| objects on the real U1 | %d |" % tot["objects_real"],
           "| of those, present in the twin | %d |" % tot["objects_both"],
           "| status keys on the real U1 | %d |" % tot["keys_real"],
           "| of those, present in the twin | %d (%.1f%%) |" % (tot["keys_both"], pct),
           "| of those, same value type | %d |" % tot["keys_same_type"], "",
           "| object | key | difference |", "|---|---|---|"]
    out += ["| %s | %s | %s |" % r for r in rows]
    return "\n".join(out)
