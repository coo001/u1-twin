"""Build the same static site locally and in GitHub Actions."""
import argparse
from html import escape
from pathlib import Path
import shutil

import markdown


DOCS = Path(__file__).resolve().parents[1] / "docs"
REPORTS = (
    "compat_u1hub",
    "compat_u1hub_snapmaker",
    "compat_moontop",
    "value_sources",
)
REPORT_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} · U1 Twin</title>
<style>
:root {{ color-scheme: dark; }}
body {{ margin: 2rem auto; width: min(70rem, calc(100% - 2rem)); background: #101820;
        color: #eff8f4; font: 16px/1.6 system-ui, sans-serif; }}
a {{ color: #acf0cd; text-underline-offset: .2em; }}
table {{ display: block; overflow-x: auto; border-collapse: collapse; }}
th, td {{ border: 1px solid #34464d; padding: .4rem .65rem; text-align: left; }}
code {{ overflow-wrap: anywhere; }}
</style>
</head>
<body>
<nav aria-label="Project"><a href="index.html#checks">U1 Twin test results</a></nav>
<main>{body}</main>
</body>
</html>
"""


def build(destination):
    destination.mkdir(parents=True, exist_ok=True)
    for name in ("index.html", "project-cover.png", "runout-demo.mp4", "runout-demo.gif"):
        shutil.copy2(DOCS / name, destination)
    for name in REPORTS:
        source = (DOCS / (name + ".md")).read_text(encoding="utf-8")
        title = source.splitlines()[0].removeprefix("# ")
        page = REPORT_PAGE.format(title=escape(title), body=markdown.markdown(source, extensions=["tables"]))
        (destination / (name + ".html")).write_text(page, encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    build(parser.parse_args().destination.resolve())
