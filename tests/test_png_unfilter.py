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
    assert evidence._unfilter_scanlines(2, 3, one) is evidence._unfilter_scanlines(2, 3, one)
    assert evidence._unfilter_scanlines(2, 3, two) == _reference(2, 3, two) != _reference(2, 3, one)
    with pytest.raises(ValueError):
        evidence._unfilter_scanlines(2, 3, bytes([5]) + bytes(6))
