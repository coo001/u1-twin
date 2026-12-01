"""List the status keys each Klippy module reports, read from u1-klipper source (no execution).

usage: python tools/extract_status_keys.py /path/to/u1-klipper > docs/status_keys.json
"""
import ast
import json
import pathlib
import sys


def keys_of(path):
    out = set()
    tree = ast.parse(path.read_text(errors="ignore"))
    for fn in ast.walk(tree):
        if isinstance(fn, ast.FunctionDef) and fn.name == "get_status":
            for node in ast.walk(fn):
                if isinstance(node, ast.Dict):
                    out |= {k.value for k in node.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)}
    return sorted(out)


def main(root):
    res = {}
    for p in sorted(pathlib.Path(root, "klippy").rglob("*.py")):
        try:
            k = keys_of(p)
        except SyntaxError:
            continue
        if k:
            res[str(p.relative_to(root))] = k
    json.dump(res, sys.stdout, indent=1)


if __name__ == "__main__":
    main(sys.argv[1])
