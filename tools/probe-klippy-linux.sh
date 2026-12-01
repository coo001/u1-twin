#!/usr/bin/env bash
# Build the pinned U1 Linux-process MCU and probe a real Klippy over its API socket.
set -euo pipefail
klipper=$(cd "${1:?Usage: bash tools/probe-klippy-linux.sh KLIPPER_DIR [PYTHON]}" && pwd)
python=${2:-python3}
revision=7ac453b50fe6779b2ec0b759038a17da5e6d671d
[[ $(git -C "$klipper" rev-parse HEAD) == "$revision" ]] || { echo "Expected u1-klipper $revision" >&2; exit 1; }

# Klippy selects pipe transport for paths beginning with /tmp/klipper_host_.
work=$(mktemp -d /tmp/klipper_host_u1twin.XXXXXXXX)
mcu_pid=
klippy_pid=
cleanup() {
    result=$?
    trap - EXIT
    for pid in "$klippy_pid" "$mcu_pid"; do
        if [[ -n $pid ]]; then
            kill "$pid" 2>/dev/null || true
            wait "$pid" 2>/dev/null || true
        fi
    done
    if [[ $result != 0 ]]; then
        for log in "$work/mcu.log" "$work/klippy.log" "$work/klippy.out"; do
            if [[ -f $log ]]; then tail -n 65 "$log"; fi
        done
    fi
    rm -rf "$work"
    exit "$result"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# Use a scratch checkout so this probe never overwrites a caller's firmware .config.
git clone -q --shared "$klipper" "$work/src"
git -C "$work/src" -c advice.detachedHead=false checkout -q "$revision"
printf 'CONFIG_MACH_LINUX=y\n' > "$work/src/.config"
make -C "$work/src" olddefconfig
make -C "$work/src" -j2
# Snapmaker builds the C helper separately from the MCU firmware.
make -C "$work/src/klippy/chelper" -j2
"$python" -m venv "$work/venv"
# The fork pins cffi 1.14.6, which predates Python 3.12. Use a 3.12-compatible
# cffi for this host-side probe and preserve the remaining upstream pins.
sed 's/^cffi==1\.14\.6$/cffi==1.17.1/' "$work/src/scripts/klippy-requirements.txt" > "$work/requirements.txt"
"$work/venv/bin/python" -m pip install -r "$work/requirements.txt"

mkdir "$work/gcodes"
cat > "$work/printer.cfg" <<CFG
[mcu]
serial: $work/mcu
[printer]
kinematics: none
max_velocity: 100
max_accel: 1000
max_logical_extruder_num: 32
max_physical_extruder_num: 4
[virtual_sdcard]
path: $work/gcodes
[display_status]
[pause_resume]
CFG
"$work/src/out/klipper.elf" -I "$work/mcu" > "$work/mcu.log" 2>&1 &
mcu_pid=$!
for ((attempt = 0; attempt < 100; attempt++)); do
    if [[ -e $work/mcu ]]; then break; fi
    kill -0 "$mcu_pid"
    sleep 0.1
done
test -e "$work/mcu"
# Keep the pinned host's startup calls away from any real Snapmaker GPIO utility.
mkdir "$work/bin"
printf '#!/bin/sh\nexit 0\n' > "$work/bin/lava_io"
chmod +x "$work/bin/lava_io"
PATH="$work/bin:$PATH" "$work/venv/bin/python" "$work/src/klippy/klippy.py" "$work/printer.cfg" \
    -I "$work/gcode-tty" -a "$work/klippy.sock" -l "$work/klippy.log" > "$work/klippy.out" 2>&1 &
klippy_pid=$!

"$python" - "$work/klippy.sock" "$klippy_pid" <<'PY'
import json
import os
import socket
import sys
import time


def call(method, params):
    with socket.socket(socket.AF_UNIX) as conn:
        conn.settimeout(2)
        conn.connect(sys.argv[1])
        conn.sendall(json.dumps({"id": 1, "method": method, "params": params}).encode() + b"\x03")
        message = bytearray()
        while b"\x03" not in message:
            chunk = conn.recv(4096)
            if not chunk:
                raise ConnectionError("Klippy closed the connection")
            message.extend(chunk)
    reply = json.loads(message.split(b"\x03", 1)[0])
    return reply["result"]


deadline = time.monotonic() + 35
last = "waiting for the API socket"
while time.monotonic() < deadline:
    try:
        os.kill(int(sys.argv[2]), 0)
    except ProcessLookupError:
        raise SystemExit("Klippy exited before reaching ready") from None
    try:
        info = call("info", {})
    except OSError:
        time.sleep(0.25)
        continue
    last = info["state_message"]
    if info["state"] == "ready":
        break
    if info["state"] in ("error", "shutdown"):
        raise SystemExit(last)
    time.sleep(0.25)
else:
    raise SystemExit(f"Klippy did not reach ready: {last}")

status = call("objects/query", {"objects": {"mcu": None, "print_stats": None}})["status"]
if status["mcu"]["mcu_constants"]["MCU"] != "linux" or status["print_stats"]["state"] != "standby":
    raise SystemExit(f"Unexpected MCU or print state: {status}")
print("Real Klippy ready; Linux-process MCU identified; print_stats.state=standby")
PY
