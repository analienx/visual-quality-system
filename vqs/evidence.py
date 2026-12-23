"""Source-bound report/Word page evidence, ported from PBIPDocumenter VQS.

A passed JSON checklist is not proof that the reviewer actually inspected pixels.
The separate rule/data/render stages must also pass before release approval.

This module additionally owns the trusted evidence-store abstraction used by
release acceptance: a SHA-256 digest only becomes evidence when a trusted
store resolves it to bytes, recomputes the digest, and returns the envelope
for source/environment/scope binding. Caller-supplied mappings are never a
store. :class:`TestEvidenceStore` is an explicitly untrusted unit-test double.
"""
from __future__ import annotations

import contextlib
import contextvars
import hashlib
import re
import struct
import threading
import zlib
from collections import OrderedDict
from pathlib import Path
from typing import Any


def digest(path: Path) -> str:
    """SHA-256 over a file, enforcing the encoded-size cap first.

    T08: the file size is capped before any bulk read and the hash
    streams in chunks, so oversized inputs are refused before
    unbounded allocation. Raises ValueError when over the cap.
    """
    try:
        if path.stat().st_size > _PNG_FILE_CAP:
            raise ValueError(f"Evidence file exceeds size cap: {path}")
    except OSError:
        pass  # the read below surfaces missing files exactly as before
    digestor = hashlib.sha256()
    total = 0
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            total += len(chunk)
            if total > _PNG_FILE_CAP:
                raise ValueError(f"Evidence file exceeds size cap: {path}")
            digestor.update(chunk)
    return digestor.hexdigest()


def png_size(path: Path) -> tuple[int, int]:
    """Check PNG signature, chunk bounds, CRCs and final IEND, not only the header."""
    with path.open("rb") as stream:
        if stream.read(8) != b"\x89PNG\r\n\x1a\n":
            raise ValueError(f"Invalid PNG signature: {path}")
        size = None
        data_seen = end_seen = False
        for _ in range(100000):
            header = stream.read(8)
            if len(header) != 8:
                break
            length, tag = struct.unpack(">I4s", header)
            if length > 100_000_000:
                raise ValueError(f"Oversized PNG chunk: {path}")
            payload, check = stream.read(length), stream.read(4)
            if len(payload) != length or len(check) != 4:
                raise ValueError(f"Truncated PNG chunk: {path}")
            if zlib.crc32(tag + payload) != struct.unpack(">I", check)[0]:
                raise ValueError(f"Corrupt PNG chunk: {path}")
            if tag == b"IHDR":
                if size is not None or length != 13:
                    raise ValueError(f"Invalid PNG header: {path}")
                size = struct.unpack(">II", payload[:8])
            elif tag == b"IDAT":
                data_seen = True
            elif tag == b"IEND":
                end_seen = True
                break
        if size is None or not data_seen or not end_seen or not all(1 <= x <= 20000 for x in size):
            raise ValueError(f"Incomplete PNG image: {path}")
        return size


_PNG_PIXEL_CAP = 256 * 1024 * 1024
_PNG_BLOB_CAP = 64 * 1024 * 1024
_PNG_FILE_CAP = 80 * 1024 * 1024


def _decode_png(path: Path) -> tuple[int, int, int, bytes]:
    """Cached by the exact file bytes; see _decode_png_uncached."""
    from .stage_timer import stage
    with stage("png_read"):
        try:
            if path.stat().st_size > _PNG_FILE_CAP:
                raise ValueError(f"PNG file exceeds decode cap: {path}")
        except OSError:
            pass  # the read below surfaces missing files exactly as before
        raw = path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
    hit = _cache_get(("png", digest))
    if hit is not None:
        return hit
    with stage("png_inflate"):
        out = _decode_png_raw(path, raw)
    _cache_put(("png", digest), out, len(out[3]), digest)
    return out


