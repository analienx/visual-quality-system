"""Fast PNG unfiltering must equal the per-byte PNG spec algorithm."""
from __future__ import annotations

import random

import pytest

from vqs import evidence


def _reference(width, channels, pixels):
    stride, out, prev, o = width * channels, bytearray(), bytearray(width * channels), 0
    for _ in range(len(pixels) // (stride + 1)):
        kind, row = pixels[o], bytearray(pixels[o + 1:o + 1 + stride])
        o += 1 + stride
        for i in range(stride):
            left = row[i - channels] if i >= channels else 0
            up, corner = prev[i], prev[i - channels] if i >= channels else 0
            pick = left + up - corner
            d = abs(pick - left), abs(pick - up), abs(pick - corner)
            add = {0: 0, 1: left, 2: up, 3: (left + up) >> 1,
                   4: left if d[0] <= d[1] and d[0] <= d[2] else up if d[1] <= d[2] else corner}[kind]
            row[i] = (row[i] + add) & 0xFF
        out += row
        prev = row
    return bytes(out)


@pytest.mark.parametrize("channels", [1, 3, 4])
def test_every_filter_matches_the_spec(channels):
    rng = random.Random(channels)
    pixels = b"".join(bytes([rng.choice((0, 1, 2, 2, 3, 4))]) + rng.randbytes(37 * channels)
                      for _ in range(50))
    assert evidence._unfilter_scanlines(37, channels, pixels) == _reference(37, channels, pixels)


def test_cache_is_keyed_on_content_and_still_rejects_bad_filters():
    one = bytes([2]) + bytes(range(6)) + bytes([2]) + bytes(6)
    two = bytes([2]) + bytes(range(1, 7)) + bytes([2]) + bytes(6)
    with evidence.decode_cache_scope():
        assert evidence._unfilter_scanlines(2, 3, one) is evidence._unfilter_scanlines(2, 3, one)
    assert evidence._unfilter_scanlines(2, 3, two) == _reference(2, 3, two) != _reference(2, 3, one)
    with pytest.raises(ValueError):
        evidence._unfilter_scanlines(2, 3, bytes([5]) + bytes(6))


def _png(width, height, shade):
    import struct
    import zlib

    def chunk(tag, body):
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body))
    rows = b"".join(b"\x00" + bytes([shade]) * (width * 3) for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def test_file_cache_hits_by_bytes_and_respects_the_byte_budget(tmp_path, monkeypatch):
    a, b = tmp_path / "a.png", tmp_path / "b.png"
    a.write_bytes(_png(8, 8, 10))
    b.write_bytes(_png(8, 8, 20))
    with evidence.decode_cache_scope():
        first = evidence._decode_png(a)
        raw = evidence._unfilter_scanlines(first[0], first[2], first[3])
        assert evidence._decode_png(a) is first
        assert evidence._unfilter_scanlines(first[0], first[2], first[3]) is raw
        stats = evidence.decode_cache_stats()
        assert stats["hits"] == 2 and stats["misses"] == 2 and stats["evictions"] == 0
        assert stats["retained_bytes"] == 200 + 192 == stats["peak_bytes"]
        # A changed file never hits, even at the same path.
        a.write_bytes(_png(8, 8, 30))
        assert evidence._decode_png(a)[3] != first[3]
    # Budget enforced in bytes: one inflated frame of 8*(1+24)=200 bytes;
    # peak is what was actually retained, never the transient overshoot.
    monkeypatch.setattr(evidence, "_CACHE_BUDGET_BYTES", 200)
    with evidence.decode_cache_scope():
        frame = evidence._decode_png(a)
        evidence._unfilter_scanlines(frame[0], frame[2], frame[3])
        evidence._decode_png(b)
        stats = evidence.decode_cache_stats()
        assert stats["evictions"] == 2 and stats["retained_bytes"] == 200 == stats["peak_bytes"]
        assert stats["entries"] == 1
    # Admission: an entry larger than the whole budget is never held.
    monkeypatch.setattr(evidence, "_CACHE_BUDGET_BYTES", 199)
    with evidence.decode_cache_scope():
        evidence._decode_png(b)
        stats = evidence.decode_cache_stats()
        assert stats["rejected"] == 1 and stats["entries"] == 0 and stats["peak_bytes"] == 0


def test_cache_belongs_to_one_run_and_is_freed_even_on_error(tmp_path):
    a = tmp_path / "a.png"
    a.write_bytes(_png(8, 8, 10))
    # Outside a run nothing is cached.
    assert evidence._decode_png(a) is not evidence._decode_png(a)
    assert evidence.decode_cache_stats()["entries"] == 0
    with pytest.raises(RuntimeError), evidence.decode_cache_scope():
        kept = evidence._decode_png(a)
        assert evidence._decode_png(a) is kept
        raise RuntimeError("run failed")
    assert evidence.decode_cache_stats()["entries"] == 0
    # A command inside a run joins the run's cache; the run still owns it.
    with evidence.decode_cache_scope():
        outer = evidence._decode_png(a)
        with evidence.decode_cache_scope():
            assert evidence._decode_png(a) is outer
        assert evidence._decode_png(a) is outer
        assert evidence.decode_cache_stats()["hits"] == 2
    assert evidence.decode_cache_stats()["entries"] == 0
    # Separate runs never share frames.
    with evidence.decode_cache_scope():
        assert evidence._decode_png(a) is not outer


def test_replacing_a_key_drops_the_old_identity_mapping():
    # Re-review R9b: two equal buffers stored under one key (a concurrent
    # duplicate miss) must leave exactly one object referenced.
    first, second = (8, 8, 3, bytes(4)), (8, 8, 3, bytearray(4))
    with evidence.decode_cache_scope():
        evidence._cache_put(("png", "d"), first, 4, "d")
        evidence._cache_put(("png", "d"), second, 4, "d")
        cache = evidence._RUN_CACHE.get()
        assert list(cache.digest_by_id) == [id(second[3])]
        assert evidence.decode_cache_stats()["retained_bytes"] == 4
        assert evidence._file_digest_of(first[3]) is None
        assert evidence._file_digest_of(second[3]) == "d"


def test_corrupt_file_is_never_cached(tmp_path):
    bad = tmp_path / "bad.png"
    data = bytearray(_png(4, 4, 5))
    data[-20] ^= 0xFF  # corrupt a CRC-checked byte
    bad.write_bytes(bytes(data))
    with evidence.decode_cache_scope():
        for _ in range(2):
            with pytest.raises(ValueError):
                evidence._decode_png(bad)
        assert evidence.decode_cache_stats()["entries"] == 0


@pytest.mark.parametrize("channels", [1, 3, 4])
def test_flat_runs_take_the_fast_path_and_still_match_the_spec(channels):
    # Screenshot-like rows: long zero runs under constant and non-constant
    # upper rows (the latter must NOT be copied as "repeat left" for Paeth).
    rng = random.Random(10 + channels)
    width, rows = 64, []
    for n in range(40):
        kind = (1, 4, 4, 2, 0, 3)[n % 6]
        body = bytearray(width * channels)
        for i in rng.sample(range(len(body)), 6):
            body[i] = rng.randrange(256)
        rows.append(bytes([kind]) + bytes(body))
    rows[7] = bytes([0]) + rng.randbytes(width * channels)
    rows[8] = bytes([4]) + bytes(width * channels)  # zero Paeth row under a noisy row
    pixels = b"".join(rows)
    assert evidence._unfilter_uncached(width, channels, pixels) == _reference(width, channels, pixels)
