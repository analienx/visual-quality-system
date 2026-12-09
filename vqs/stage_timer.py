"""Diagnostic wall seconds per design stage; never evidence or authority.

Stages nest: png_decode, snapshot_queries and desktop_reload are spent
inside capture, witness or comparison, so the totals overlap by design.
shortcut: one process-wide table, reset per design run; key by run id if
design runs ever execute concurrently in one process.
"""
from __future__ import annotations

import threading
import time
from contextlib import contextmanager

_LOCK = threading.Lock()
_SECONDS: dict[str, float] = {}


def reset() -> None:
    with _LOCK:
        _SECONDS.clear()


@contextmanager
def stage(name: str):
    start = time.perf_counter()
    try:
        yield
    finally:
        with _LOCK:
            _SECONDS[name] = _SECONDS.get(name, 0.0) + time.perf_counter() - start


def seconds() -> dict[str, float]:
    with _LOCK:
        return {k: round(v, 3) for k, v in sorted(_SECONDS.items())}