def _decode_png_raw(path: Path, raw: bytes) -> tuple[int, int, int, bytes]:
    """Walk chunks, inflate IDAT and check filters; ValueError when undecodable.

    S12: the file size is capped before any read (the running IDAT
    total plus header/ancillary headroom), the IHDR-declared type
    and dimensions gate every later allocation — a hostile size
    claim fails before any IDAT body is kept — and inflation is
    incremental against the exact declared pixel count, so neither
    a burst of chunks nor a lying stream can exhaust memory.
    Only 8-bit non-interlaced grayscale/truecolor/truecolor+alpha
    are supported; every scanline filter byte must be 0-4.
    """
    if raw[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"Invalid PNG signature: {path}")
    position = 8
    dims: tuple[int, int, int] | None = None
    parts: list[bytes] = []
    total = 0
    end = len(raw)
    while True:
        if position + 8 > end:
            raise ValueError(f"Truncated PNG chunk table: {path}")
        length, tag = struct.unpack(">I4s", raw[position:position + 8])
        if length > 100_000_000:
            raise ValueError(f"Oversized PNG chunk: {path}")
        body = raw[position + 8:position + 8 + length]
        check = raw[position + 8 + length:position + 12 + length]
        if len(body) != length or len(check) != 4:
            raise ValueError(f"Truncated PNG chunk: {path}")
        if zlib.crc32(tag + body) != struct.unpack(">I", check)[0]:
            raise ValueError(f"Corrupt PNG chunk: {path}")
        position += 12 + length
        if tag == b"IHDR":
            if dims is not None or length != 13:
                raise ValueError(f"Invalid PNG header: {path}")
            width, height, depth, color, _comp, _filter, interlace = struct.unpack(
                ">IIBBBBB", body)
            if depth != 8 or color not in (0, 2, 6) or interlace != 0:
                raise ValueError(f"Unsupported PNG image type "
                                 f"(depth={depth} color={color} interlace={interlace}): {path}")
            if not 1 <= width <= 20000 or not 1 <= height <= 20000:
                raise ValueError(f"Implausible PNG dimensions {width}x{height}: {path}")
            bpp = {0: 1, 2: 3, 6: 4}[color]
            if height * (1 + width * bpp) > _PNG_PIXEL_CAP:
                raise ValueError(f"PNG pixel content exceeds decode cap: {path}")
            dims = (width, height, bpp)
        elif tag == b"IDAT":
            if dims is None:
                raise ValueError(f"IDAT before IHDR: {path}")
            total += length
            if total > _PNG_BLOB_CAP:
                raise ValueError(f"PNG stream exceeds decode cap: {path}")
            parts.append(body)
        elif tag == b"IEND":
            break
    if dims is None or not parts:
        raise ValueError(f"Incomplete PNG image: {path}")
    width, height, bpp = dims
    expected = height * (1 + width * bpp)
    decompressor = zlib.decompressobj()
    chunks: list[bytes] = []
    produced = 0
    try:
        for part in parts:
            out = decompressor.decompress(part, expected - produced + 1)
            produced += len(out)
            chunks.append(out)
            if produced > expected:
                raise ValueError(
                    f"IDAT pixels exceed expected {expected}: {path}")
        tail = decompressor.flush()
        if tail:
            produced += len(tail)
            chunks.append(tail)
    except zlib.error as exc:
        raise ValueError(f"IDAT stream undecodable: {exc}") from exc
    if produced > expected:
        raise ValueError(f"IDAT pixels exceed expected {expected}: {path}")
    if not decompressor.eof or decompressor.unused_data:
        raise ValueError(f"IDAT stream has trailing data: {path}")
    pixels = b"".join(chunks)
    if len(pixels) != expected:
        raise ValueError(f"IDAT pixels {len(pixels)} != expected {expected}: {path}")
    stride = 1 + width * bpp
    for row in range(height):
        filter_type = pixels[row * stride]
        if filter_type > 4:
            raise ValueError(f"Unknown PNG filter type {filter_type} "
                             f"on row {row}: {path}")
    return width, height, bpp, pixels




