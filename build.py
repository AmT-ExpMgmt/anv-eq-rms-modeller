#!/usr/bin/env python
"""
build.py - writes the single-file app (streamlit_app.py) from the sources in src/.

    python build.py            rebuild streamlit_app.py and refresh the checksums in manifest.json
    python build.py --check    exit 1 if streamlit_app.py is out of date with src/ (nothing is written)

Edit the files in src/, never streamlit_app.py: it is generated. src/app.py is the app itself; every module in
MODULES is compressed and embedded into its empty `_BUNDLED_MODULES = [` ... `]` list, in the order given, so
only streamlit_app.py needs uploading to Posit Connect. The app's loader registers each one as a normal module at
start-up.

For local development you can also run the sources directly, with nothing embedded:

    streamlit run src/app.py
"""
from __future__ import annotations

import argparse
import ast
import base64
import hashlib
import json
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
APP = SRC / "app.py"
OUT = ROOT / "streamlit_app.py"

# Load order matters: a module is executed when it is registered, so anything it imports at the top must be
# listed before it.
MODULES = [
    "anv_ref",
    "anv_style",
    "rms_preflight",
    "rms_results",
    "anv_rms",
    "anv_layers",
    "rms_workbook",
    "rms_pdf",
    "anv_store",
    "anv_locations",
    "anv_geo",
    "anv_geomap",
    "rms_results_ui",
    "anv_ui",
    "anv_book",
    "anv_book_ui",
]

PLACEHOLDER = "_BUNDLED_MODULES = [\n]\n"


def _blob(source: str) -> str:
    return base64.b64encode(zlib.compress(source.encode("utf-8"), 9)).decode("ascii")


def build() -> str:
    app = APP.read_text(encoding="utf-8")
    if app.count(PLACEHOLDER) != 1:
        sys.exit(f"build.py: {APP.relative_to(ROOT)} must contain the empty list exactly once:\n{PLACEHOLDER}")

    extra = sorted(p.stem for p in SRC.glob("*.py") if p.stem not in MODULES and p != APP)
    if extra:
        sys.exit(f"build.py: modules in src/ that are not in MODULES: {', '.join(extra)}. "
                 "Add them to MODULES (in load order) or move them out of src/.")

    entries = []
    for name in MODULES:
        path = SRC / f"{name}.py"
        if not path.is_file():
            sys.exit(f"build.py: missing {path.relative_to(ROOT)}")
        source = path.read_text(encoding="utf-8")
        compile(source, f"src/{name}.py", "exec")          # fail here, not at app start-up
        entries.append(f"    ({name!r}, {_blob(source)!r}),\n")

    return app.replace(PLACEHOLDER, "_BUNDLED_MODULES = [\n" + "".join(entries) + "]\n")


def _plain(text: str) -> tuple:
    """(app, {module: source}) of a built file. Compared instead of the text, because Python versions compress the same source differently."""
    start = text.index("_BUNDLED_MODULES = [")
    end = text.index("\n]\n", start) + 3
    entries = ast.literal_eval(text[start + len("_BUNDLED_MODULES = "):end].strip())
    return text[:start] + text[end:], {name: zlib.decompress(base64.b64decode(blob)) for name, blob in entries}


def _manifest() -> None:
    """Refresh the file checksums in manifest.json (Posit Connect reads it)."""
    path = ROOT / "manifest.json"
    text = path.read_text(encoding="utf-8")
    data = json.loads(text)
    for name, info in data.get("files", {}).items():
        info["checksum"] = hashlib.md5((ROOT / name).read_bytes()).hexdigest()
    fresh = json.dumps(data, indent=2) + ("\n" if text.endswith("\n") else "")
    if fresh != text:
        path.write_text(fresh, encoding="utf-8", newline="")
        print("Updated the checksums in manifest.json.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="only check that streamlit_app.py is up to date")
    args = parser.parse_args()

    result = build()
    current = OUT.read_text(encoding="utf-8") if OUT.exists() else None

    if args.check:
        if current is None or _plain(result) != _plain(current):
            sys.exit("streamlit_app.py is out of date with src/: run  python build.py")
        print("streamlit_app.py is up to date.")
        return

    if current is not None and _plain(result) == _plain(current):
        print("streamlit_app.py is already up to date.")
    else:
        OUT.write_text(result, encoding="utf-8", newline="")
        print(f"Wrote {OUT.name} ({len(result):,} bytes, {len(MODULES)} modules).")
    _manifest()


if __name__ == "__main__":
    main()
