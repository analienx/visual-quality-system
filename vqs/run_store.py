"""Private run-evidence store: append-only events plus atomic manifests (WP-02).

Layout per run (under a private root that Git ignores)::

    <root>/<run-id>/events.jsonl    # appended JSON lines, fsynced per write
    <root>/<run-id>/manifest.json   # written atomically via tmp + os.replace

The store never executes, renders, or approves anything. A killed run simply
stops appending; reopening replays every event written before the kill, and an
attempt without a terminal event reads back as ``blocked``, never green.
Artifact claims use exclusive lock files: a second claimant is refused (it
must queue), so two agents can never own one artifact or Desktop PID.

Integrity rules (issue #22): run/lock ids are single path segments on both
Windows and POSIX (traversal is rejected, never sanitized); only a terminal
``completed``/``failed``/``blocked`` status seals a run, and only when the
FINAL event is that terminal event; sealed runs are immutable (further
appends are rejected, never silently applied); the sealed manifest binds an
event-log digest so post-seal tampering is detectable via :func:`verify_seal`.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

TERMINAL_EVENTS = frozenset({"completed", "failed", "blocked"})
MANIFEST_LIMIT = 32 * 1024 * 1024


def _manifest(run_dir: Path) -> Any:
    with (Path(run_dir) / "manifest.json").open("rb") as stream:
        raw = stream.read(MANIFEST_LIMIT + 1)
    if len(raw) > MANIFEST_LIMIT:
        raise ValueError("manifest size limit exceeded")
    return json.loads(raw.decode("utf-8"))


def _uses_result(run_dir: Path, manifest: Any) -> bool:
    return isinstance(manifest, dict) and (
        "schema" in manifest and manifest.get("pipeline") == "vqs.run/1"
        or "schema" in manifest and str(manifest["schema"]).startswith("vqs.run-manifest/")
        or os.path.lexists(Path(run_dir) / "result.json")
    )


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as stream:
        stream.write(text)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(tmp, path)


def _validate_name(name: object, what: str) -> str:
    """Accept one safe path segment; reject traversal/absolute/empty ids."""
    if not isinstance(name, str) or not name:
        raise ValueError(f"{what} must be a non-empty string")
    if "\x00" in name:
        raise ValueError(f"{what} contains NUL: {name!r}")
    if "/" in name or "\\" in name or ":" in name:
        raise ValueError(f"{what} must be one path segment: {name!r}")
    if name in (".", "..") or Path(name).is_absolute() or Path(name).name != name:
        raise ValueError(f"{what} is not a plain name: {name!r}")
    return name


def _has_link(path: object) -> bool:
    """True for symlinks and (Windows) junctions."""
    text = str(path)
    if os.path.islink(text):
        return True
    isjunction = getattr(os.path, "isjunction", None)
    return bool(isjunction is not None and isjunction(text))


def _resolve_artifact(run_dir: Path, rel: object) -> Path | None:
    """Resolve a sealed artifact path; None when it escapes or links out.

    R16: every component from the run dir down must be a real
    file/directory inside the run. A symlink or junction child —
    even one pointing back inside — refuses, so foreign bytes can
    never seal or verify as run evidence, and cleanup never follows
    the link to a foreign target.
    """
    if not isinstance(rel, str) or not rel or rel.startswith(("/", "\\")):
        return None
    if "\x00" in rel:
        return None
    current = Path(run_dir)
    for part in rel.replace("\\", "/").split("/"):
        if part in ("", ".", ".."):
            return None
        current = current / part
        if _has_link(current):
            return None
    base = os.path.normcase(os.path.realpath(str(run_dir)))
    target = os.path.normcase(os.path.realpath(str(current)))
    if os.path.commonpath([base, target]) != base:
        return None
    return current


def _within(root: Path, path: Path) -> bool:
    """True when path resolves inside root (Windows/POSIX aware)."""
    base = os.path.normcase(os.path.abspath(str(root)))
    target = os.path.normcase(os.path.abspath(str(path)))
    return os.path.commonpath([base, target]) == base


def create_run(root: Path, run_id: str, manifest: dict) -> Path:
    """Create a run directory with an atomic manifest; fail if it exists."""
    _validate_name(run_id, "run_id")
    run_dir = Path(root) / run_id
    if not _within(Path(root), run_dir):
        raise ValueError(f"run_id escapes the run root: {run_id!r}")
    run_dir.mkdir(parents=True, exist_ok=False)
    payload = dict(manifest)
    payload.setdefault("run_id", run_id)
    payload.setdefault("status", "active")
    _atomic_write(run_dir / "manifest.json", json.dumps(payload, indent=2))
    (run_dir / "events.jsonl").write_text("", encoding="utf-8")
    return run_dir


def append_event(run_dir: Path, event: dict) -> None:
    """Append one JSON event; reject unknown, sealed, or terminal runs."""
    log = Path(run_dir) / "events.jsonl"
    if not log.is_file():
        raise FileNotFoundError(f"Unknown run directory: {run_dir}")
    if not isinstance(event, dict):
        raise TypeError(f"Event must be an object: {type(event).__name__}")
    try:
        manifest = _manifest(run_dir)
    except (OSError, ValueError, RecursionError) as exc:
        raise ValueError(f"Run manifest unreadable: {run_dir}") from exc
    if isinstance(manifest, dict) and manifest.get("sealed") is True:
        raise ValueError(f"Run is sealed; start a new attempt: {run_dir}")
    if _uses_result(run_dir, manifest):
        from .result_store import _bytes, _log, canonical, read_open_manifest

        read_open_manifest(Path(run_dir))
        events = _log(Path(run_dir))[1] if log.stat().st_size else []
        if not events:
            _bytes(log)
        if events and events[-1].get("kind") in tuple(TERMINAL_EVENTS):
            raise ValueError("Run already has a terminal event; start a new attempt")
        with log.open("ab") as stream:
            stream.write(canonical(event))
            stream.flush()
            os.fsync(stream.fileno())
        return
    events = read_events(run_dir)
    if events and events[-1].get("kind") in TERMINAL_EVENTS:
        raise ValueError("Run already has a terminal event; "
                         f"start a new attempt: {run_dir}")
    with log.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(event, ensure_ascii=False) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def read_events(run_dir: Path) -> list[dict]:
    """Replay every event in order; corrupt lines raise instead of skipping.

    Events end at ``\\n`` only. ``str.splitlines`` also breaks at U+2028,
    U+2029 and U+0085, which ``append_event`` leaves raw inside JSON
    strings, so one report-derived name holding them split an event and
    made the whole log unreadable.
    """
    events = []
    for line in (Path(run_dir) / "events.jsonl").read_text(encoding="utf-8").split("\n"):
        if line.strip():
            value = json.loads(line)
            if not isinstance(value, dict):
                raise ValueError(f"Corrupt event line in {run_dir}")
            events.append(value)
    return events


def _canonical_manifest_sha256(manifest: dict) -> str:
    """Canonical digest of the sealed payload (F19; excludes itself)."""
    trimmed = {key: value for key, value in manifest.items()
               if key != "sealed_sha256"}
    return digest_bytes(json.dumps(trimmed, sort_keys=True, ensure_ascii=False).encode("utf-8"))


def seal_run(run_dir: Path, status: str, artifacts: dict | None = None,
             environment: dict | None = None,
             bindings: dict[str, Any] | None = None) -> dict:
    """Seal a run manifest; the final event must be the matching terminal one.

    Records ``status`` (completed/failed/blocked only), artifact digests,
    backend versions, optional input/tool bindings (P1-13), the event count,
    and a digest of the raw event log so the manifest can never contradict
    the log and post-seal tampering is detectable.
    """
    if status not in TERMINAL_EVENTS:
        raise ValueError(f"Only a terminal status seals a run: {status!r}")
    manifest_path = Path(run_dir) / "manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"Run manifest unreadable: {run_dir}") from exc
    manifest_ok = isinstance(manifest, dict)
    if not manifest_ok:
        raise ValueError(f"Run manifest is not an object: {run_dir}")
    if _uses_result(run_dir, manifest):
        raise ValueError("Coordinator manifests require a verified result receipt")
    if manifest.get("sealed") is True:
        raise ValueError(f"Run is already sealed: {run_dir}")
    events = read_events(run_dir)
    if not events or events[-1].get("kind") != status:
        raise ValueError("Sealing requires the final event itself to be the "
                         f"matching terminal event: {status!r}")
    manifest["status"] = status
    manifest["artifacts"] = dict(artifacts or {})
    manifest["environment"] = dict(environment or {})
    if bindings is not None:
        manifest["bindings"] = dict(bindings)
    manifest["event_count"] = len(events)
    manifest["events_sha256"] = digest_bytes(
        (Path(run_dir) / "events.jsonl").read_bytes())
    claimed = manifest.get("artifacts")
    if isinstance(claimed, dict):
        for name, entry in claimed.items():
            if (isinstance(entry, dict)
                    and isinstance(entry.get("sha256"), str)
                    and isinstance(entry.get("path"), str)
                    and _resolve_artifact(Path(run_dir), entry["path"]) is None):
                raise ValueError(f"Sealed artifact escapes the run directory "
                                 f"or passes through a link: {name}")
    manifest["sealed"] = True
    manifest["sealed_sha256"] = _canonical_manifest_sha256(manifest)
    _atomic_write(manifest_path, json.dumps(manifest, indent=2))
    return manifest


def verify_seal(run_dir: Path) -> list[dict[str, Any]]:
    """Recompute seal bindings; an empty list means the seal is valid."""
    try:
        manifest = _manifest(run_dir)
    except (OSError, ValueError, RecursionError):
        return [{"rule": "seal_manifest_unreadable"}]
    if _uses_result(run_dir, manifest):
        from .result_store import ReceiptError, read_result

        try:
            read_result(run_dir)
        except ReceiptError as exc:
            return [{"rule": "seal_result_unverifiable", "detail": str(exc)}]
        return []
    if not isinstance(manifest, dict) or manifest.get("sealed") is not True:
        return [{"rule": "seal_missing"}]
    issues: list[dict[str, Any]] = []
    sealed = manifest.get("sealed_sha256")
    if not isinstance(sealed, str) or sealed != _canonical_manifest_sha256(manifest):
        issues.append({"rule": "seal_manifest_tampered"})
    try:
        events = read_events(run_dir)
        raw = (Path(run_dir) / "events.jsonl").read_bytes()
    except (OSError, ValueError):
        return [{"rule": "seal_log_unreadable"}]
    if manifest.get("status") not in tuple(TERMINAL_EVENTS):
        issues.append({"rule": "seal_status_invalid"})
    if manifest.get("event_count") != len(events):
        issues.append({"rule": "seal_count_mismatch"})
    if manifest.get("events_sha256") != digest_bytes(raw):
        issues.append({"rule": "seal_log_tampered"})
    if not events or events[-1].get("kind") != manifest.get("status"):
        issues.append({"rule": "seal_terminal_mismatch"})
    artifacts = manifest.get("artifacts")
    if isinstance(artifacts, dict):
        for name, entry in artifacts.items():
            if not (isinstance(entry, dict)
                    and isinstance(entry.get("sha256"), str)
                    and isinstance(entry.get("path"), str)):
                continue
            target = _resolve_artifact(Path(run_dir), entry["path"])
            if target is None:
                issues.append({"rule": "seal_artifact_unverifiable",
                               "artifact": name,
                               "detail": "path escapes the run directory or "
                                         "passes through a link"})
                continue
            try:
                actual = digest_bytes(target.read_bytes())
            except OSError:
                issues.append({"rule": "seal_artifact_unverifiable",
                               "artifact": name,
                               "detail": "artifact bytes unreadable"})
                continue
            if actual != entry["sha256"]:
                issues.append({"rule": "seal_artifact_tampered",
                               "artifact": name})
    return issues


def run_status(run_dir: Path) -> str:
    """Final event kind when terminal, else ``blocked`` (never a stale green)."""
    try:
        manifest = _manifest(run_dir)
    except (OSError, ValueError, RecursionError):
        return "blocked"
    if _uses_result(run_dir, manifest):
        if verify_seal(run_dir):
            return "blocked"
        return manifest["status"]
    events = read_events(run_dir)
    if events and events[-1].get("kind") in tuple(TERMINAL_EVENTS):
        return str(events[-1]["kind"])
    return "blocked"


# An ownerless lock may be taken over only after it has gone untouched this
# long. Age alone does not prove the claimant died: a live process can be
# paused (SIGSTOP, swap, a VM suspend, a slow network filesystem) for
# longer than this between creating a lock and writing its owner. Only the
# takeover guard makes a takeover safe against such a claim in flight, so
# every publication path that is not atomic must hold that guard too.
STALE_LOCK_SECONDS = 60.0


def _lock_identity(lock: Path) -> tuple[int, int, int, int] | None:
    try:
        info = lock.stat()
    except OSError:
        return None
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)


def _stale_lock(lock: Path) -> tuple[int, int, int, int] | None:
    """Identity of an abandoned lock: no owner and untouched for a while."""
    identity = _lock_identity(lock)
    if (identity is None
            or time.time() - identity[3] / 1e9 < STALE_LOCK_SECONDS):
        return None
    try:
        record = json.loads(lock.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        record = None
    if isinstance(record, dict) and isinstance(record.get("owner"), str):
        return None
    return identity


def _publish_lock(lock: Path, payload: str) -> bool:
    """Create ``lock`` holding ``payload``; False when it already exists.

    The record is written to a private file first and hard-linked into
    place, which fails if the lock exists, so no other claimant can ever
    observe a live claim without its owner. Where hard links are
    unsupported (FAT, some shares) it falls back to exclusive create.
    """
    temp = lock.with_name(f".{lock.name}.{os.getpid()}.{os.urandom(6).hex()}.tmp")
    try:
        with open(temp, "x", encoding="utf-8") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temp, lock)
            return True
        except FileExistsError:
            return False
        except OSError:
            pass
    finally:
        try:
            temp.unlink()
        except OSError:
            pass
    # Hard links are unavailable here, so publication is two steps:
    # exclusive create, then write the owner. Between them the lock is
    # observably ownerless, and a claimant paused past STALE_LOCK_SECONDS
    # would let a takeover remove it while this claim is still live --
    # admitting two owners for one artifact. Hold the same guard a
    # takeover must hold, so the two can never interleave.
    try:
        with open(_guard_path(lock), "a+b") as guard:
            if not _lock_guard(guard):
                # A takeover is in flight, or this filesystem supports
                # neither hard links nor advisory locks. Either way no
                # exclusive lease can be published safely: queue rather
                # than publish one that is not exclusive.
                return False
            try:
                try:
                    fd = os.open(str(lock),
                                 os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                except FileExistsError:
                    return False
                try:
                    with os.fdopen(fd, "w", encoding="utf-8") as stream:
                        stream.write(payload)
                        stream.flush()
                        os.fsync(stream.fileno())
                except OSError:
                    # Never leave an ownerless lock behind for a takeover.
                    try:
                        lock.unlink()
                    except OSError:
                        pass
                    return False
                return True
            finally:
                _unlock_guard(guard)
    except OSError:
        return False


def _guard_path(lock: Path) -> Path:
    # Kept, never deleted: removing it would let a second guard file with a
    # different identity be locked while the first is still held.
    return lock.with_name(lock.name + ".takeover")


def _lock_guard(stream: Any) -> bool:
    """Exclusive, non-blocking OS byte-range lock on an open guard file.

    Built-in locking (msvcrt on Windows, fcntl elsewhere) is released by the
    OS when its holder exits, so the guard can never go stale. False when
    another handle holds it or locking is unsupported.
    """
    try:
        if os.name == "nt":
            import msvcrt

            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _unlock_guard(stream: Any) -> None:
    # Closing the file also drops a POSIX flock.
    if os.name == "nt":
        import msvcrt

        try:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass


def _take_over_abandoned(lock: Path) -> bool:
    """Remove an abandoned lock under the takeover guard; True if removed.

    Only a takeover ever deletes a lock it does not own, and each one
    re-checks the lock while holding the guard, so it can never delete a
    claim that another takeover published in the meantime. Ordinary
    contention (a live, owned lock) never touches the guard.
    """
    if _stale_lock(lock) is None:
        return False
    try:
        with open(_guard_path(lock), "a+b") as guard:
            if not _lock_guard(guard):
                return False
            try:
                identity = _stale_lock(lock)
                if identity is None or _lock_identity(lock) != identity:
                    return False
                lock.unlink()
                return True
            finally:
                _unlock_guard(guard)
    except OSError:
        return False


def claim_artifact(lock_dir: Path, artifact_id: str, owner: str) -> bool:
    """Claim exclusive ownership; False means another owner holds it (queue)."""
    _validate_name(artifact_id, "artifact_id")
    Path(lock_dir).mkdir(parents=True, exist_ok=True)
    lock = Path(lock_dir) / (artifact_id + ".lock")
    if not _within(Path(lock_dir), lock):
        raise ValueError(f"artifact_id escapes the lock directory: {artifact_id!r}")
    payload = json.dumps({"artifact": artifact_id, "owner": owner})
    for attempt in (0, 1):
        if _publish_lock(lock, payload):
            return True
        # An interrupted claim (kill, full disk) can leave a lock with no
        # owner record, which would block this artifact for good. Take it
        # over once, and only if it is old and still the same file; a lock
        # with a readable owner is always respected.
        if attempt or not _take_over_abandoned(lock):
            return False
    return False


def release_artifact(lock_dir: Path, artifact_id: str, owner: str) -> bool:
    """Release a claim; False when held by someone else or not held."""
    _validate_name(artifact_id, "artifact_id")
    lock = Path(lock_dir) / (artifact_id + ".lock")
    if not _within(Path(lock_dir), lock):
        raise ValueError(f"artifact_id escapes the lock directory: {artifact_id!r}")
    try:
        record = json.loads(lock.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        # Unreadable, half-written or non-UTF-8 lock: ownership cannot be
        # proved, so refuse the release instead of crashing the caller.
        # The file is kept as evidence; `claim_artifact` is what recovers
        # from it, by taking over an ownerless lock once it is stale.
        return False
    if not isinstance(record, dict) or record.get("owner") != owner:
        return False
    lock.unlink()
    return True


def digest_bytes(data: bytes) -> str:
    """SHA256 helper for pinning source/model/contract bytes."""
    return hashlib.sha256(data).hexdigest()