# One run decodes each screenshot ~6 times (locate, crop, witness, compare).
# Run-scoped cache of inflated and unfiltered frames, keyed by the exact
# file bytes (or, for unknown input, the inflated bytes), so a changed file
# never hits. Owned by one run (decode_cache_scope) and dropped when it
# ends, error or not; outside a scope nothing is cached. Bounded by bytes:
# a frame is ~16 MB per form.
_CACHE_BUDGET_BYTES = 512 * 1024 * 1024


class _DecodeCache:
    def __init__(self, budget: int):
        self.lock = threading.Lock()
        self.entries: OrderedDict[tuple, tuple[Any, int]] = OrderedDict()
        self.budget = budget
        self.retained = 0
        self.stats = {"hits": 0, "misses": 0, "evictions": 0, "rejected": 0, "peak_bytes": 0}
        # id(inflated bytes) -> (that object, file digest); valid while cached.
        self.digest_by_id: dict[int, tuple[bytes, str]] = {}


_RUN_CACHE: contextvars.ContextVar[_DecodeCache | None] = contextvars.ContextVar("vqs_decode_cache", default=None)


def decode_cache_stats() -> dict[str, int]:
    cache = _RUN_CACHE.get()
    if cache is None:
        return {"hits": 0, "misses": 0, "evictions": 0, "rejected": 0, "peak_bytes": 0,
                "retained_bytes": 0, "entries": 0, "budget_bytes": 0}
    with cache.lock:
        return {**cache.stats, "retained_bytes": cache.retained,
                "entries": len(cache.entries), "budget_bytes": cache.budget}


@contextlib.contextmanager
def decode_cache_scope():
    """One run's decode cache: the outermost scope owns it and frees it on
    exit, error or not; an inner scope (a command inside a run) joins it."""
    if _RUN_CACHE.get() is not None:
        yield
        return
    token = _RUN_CACHE.set(_DecodeCache(_CACHE_BUDGET_BYTES))
    try:
        yield
    finally:
        _RUN_CACHE.reset(token)




def _cache_get(key: tuple):
    cache = _RUN_CACHE.get()
    if cache is None:
        return None
    with cache.lock:
        if key in cache.entries:
            cache.entries.move_to_end(key)
            cache.stats["hits"] += 1
            return cache.entries[key][0]
        cache.stats["misses"] += 1
        return None


def _cache_put(key: tuple, value, size: int, digest: str | None = None) -> None:
    cache = _RUN_CACHE.get()
    if cache is None:
        return
    with cache.lock:
        if size > cache.budget:  # admission: never hold more than the budget
            cache.stats["rejected"] += 1
            return
        if key in cache.entries:  # a concurrent duplicate miss: drop the old object fully
            old_value, old_size = cache.entries.pop(key)
            cache.retained -= old_size
            if key[0] == "png":
                cache.digest_by_id.pop(id(old_value[3]), None)
        cache.entries[key] = (value, size)
        cache.retained += size
        if digest is not None:
            cache.digest_by_id[id(value[3])] = (value[3], digest)
        while cache.retained > cache.budget:
            old, (value_old, n) = cache.entries.popitem(last=False)
            cache.retained -= n
            cache.stats["evictions"] += 1
            if old[0] == "png":
                cache.digest_by_id.pop(id(value_old[3]), None)
        cache.stats["peak_bytes"] = max(cache.stats["peak_bytes"], cache.retained)


def _file_digest_of(pixels: bytes) -> str | None:
    cache = _RUN_CACHE.get()
    if cache is None:
        return None
    with cache.lock:
        known = cache.digest_by_id.get(id(pixels))
    # The id alone could be a reused address: the object must be the same.
    return known[1] if known is not None and known[0] is pixels else None


