# U1 Twin

[![Linux tests](https://github.com/coo001/u1-twin/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/coo001/u1-twin/actions/workflows/test.yml) · [Demo and reports](https://coo001.github.io/u1-twin/)

Test your Snapmaker U1 app without touching a printer.

U1 Twin stands in for Klippy. Snapmaker's own `u1-moonraker` connects to it over the same Unix
socket it uses on a real U1, so every HTTP and websocket answer your app receives is produced by
Snapmaker's code. U1 Twin simulates the printer state and control behind that API.

    your app  -->  u1-moonraker (Snapmaker's code, commit ed7b375, unmodified)  -->  U1 Twin (this repo)

Version 0.1.0. GPL-3.0. Built with AI coding assistance.

## Status, stated up front

- **Physical U1 validation is pending.** A read-only owner recording can support field-by-field
  comparison. See “Record a real U1.”
- Object names, key names, state codes, axis and temperature limits, and the 26 top-level
  `print_task_config` defaults are based on public files in `Snapmaker/u1-klipper` commit 7ac453b.
  [Firmware value sources](docs/value_sources.md) gives the references. A test checks selected
  configuration lines and compares the full print task defaults.
- Scenario timings, temperature curves and G-code response text are simulated. The same table
  lists the simulated values and behaviour.
- Real Klippy is not running: no motion planning, no heater physics. Unknown G-code is accepted,
  counted and reported as not simulated.
- The twin starts a print scenario for an uploaded file and reports file size, layer count,
  progress and state. The simulated file position advances within the G-code range reported by
  the pinned metadata parser, so apps that account for slicer headers can show progress.
  Uploaded G-code serves as input for metadata. Camera, timelapse and Snapmaker
  cloud services are outside the tested flows.
- The standalone Linux CI probe builds a Linux-process MCU from Snapmaker’s pinned Klipper
  source and checks real Klippy over its Unix socket using a minimal config with no motion axes.
  Normal U1 Twin sessions use the simulated Klippy. The macOS firmware build hit a Mach-O/ELF
  section error.

## What has been checked

| check | result | how to repeat |
|---|---|---|
| Full suite, including real u1-moonraker with and without Snapmaker components | Current build: 40 passed on macOS. Earlier build: 40 passed on Ubuntu 24.04 arm64. | See “Tests” below |
| Separate real Klippy and Linux-process MCU probe | Klippy ready, MCU type linux, print_stats.state standby on Ubuntu | [Probe script](tools/probe-klippy-linux.sh) |
| U1 Print Hub 2.47.11 through its API | 23 of 23 checks, including send and start, tool mapping, progress, pause, runout, cancel and restart | [Default components](docs/compat_u1hub.md) · [Snapmaker components](docs/compat_u1hub_snapmaker.md) |
| Moontop 0.2.2 through its CLI | 8 of 8 checks for upload, upload-and-print, and reading state through completion | [CLI test report](docs/compat_moontop.md) |

The progress changes passed the full suite on December 1 with Python 3.14 on Apple Silicon macOS.
The earlier build passed the suite in an Ubuntu 24.04 arm64 VM with Python 3.12.3. GitHub-hosted
results are pending. Both app compatibility checks were repeated locally on December 1. The U1 Print Hub run with
`snapmakercloud`, `mqtt` and `zeroconf` loaded 30 components with zero failed components or
configuration warnings.

On this Mac, the same multipart upload gave HTTP 413 with the local disk-space adapter disabled
and HTTP 201 with it enabled. The pinned Moonraker checks `/userdata` for free space, and a
missing mount reports zero. U1 Twin has Moonraker check its local data filesystem when the U1
mount is absent. Moonraker then applies its own reserve and minimum-free-space checks. The same 413-to-201
comparison also reproduced on Ubuntu 24.04 arm64 with native inotify and sodium.
[Upload handler](https://github.com/Snapmaker/u1-moonraker/blob/ed7b375/moonraker/components/application.py#L953-L965)
[Disk-space check](https://github.com/Snapmaker/u1-moonraker/blob/ed7b375/moonraker/components/file_manager/file_manager.py#L887-L935)

The pinned metadata extractor raised `AttributeError` because `UnknownSlicer` lacks
`parse_outer_wall_speed_list`. A fresh macOS test uploaded the unrecognized-header fixture
(HTTP 201) and received fallback metadata (HTTP 200 with basic file and job fields). The parser
also failed when invoked directly, outside U1 Twin. The fixture has been tested off-device.
[Extractor source](https://github.com/Snapmaker/u1-moonraker/blob/ed7b375/moonraker/components/file_manager/metadata.py#L1297-L1316)
[HTTP fallback](https://github.com/Snapmaker/u1-moonraker/blob/ed7b375/moonraker/components/file_manager/file_manager.py#L2939-L2957)

Job history on the pinned version may stay empty for an HTTP-only client. Moonraker's initial
`print_stats` cache shares the job-state snapshot, so a status update can overwrite the previous
state before history reads it. A dashboard subscription that adds another Klippy object
refreshes the cache. The integration suite checks history with that subscription active.
[Moonraker subscription cache](https://github.com/Snapmaker/u1-moonraker/blob/ed7b375/moonraker/components/klippy_connection.py#L638-L672)
[Moonraker job-state snapshot](https://github.com/Snapmaker/u1-moonraker/blob/ed7b375/moonraker/components/job_state.py#L43-L85)

## Run

On Ubuntu with Python 3.12, install `git`, `python3-venv` and `libsodium-dev`. From the U1 Twin
checkout or extracted release source, run:

    bash tools/run-linux.sh --trace

The launcher clones pinned Moonraker and installs its dependencies into `.u1twin-deps/` on first
run. Use Ctrl+C to stop. The launcher uses Linux's native inotify and sodium. The off-device
disk adapter still applies when the U1 mount paths are absent.

On macOS, use Python 3.12 to install Moonraker’s pinned dependencies, plus `httpx`, which the
pinned code imports. Load the bundled macOS stand-ins for inotify and sodium when running the twin.
The recorded Mac tests used an existing Python 3.14 environment.

    git clone https://github.com/Snapmaker/u1-moonraker.git
    git -C u1-moonraker checkout ed7b3752a9a938c87ee086f3b7b21a9352a2a0c9
    python3.12 -m venv mrvenv
    mrvenv/bin/python -m pip install ./u1-moonraker 'httpx==0.29.0' pynacl
    mrvenv/bin/python -m u1twin up --scenario idle --moonraker ./u1-moonraker --shim ./shim --trace

Point your app at `http://127.0.0.1:7125`.

- `--snapmaker` also loads Snapmaker's `snapmakercloud`, `mqtt` and `zeroconf` components.
  Its MQTT broker address points at an unused local port.
- `--extra-conf FILE` appends FILE to the generated `moonraker.conf` as is, for example
  `[notifier]` blocks. Braces in it need no escaping.
- On macOS the `libnacl` stand-in in `shim/` imports `nacl`, so `pynacl` must be installed
  in the Moonraker venv (included in the command above).
- `--trace` writes `<data>/calls.md` on exit with observed HTTP requests and statuses,
  WebSocket RPCs and the calls received by the simulated Klippy.

Start in `idle` to upload and print from an app. You can also use the sample file that U1 Twin
places in its G-code directory.

    curl -X POST "http://127.0.0.1:7125/printer/print/start?filename=twin_4color_cube.gcode"
    curl "http://127.0.0.1:7125/printer/objects/query?print_stats&virtual_sdcard"

`--on-start` selects the outcome of an app-started job. The default `print_4color` completes
the print. `filament_runout` trips the e2 sensor and pauses, and `klippy_shutdown` simulates a
shutdown that a firmware restart clears. Use `--scenario` with any of those names to watch the
twin begin that scenario as soon as it starts.

In the demo, U1 Print Hub shows 8% and 25% progress, then Paused after the e2 runout.
After Cancel is confirmed, the card returns to Idle and the Hub API reports `cancelled`.
[Silent U1 Print Hub runout demo](docs/runout-demo.mp4) · [Short GIF](docs/runout-demo.gif)

## Record a real U1 (read-only)

    python -m u1twin record http://<printer-ip>:7125 --seconds 120 --out my_u1.jsonl
    python -m u1twin up --replay my_u1.jsonl --moonraker ./u1-moonraker --python mrvenv/bin/python
    python -m u1twin compare my_u1.jsonl twin.jsonl

What the recorder sends, in full: HTTP GET to `/server/info`, `/printer/info`,
`/printer/objects/list`, `/printer/objects/query`, and one websocket `printer.objects.subscribe`
(asks for status pushes on that connection; changes nothing on the printer). It refuses any other
path or method, and tests cover both refusals. `--no-ws` skips the websocket.

The recorder filters common identifiers and file names. Review the entire `.jsonl` for private
data before sharing it.

`twin.jsonl` is the same recorder pointed at the twin (`python -m u1twin record http://127.0.0.1:7125 --out twin.jsonl`).
`compare` prints a field-by-field table: objects and keys the real U1 reports that the twin lacks,
keys only the twin has, and type differences in the first full snapshot of each recording.

## Tests

On Ubuntu, `bash tools/run-linux.sh --check` runs the full suite with the same pinned checkouts
and command used by the Linux Actions job. The separate
[`probe-klippy-linux.sh`](tools/probe-klippy-linux.sh) job uses Linux build tools and `libffi-dev`.
It builds in a disposable checkout and probes the running Klippy, MCU identification and
`print_stats` through the API socket.

For local use with existing checkouts:

    python -m unittest discover -s tests
    U1_MOONRAKER_DIR=./u1-moonraker U1_MOONRAKER_PYTHON=mrvenv/bin/python U1_KLIPPER_DIR=./u1-klipper \
      python -m unittest discover -s tests          # macOS: also U1_TWIN_SHIM=$PWD/shim

To regenerate the app reports, pass a U1 Print Hub 2.47.11 checkout with its dependencies or
the Moontop 0.2.2 executable. Add `--shim ./shim` on macOS and `--snapmaker` to run with
Snapmaker's optional Moonraker components.

    python tools/app_compat.py u1hub /path/to/u1hub --moonraker ./u1-moonraker --python mrvenv/bin/python --app-version 2.47.11 --out docs/compat_u1hub.md
    python tools/app_compat.py moontop /path/to/moontop --moonraker ./u1-moonraker --python mrvenv/bin/python --app-version '0.2.2 (0db4975)' --out docs/compat_moontop.md

[U1 Print Hub source](https://github.com/dlgambill/u1hub/tree/31d1102)
· [Moontop 0.2.2 release](https://github.com/justinh-rahb/moontop/releases/tag/v0.2.2)

## Layout

    u1twin/klippy_twin.py   the stand-in Klippy (JSON + 0x03 over a Unix socket; u1-klipper klippy/webhooks.py)
    u1twin/state.py         printer objects and the table of public sources
    u1twin/scenarios.py     the four scenarios
    u1twin/recorder.py      read-only recorder, replay loader, compare
    u1twin/wsclient.py      websocket client on the standard library
    u1twin/trace.py         call table from a verbose u1-moonraker log
    tools/app_compat.py     attaches a real app and writes docs/compat_*.md
    docs/status_keys.json   status keys of 75 Klippy modules, read from u1-klipper source

## License

GPL-3.0, the same as u1-klipper and u1-moonraker. The launcher fetches u1-moonraker at a pinned commit and runs it with the off-device adapter
described above.
