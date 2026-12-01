#!/usr/bin/env bash
# Start the twin on Linux, or run the same complete suite as CI with --check.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
root=$PWD
python=${U1_TWIN_PYTHON:-python3}
deps=${U1_TWIN_DEPS_DIR:-$root/.u1twin-deps}
moonraker_revision=ed7b3752a9a938c87ee086f3b7b21a9352a2a0c9
klipper_revision=7ac453b50fe6779b2ec0b759038a17da5e6d671d

if [[ $(uname -s) != Linux ]]; then
    echo "This launcher needs Linux. See the README for macOS setup." >&2
    exit 1
fi
"$python" -c 'import tomllib' || { echo "Python 3.11 or newer is required." >&2; exit 1; }
mkdir -p "$deps"
deps=$(cd "$deps" && pwd)
moonraker=${U1_MOONRAKER_DIR:-$deps/u1-moonraker}
klipper=${U1_KLIPPER_DIR:-$deps/u1-klipper}

checkout_pinned() {
    local path=$1 repo=$2 revision=$3
    if [[ ! -e $path ]]; then
        git clone "https://github.com/Snapmaker/$repo.git" "$path"
        git -C "$path" -c advice.detachedHead=false checkout "$revision"
    fi
    if [[ $(git -C "$path" rev-parse HEAD) != "$revision" ]]; then
        echo "$path must be checked out at $revision" >&2
        exit 1
    fi
}

checkout_pinned "$moonraker" u1-moonraker "$moonraker_revision"
venv="$deps/moonraker-venv"
if [[ ! -x $venv/bin/python ]]; then
    "$python" -m venv "$venv"
fi
dependency_stamp="$venv/.$moonraker_revision-httpx"
if [[ ! -f $dependency_stamp ]]; then
    "$python" - "$venv/bin/python" "$moonraker/pyproject.toml" <<'PY'
import subprocess
import sys
import tomllib

with open(sys.argv[2], "rb") as manifest:
    requirements = tomllib.load(manifest)["project"]["dependencies"]
# This revision imports httpx in httpx_client.py but omits it from the manifest.
subprocess.run([sys.argv[1], "-m", "pip", "install", *requirements, "httpx==0.29.0"], check=True)
PY
    touch "$dependency_stamp"
fi

if [[ ${1:-} == --check ]]; then
    checkout_pinned "$klipper" u1-klipper "$klipper_revision"
    export U1_MOONRAKER_DIR="$moonraker" U1_MOONRAKER_PYTHON="$venv/bin/python" U1_KLIPPER_DIR="$klipper"
    unset U1_TWIN_SHIM
    exec "$python" -m unittest discover -s "$root/tests" -v
fi

exec "$python" -m u1twin up --scenario idle --moonraker "$moonraker" --python "$venv/bin/python" "$@"
