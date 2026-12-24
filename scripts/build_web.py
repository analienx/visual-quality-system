"""Build the web page into a folder: web/ + VQS itself + the Python runtime for browsers (Pyodide, MPL-2.0).

    python scripts/build_web.py SITE [--pyodide FOLDER_OR_TGZ]

Without --pyodide the pinned package is fetched with `npm pack`. Its checksum is verified either way for a .tgz.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
PYODIDE = "pyodide@314.0.8"
INTEGRITY = "74Wq1kXOC+CCEzAfxuRAO701nAcCMLjf8NrwvWpu8S41dVMXwXmLQ05dYB+F4e46AdnGo0oq7YHSVUpHsoarLQ=="
RUNTIME = ("pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "python_stdlib.zip", "pyodide-lock.json")
SAMPLE = ROOT / "examples" / "contoso-retail-verified"
_TYPES = ('<?xml version="1.0" encoding="utf-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="json" ContentType=""/><Override PartName="/Version" ContentType=""/></Types>')


def runtime(source: Path | None, target: Path) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        if source is None:
            npm = shutil.which("npm") or "npm"
            subprocess.run([npm, "pack", PYODIDE, "--silent", "--pack-destination", tmp], check=True, encoding="utf-8")
            source = next(Path(tmp).glob("*.tgz"))
        if base64.b64encode(hashlib.sha512(source.read_bytes()).digest()).decode() != INTEGRITY:
            raise SystemExit(f"{source.name} is not the reviewed {PYODIDE}")
        target.mkdir(parents=True)
        with tarfile.open(source) as archive:
            for name in RUNTIME:
                (target / name).write_bytes(archive.extractfile(f"package/{name}").read())
    (target / "NOTICE.txt").write_text(
        f"{PYODIDE}, unmodified, Mozilla Public License 2.0: https://github.com/pyodide/pyodide\n", encoding="utf-8")


def build(site: Path, pyodide: Path | None = None) -> None:
    from vqs.restyle import resolve_palette
    from vqs.restyle_gallery import _svg, pick_page

    if site.exists():
        raise SystemExit(f"{site} exists; choose a new folder")
    shutil.copytree(ROOT / "web", site)
    runtime(pyodide, site / "pyodide")
    with zipfile.ZipFile(site / "vqs.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        for file in sorted((ROOT / "vqs").rglob("*")):
            parts = file.relative_to(ROOT).parts
            if file.is_file() and not {"approved_skill", "__pycache__"} & set(parts):
                archive.write(file, "/".join(parts))
    report = next(SAMPLE.glob("*.Report"))
    with zipfile.ZipFile(site / "sample.pbix", "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("Version", "1.32".encode("utf-16-le"))
        archive.writestr("[Content_Types].xml", _TYPES)
        for file in sorted(report.rglob("*")):
            if file.is_file() and file.name not in ("definition.pbir", ".platform"):
                archive.write(file, "Report/" + file.relative_to(report).as_posix())
    page = pick_page(report, None)
    for n, options in enumerate(({"brand": "#B3141D,#14121F", "mode": "light"}, {"palette": "petrol-gold", "mode": "light"},
                                 {"brand": "#2340E8,#F2C811", "mode": "dark"}), 1):
        (site / f"look-{n}.svg").write_text(_svg(page, resolve_palette(**options)[0]), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("site", type=Path)
    parser.add_argument("--pyodide", type=Path, default=None, help="An already downloaded package (.tgz)")
    args = parser.parse_args()
    build(args.site, args.pyodide)
    print(f"built {args.site}")
