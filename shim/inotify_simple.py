"""macOS stand-in for inotify_simple (Linux only). No file events are produced."""
import os, enum
from collections import namedtuple
Event = namedtuple("Event", ["wd", "mask", "cookie", "name"])
class flags(enum.IntFlag):
    ACCESS=0x1; MODIFY=0x2; ATTRIB=0x4; CLOSE_WRITE=0x8; CLOSE_NOWRITE=0x10; OPEN=0x20
    MOVED_FROM=0x40; MOVED_TO=0x80; CREATE=0x100; DELETE=0x200; DELETE_SELF=0x400
    MOVE_SELF=0x800; UNMOUNT=0x2000; Q_OVERFLOW=0x4000; IGNORED=0x8000
    ONLYDIR=0x1000000; DONT_FOLLOW=0x2000000; EXCL_UNLINK=0x4000000
    MASK_ADD=0x20000000; ISDIR=0x40000000; ONESHOT=0x80000000
class masks(enum.IntFlag):
    CLOSE=0x18; MOVE=0xC0; ALL_EVENTS=0xFFF
class INotify:
    def __init__(self, inheritable=False, nonblocking=False):
        self._r, self._w = os.pipe(); self._n = 0
    def fileno(self): return self._r
    def add_watch(self, path, mask): self._n += 1; return self._n
    def rm_watch(self, wd): pass
    def read(self, timeout=None, read_delay=None): return []
    def close(self):
        for f in (self._r, self._w):
            try: os.close(f)
            except OSError: pass
    @property
    def fd(self): return self._r
