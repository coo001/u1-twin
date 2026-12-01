"""Write docs/value_sources.md from u1twin.state (so the document cannot drift from the code)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from u1twin.state import VALUE_SOURCES, UNSOURCED, U1_KLIPPER_COMMIT  # noqa: E402

out = ["# Where the twin's values come from", "",
       "The table cites public files in `Snapmaker/u1-klipper` at commit `%s`. The firmware-source test "
       "checks selected printer configuration lines and compares the full print task defaults." % U1_KLIPPER_COMMIT[:7], "",
       "| object | key | value | public source |", "|---|---|---|---|"]
out += ["| `%s` | %s | %s | `%s` |" % (o, k, v, s) for o, k, v, s in VALUE_SOURCES]
out += ["", "## Simulated values and behaviour", ""]
out += ["- " + u for u in UNSOURCED]
print("\n".join(out))