def _unfilter_scanlines(width: int, channels: int, pixels: bytes) -> bytes:
    """Reconstruct original samples; raise on unknown filter types."""
    known = _file_digest_of(pixels)
    if known is not None:
        digest = "file:" + known
    else:
        digest = "inflated:" + hashlib.sha256(pixels).hexdigest()
    key = ("raw", digest, width, channels)
    hit = _cache_get(key)
    if hit is not None:
        return hit
    from .stage_timer import stage
    with stage("png_decode"):
        out = _unfilter_uncached(width, channels, pixels)
    _cache_put(key, out, len(out))
    return out


# Runs of >= 8 bytes where a Sub/Paeth row reduces to "repeat the left
# byte" (see _repeat_runs); shorter runs are cheaper in the byte loop.
_ZERO_RUN = re.compile(rb"\x00{8,}")


def _repeat_runs(row: bytearray, prev: bytes | None, channels: int, stride: int):
    """Spans [s, e), s >= channels, whose decoded bytes repeat the left pixel.

    Sub: filtered byte 0 means out = left. Paeth: when up == upper-left the
    predictor is exactly left (p = left, so its distance 0 wins), so a 0
    filtered byte there also means out = left. Flat screenshot regions are
    almost all such runs; they are copied by slice, the rest stays per byte.
    """
    mask = int.from_bytes(row, "little")
    if prev is not None:
        shifted = bytes(channels) + bytes(prev[:stride - channels])
        mask |= int.from_bytes(prev, "little") ^ int.from_bytes(shifted, "little")
    return [m.span() for m in _ZERO_RUN.finditer(mask.to_bytes(stride, "little"), channels)]


def _sub_span(row: bytearray, channels: int, start: int, stop: int) -> None:
    for index in range(start, stop):
        left = row[index - channels] if index >= channels else 0
        row[index] = (row[index] + left) & 0xFF


def _paeth_span(row: bytearray, previous: bytes, channels: int, start: int, stop: int) -> None:
    for index in range(start, stop):
        left = row[index - channels] if index >= channels else 0
        up = previous[index]
        upper = previous[index - channels] if index >= channels else 0
        pick = left + up - upper
        dist_left = abs(pick - left)
        dist_up = abs(pick - up)
        dist_corner = abs(pick - upper)
        if dist_left <= dist_up and dist_left <= dist_corner:
            row[index] = (row[index] + left) & 0xFF
        elif dist_up <= dist_corner:
            row[index] = (row[index] + up) & 0xFF
        else:
            row[index] = (row[index] + upper) & 0xFF


def _unfilter_uncached(width: int, channels: int, pixels: bytes) -> bytes:
    stride = width * channels
    low = int.from_bytes(bytes([0x7F]) * stride, "little")
    high = int.from_bytes(bytes([0x80]) * stride, "little")
    out = bytearray()
    previous = bytearray(stride)
    offset = 0
    rows = len(pixels) // (stride + 1)
    for _ in range(rows):
        kind = pixels[offset]
        offset += 1
        row = bytearray(pixels[offset:offset + stride])
        offset += stride
        if kind in (1, 4):
            done = 0
            for start, stop in [*_repeat_runs(row, previous if kind == 4 else None, channels, stride),
                                (stride, stride)]:
                if kind == 1:
                    _sub_span(row, channels, done, start)
                else:
                    _paeth_span(row, previous, channels, done, start)
                size = stop - start
                row[start:stop] = (row[start - channels:start] * (size // channels + 1))[:size]
                done = stop
        elif kind == 2:
            # Bytewise add mod 256 across the whole row: no carry leaves a byte.
            one, two = int.from_bytes(row, "little"), int.from_bytes(previous, "little")
            row = bytearray((((one & low) + (two & low)) ^ ((one ^ two) & high))
                            .to_bytes(stride, "little"))
        elif kind == 3:
            for index in range(stride):
                left = row[index - channels] if index >= channels else 0
                row[index] = (row[index] + ((left + previous[index]) >> 1)) & 0xFF
        elif kind != 0:
            raise ValueError(f"Unknown PNG filter type {kind}")
        out += row
        previous = row
    return bytes(out)




































