"""Ordinary .pbix files: read the report inside one, and write a new .pbix with a changed report.

A .pbix is a zip archive. Current Power BI Desktop stores the report in it as the same PBIR files a project has.
VQS unpacks only those; the data model is never opened, only fingerprinted, and copied byte for byte.
The input is only read. Everything in it is untrusted.
"""
from __future__ import annotations

import functools
import hashlib
import inspect
import json
import re
import shutil
import tempfile
import uuid
import zipfile
import zlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

_MAX_REPORT = 512 * 1024 * 1024  # unpacked report files; real ones are far below 100 MB
_MAX_FILES = 50_000
_MODEL = ("DataModel", "DataModelSchema", "DataMashup", "Connections")
_TYPES = "[Content_Types].xml"
_CHUNK = 1024 * 1024
_DAMAGED = (zipfile.BadZipFile, zlib.error, OSError, RuntimeError, NotImplementedError, EOFError)


class PbixError(ValueError):
    """The .pbix cannot be used; the message is for a person."""


SCRIPTS = "saved-scripts"  # next to the unpacked report


def is_pbix(path: Any) -> bool:
    """An ordinary report file or a template (.pbit), which holds the same report and the model without its data."""
    return isinstance(path, (str, Path)) and Path(path).suffix.casefold() in (".pbix", ".pbit")


def _open(path: str | Path) -> zipfile.ZipFile:
    path = Path(path)
    if not path.is_file():
        raise PbixError(f"file not found: {path.name}")
    with path.open("rb") as file:
        start = file.read(8)
    if start == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        raise PbixError(f"{path.name} is encrypted, probably by a sensitivity label; save a copy without protection first")
    try:
        return zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError, ValueError, NotImplementedError) as exc:
        raise PbixError(f"{path.name} is not a readable .pbix file") from exc


def _safe(name: str) -> bool:
    parts = name.split("/")
    return not re.search(r'[\x00-\x1f\\:*?"<>|]', name) and all(p and p == p.rstrip(". ") for p in parts)


def _report_entries(archive: zipfile.ZipFile, label: str) -> list[zipfile.ZipInfo]:
    names = {i.filename for i in archive.infolist()}
    if "Report/definition/report.json" not in names:
        raise PbixError(f"{label} is stored in an older format; open it in a current Power BI Desktop, save it and try again"
                        if "Report/Layout" in names else f"{label} has no Power BI report inside")
    entries = [i for i in archive.infolist() if i.filename.startswith("Report/") and not i.is_dir()]
    if bad := next((i.filename for i in entries if not _safe(i.filename)), None):
        raise PbixError(f"{label} contains an unsafe file name: {bad[:80]!r}")
    if len({i.filename.casefold() for i in entries}) != len(entries):
        raise PbixError(f"{label} contains the same file name twice")
    if len(entries) > _MAX_FILES or sum(i.file_size for i in entries) > _MAX_REPORT:
        raise PbixError(f"{label} is too large to unpack safely")
    if any(i.flag_bits & 1 for i in entries):
        raise PbixError(f"{label} is encrypted; save a copy without protection first")
    return entries


def _model_fingerprint(archive: zipfile.ZipFile) -> str:
    digest = hashlib.sha256()
    for info in sorted((i for i in archive.infolist() if i.filename in _MODEL), key=lambda i: i.filename):
        digest.update(f"{info.filename}:{info.file_size}\n".encode())
        with archive.open(info) as file:
            while chunk := file.read(_CHUNK):
                digest.update(chunk)
    return digest.hexdigest()


def unpack(pbix: str | Path, folder: Path) -> Path:
    """Write the report of `pbix` as a project under `folder`; returns its *.Report folder.

    The model next to it holds a fingerprint, so a comparison sees that the data model changed, not how. A template
    keeps its tables and formulas readable, so they are there as well.
    """
    pbix, label = Path(pbix), Path(pbix).name
    stem = re.sub(r"[^\w -]", "_", pbix.stem)[:40].strip() or "report"
    report, model = folder / f"{stem}.Report", folder / f"{stem}.SemanticModel"
    with _open(pbix) as archive:
        try:
            for info in _report_entries(archive, label):
                target = report.joinpath(*info.filename.split("/")[1:])
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(archive.read(info))
            fingerprint, schema = _model_fingerprint(archive), _template_model(archive)
            _saved_scripts(archive, folder / SCRIPTS)
        except _DAMAGED as exc:
            raise PbixError(f"{label} is damaged and cannot be read: {exc}") from exc
    model.mkdir(parents=True, exist_ok=True)
    (model / "model.bim").write_text(json.dumps({"fingerprint": fingerprint, **schema}), encoding="utf-8")
    (report / "definition.pbir").write_text(json.dumps(
        {"version": "4.0", "datasetReference": {"byPath": {"path": f"../{model.name}"}}}), encoding="utf-8")
    return report


