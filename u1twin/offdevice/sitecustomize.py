"""Loaded into the u1-moonraker process by U1 Twin (never on a printer).

u1-moonraker is run unmodified, but two things it reads only exist on a U1:
- os.statvfs("/userdata") and os.statvfs("/oem") (file_manager.py:890,909). Off the printer the
  call fails, free space is reported as 0 and uploads are refused with HTTP 413. Here the two
  paths answer with the numbers of the twin's data directory, only when the real path is absent.
- time.CLOCK_BOOTTIME (proc_stats.py:125) is Linux-only; on macOS it is mapped to CLOCK_MONOTONIC.
"""
import os
import time

_data = os.environ.get("U1_TWIN_DATA")
_statvfs = os.statvfs


def _twin_statvfs(path):
    if _data and path in ("/userdata", "/oem") and not os.path.exists(path):
        return _statvfs(_data)
    return _statvfs(path)


os.statvfs = _twin_statvfs
if not hasattr(time, "CLOCK_BOOTTIME"):
    time.CLOCK_BOOTTIME = time.CLOCK_MONOTONIC
