"""Capture v2 gate tests: every manifest-v2 refusal, then the full shape.

Stubbed Bridge, synthetic PBIR reports, injected fake modeling ports.
No Desktop, no live model, no network.
"""
import json
import struct
import zlib
from pathlib import Path
from typing import Any


def _forward_filter(rows: list[bytes], channels: int, filt: int) -> bytes:
    """Apply PNG forward filtering (Sub/Up/Average/Paeth) to raw rows."""
    if filt == 0:
        return b"".join(b"\x00" + row for row in rows)
    out = b""
    prev = bytes(len(rows[0]))
    for row in rows:
        out += bytes([filt])
        filtered = bytearray(row)
        for i in range(len(filtered)):
            left = row[i - channels] if i >= channels else 0
            up = prev[i]
            upper_left = prev[i - channels] if i >= channels else 0
            if filt == 1:
                sub = left
            elif filt == 2:
                sub = up
            elif filt == 3:
                sub = (left + up) >> 1
            elif filt == 4:
                pick = left + up - upper_left
                dist_left = abs(pick - left)
                dist_up = abs(pick - up)
                dist_corner = abs(pick - upper_left)
                if dist_left <= dist_up and dist_left <= dist_corner:
                    sub = left
                elif dist_up <= dist_corner:
                    sub = up
                else:
                    sub = upper_left
            else:
                sub = 0
            filtered[i] = (filtered[i] - sub) & 0xFF
        out += bytes(filtered)
        prev = bytes(row)
    return out


def _chunk(tag: bytes, body: bytes) -> bytes:
    return (struct.pack(">I", len(body)) + tag + body
            + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF))


def _broken_png(kind: str) -> bytes:
    if kind == "short-ihdr":
        return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", b"\x00" * 10)
                + _chunk(b"IDAT", b"") + _chunk(b"IEND", b""))
    raise AssertionError(kind)


def _write_png(path: Path, width: int, height: int,
               blank: bool = False, filt: int = 0, interlace: int = 0,
               color: int = 2, bare: bool = False) -> None:
    ihdr = struct.pack(">IIBBBBB", width, height, 8, color, 0, 0, interlace)
    if bare:
        raw = b""
    else:
        first = b"\x20\x60\xc0" if blank else b"\x00\x00\x00"
        plain = [first + b"\x20\x60\xc0" * (width - 1)]
        plain += [b"\x20\x60\xc0" * width for _ in range(height - 1)]
        raw = _forward_filter(plain, 3, filt)
    payload = (b"\x89PNG\r\n\x1a\n"
               + struct.pack(">I", 13) + b"IHDR" + ihdr
               + struct.pack(">I", zlib.crc32(b"IHDR" + ihdr) & 0xFFFFFFFF)
               + struct.pack(">I", len(zlib.compress(raw))) + b"IDAT"
               + zlib.compress(raw)
               + struct.pack(">I", zlib.crc32(b"IDAT" + zlib.compress(raw))
                             & 0xFFFFFFFF)
               + struct.pack(">I", 0) + b"IEND"
               + struct.pack(">I", zlib.crc32(b"IEND") & 0xFFFFFFFF))
    path.write_bytes(payload)


def _make_report(root: Path, pages: dict[str, tuple[int, int]] | None = None,
                 name: str = "Example.Report") -> Path:
    pages = pages or {"p1": (1280, 720)}
    report = root / name
    (report / "definition" / "pages").mkdir(parents=True)
    (report / "definition" / "pages.json").write_text(
        json.dumps({"pageOrder": sorted(pages)}), encoding="utf-8")
    (report / "definition" / "version.json").write_text(
        json.dumps({"$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/versionMetadata/1.0.0/schema.json", "version": "2.0.0"}), encoding="utf-8")
    (report / "definition" / "report.json").write_text(json.dumps({
        "$schema": ("https://developer.microsoft.com/json-schemas/fabric/item/"
                    "report/definition/report/3.3.0/schema.json"),
        "layoutOptimization": "None", "themeCollection": {}}),
        encoding="utf-8")
    for page_id, (width, height) in pages.items():
        page_dir = report / "definition" / "pages" / page_id
        page_dir.mkdir(parents=True, exist_ok=True)
        (page_dir / "page.json").write_text(
            json.dumps({"displayName": page_id, "width": width,
                        "height": height}), encoding="utf-8")
    return report


def _instance(report: Path, pid: int = 111) -> dict:
    return {"pid": pid, "bridgeStatus": "connected",
            "currentFilePath": str(report.with_suffix(".pbip")),
            "hasUnsavedChanges": False, "reportDir": str(report),
            "pages": [{"id": "p1"}], "desktopVersion": "2.0-test"}




class FakePort:
    """Injectable modeling port with scripted readiness answers."""

    def __init__(self, readies: list[dict[str, Any]]) -> None:
        self._readies = readies
        self.calls: list[dict] = []
        self.closed = False

    def connect(self) -> dict[str, Any]:
        return {"model": "fake/model"}

    def readiness(self, scope: Any) -> dict[str, Any]:
        self.calls.append(scope.as_dict())
        index = min(len(self.calls) - 1, len(self._readies) - 1)
        result = dict(self._readies[index])
        if isinstance(result.get("scope_echo"), dict):
            result["scope_echo"] = dict(result["scope_echo"])
            result["scope_echo"].setdefault("source_sha256", scope.source_sha256)
        return result

    def query_scoped(self, dax: str, scope: Any,
                     max_rows: int = 100) -> dict[str, Any]:
        raise AssertionError("capture never runs scoped queries")

    def close(self) -> None:
        self.closed = True


def _ready(populated: bool = True, rowcount: int = 5,
           query_hash: str = "a" * 64, model: str = "fake/model",
           **extra: Any) -> dict[str, Any]:
    doc: dict[str, Any] = {"populated": populated,
                           "method": "modeling-mcp:repeat-query",
                           "scope_echo": {"model": model},
                           "rowcount": rowcount, "query_hash": query_hash,
                           "probe_table": "Sales", "data_rows": 42}
    doc.update(extra)
    return doc


































































def test_paeth_filtered_bytes_match_hand_derivation(tmp_path: Path) -> None:
    # Hand-derived Paeth forward filter for row1 (all base color) against
    # row0 (dark first pixel, base rest), 4px RGB: i<3 has no left/upper
    # neighbors against dark up bytes, so bytes pass through; i=3..5
    # cancel against equal left bytes; the rest cancel fully.
    shot = tmp_path / "paeth.png"
    _write_png(shot, 4, 2, filt=4)
    data = shot.read_bytes()
    pos, idat = 8, b""
    while pos + 8 <= len(data):
        (size,) = struct.unpack(">I", data[pos:pos + 4])
        kind = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + size]
        if kind == b"IDAT":
            idat += body
        if kind == b"IEND":
            break
        pos += 12 + size
    rows = zlib.decompress(idat)
    assert rows[13:26] == bytes([4, 0x20, 0x60, 0xC0] + [0] * 9)