def _template_model(archive: zipfile.ZipFile) -> dict[str, Any]:
    info = next((i for i in archive.infolist() if i.filename == "DataModelSchema"), None)
    if info is None or info.file_size > 128 * 2**20:
        return {}
    raw = archive.read(info)
    try:
        doc = json.loads(raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-16-le" if raw[1:2] == b"\0" else "utf-8-sig"))
    except ValueError:
        return {}  # the formulas are then reported as not readable
    return {"model": doc["model"]} if isinstance(doc, dict) and "model" in doc else {}


def _saved_scripts(archive: zipfile.ZipFile, folder: Path) -> None:
    """Model scripts someone left open in Desktop: the only formulas a .pbix shows. They may be older than its model."""
    for n, info in enumerate(i for i in archive.infolist() if re.fullmatch(r"TMDLScripts/[^/]+\.tmdl", i.filename)):
        if n >= 20 or info.file_size > 20 * 2**20:
            continue
        raw = archive.read(info)
        lines = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-16-le" if raw[1:2] == b"\0" else "utf-8", "replace").splitlines()
        # A script nests its tables under createOrReplace and model; the parser wants them at the margin.
        margin = next((len(line) - len(line.lstrip("\t")) for line in lines if line.lstrip("\t").startswith("table ")), None)
        if margin is None:
            continue
        folder.mkdir(parents=True, exist_ok=True)
        kept = [line[margin:] for line in lines if not line.strip() or line[:margin] == "\t" * margin]
        (folder / f"{n:02}.tmdl").write_text("\n".join(kept), encoding="utf-8")


def pack(original: str | Path, report: Path, target: Path) -> Path:
    """Write `target`: `original` with its report files replaced by those of the folder `report`."""
    target = Path(target)
    if target.exists():
        raise PbixError(f"{target} already exists")
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(f"{target.name}.{uuid.uuid4().hex[:8]}.part")
    try:
        with _open(original) as old, zipfile.ZipFile(part, "x") as new:
            for info in old.infolist():
                # Desktop signs its settings here for one user and one file; a changed file must not carry it.
                if info.filename == "SecurityBindings" or info.filename.startswith("Report/"):
                    continue
                entry = zipfile.ZipInfo(info.filename, info.date_time)
                entry.compress_type, entry.external_attr = info.compress_type, info.external_attr
                if info.filename == _TYPES:
                    body = re.sub(rb"<Override[^>]*/SecurityBindings\"[^>]*/>", b"", old.read(info))
                    new.writestr(entry, body)
                    continue
                with old.open(info) as source, new.open(entry, "w", force_zip64=info.file_size > 2**31 - 1) as copy:
                    shutil.copyfileobj(source, copy, _CHUNK)
            for file in sorted(report.rglob("*")):
                if file.is_file() and file.name not in ("definition.pbir", ".platform"):
                    new.write(file, "Report/" + file.relative_to(report).as_posix(), zipfile.ZIP_DEFLATED)
        part.replace(target)
    except _DAMAGED as exc:
        raise PbixError(f"could not write {target.name}: {exc}") from exc
    finally:
        part.unlink(missing_ok=True)
    return target


def accepts_pbix(*names: str, blocked: Callable[[str], Any] | None = None) -> Callable:
    """Let the named path arguments of a read-only function be .pbix files, unpacked for the length of the call.

    `blocked` turns the reason a file was refused into the function's own kind of result; without it, it is raised.
    """
    def wrap(function: Callable) -> Callable:
        signature = inspect.signature(function)

        @functools.wraps(function)
        def inner(*args: Any, **kwargs: Any) -> Any:
            bound = signature.bind(*args, **kwargs)
            given = {n: bound.arguments[n] for n in names if is_pbix(bound.arguments.get(n))}
            if not given:
                return function(*args, **kwargs)
            with tempfile.TemporaryDirectory(prefix="vqs-", ignore_cleanup_errors=True) as tmp:
                shown = {}
                try:
                    for n, path in given.items():
                        bound.arguments[n] = unpack(path, Path(tmp).resolve() / n)
                        shown[str(bound.arguments[n])] = str(path)
                except PbixError as exc:
                    if blocked is None:
                        raise
                    return blocked(str(exc))
                result = function(*bound.args, **bound.kwargs)
            if isinstance(result, dict):  # name the person's file, not the temporary folder
                result.update({k: shown[v] for k, v in result.items() if isinstance(v, str) and v in shown})
            return result
        return inner
    return wrap
