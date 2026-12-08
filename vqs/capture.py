"""Desktop capture: Bridge screenshots bound to an exact source revision.

``capture`` selects the Desktop instance that has the given report
open (exact PID + canonical path — never "whichever is open"), runs
Bridge ``screenshot-all``, and writes the ``capture-manifest.json``
that ``vqs request-review`` consumes. Anything unproven blocks with
the exact missing piece: no binary, no instance, wrong report,
unsaved changes, several instances without ``--pid``, missing or
corrupt page PNGs.

Manifest v2 additionally binds a canvas-size fit and scoped data
readiness (modeling-port row evidence queried twice). U3 measured
calibration: the PNG-to-canvas relation is MEASURED per page from
decoded pixels and cross-checked against uniform Bridge viewport
evidence (device pixels equal decoded pixels, measured scale equals
Bridge DPR) — never assumed from the requested ``--scale``. Genuine
host-DPI captures with a non-integer measured scale pass only with
that Bridge proof, recorded as ``effective_scale`` with the device
pixels, DPR, source image hashes, and tool versions. Malformed or
mixed viewports, non-uniform per-axis scales, and unproven upscales
block with a precise calibration reason. Size fit is still not
content proof — a same-size viewport slice passes the size gate;
content coverage remains unproven by geometry alone. When NO page
carries a viewport (the actual Bridge 1.0.0 contract exposes no
viewport/DPR metadata), capture records render identity instead of
failing the whole capture: the Bridge-attested page PNG stays bound
by exact PID/path/page/source (enough for whole-page perceptual
review) while ``geometry_calibration`` is ``blocked`` with the
reason — no coordinate transform is claimed, inferred, or
special-cased. Capture refuses to manifest
blank captures, below-minimum pixels, unproven
data, pre/post drift (source, target, or readiness), stale staging,
unsupported interactions and non-default saved states. Mixed-size
report pages (such as tooltips) retain page-specific canvas identity;
without a Bridge-proven transform, per-page coordinate calibration
remains blocked rather than being fabricated. An exclusive per-PID lease
serializes captures on one host. Set VQS_MODELING_AUTO=1 to attempt
a live modeling connection; otherwise pass a modeling port explicitly
or accept a manifest without data readiness (downstream blocks it).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from fractions import Fraction
from pathlib import Path
from typing import Any

from .powerbi.os_process import desktop_product_version

MIN_REVIEWABLE_PIXELS = 450


def _desktop_version(instance: dict[str, Any]) -> tuple[str | None, str | None]:
    """(version, source): Bridge first, else the PID's own executable."""
    reported = instance.get("desktopVersion")
    if isinstance(reported, str) and reported.strip():
        return reported, "bridge"
    pid = instance.get("pid")
    version = desktop_product_version(pid) if type(pid) is int else None
    return version, ("os-executable" if version else None)


def _bridge(args: list[str], timeout: int) -> tuple[int, str]:
    """Run the Bridge CLI; (returncode, combined output)."""
    binary = shutil.which("powerbi-desktop")
    if binary is None:
        raise FileNotFoundError("powerbi-desktop not on PATH")
    try:
        try:
            completed = subprocess.run(
                [binary, *args], capture_output=True, text=True,
                encoding="utf-8", errors="replace",
                timeout=timeout, check=False)
        except OSError as exc:
            # Fallback for .bat/.cmd shims un-runnable without a shell.
            # Inspect argv, not the rendered command line: list2cmdline
            # legitimately emits quotes around paths with spaces, so a
            # quote in the rendering is not hostile - but a metachar in
            # an argument means hostile output smuggled one in.
            if any(re.search(r'[&|^<>%!`$;()"\x00-\x1f]', arg)
                   for arg in args):
                raise OSError("Refusing shell fallback on metacharacters: "
                              f"{' '.join(args)}") from exc
            command = subprocess.list2cmdline([binary, *args])
            completed = subprocess.run(
                command, capture_output=True, text=True,
                encoding="utf-8", errors="replace",
                timeout=timeout, check=False, shell=True)
    except subprocess.TimeoutExpired as exc:
        raise OSError(f"Bridge timed out: {' '.join(args)}") from exc
    return completed.returncode, (completed.stdout + completed.stderr).strip()


def _same_path(left: str, right: str) -> bool:
    return os.path.normcase(os.path.abspath(left)) == os.path.normcase(
        os.path.abspath(right))


def select_instance(report_dir: str, pid: int | None,
                    wait_seconds: int, *,
                    status_payload: dict | None = None,
                    owned_candidate: bool = False) -> dict:
    """Pick the instance showing this report; raise blocked errors.

    ``status_payload`` injects an already-fetched Bridge status object
    (the runtime port path); None fetches live via the Bridge binary.
    The binding rule is identical either way.

    Save-state policy: Desktop builds can report hasUnsavedChanges
    for a freshly opened untouched report, so the flag alone proves
    nothing. User-owned instances keep the absolute refusal (a true
    flag blocks); ``owned_candidate`` may only pass True for a
    run-owned disposable candidate the run itself opened and bound
    (fresh PID + exact path + source digest + run lease), where the
    true flag is recorded, not treated as proof of user edits. A
    missing flag always refuses: unreported staleness is unprovable
    for anyone.
    """
    if status_payload is None:
        try:
            code, output = _bridge(
                ["status"], timeout=max(wait_seconds, 30) + 30)
        except FileNotFoundError as exc:
            raise LookupError(str(exc)) from exc
        if code != 0:
            raise LookupError(f"Bridge status failed: {output[:300]}")
        try:
            payload = json.loads(output)
        except ValueError as exc:
            raise LookupError(f"Bridge status is not JSON: {exc}") from exc
    else:
        payload = status_payload
    if not isinstance(payload, dict):
        raise TypeError("Bridge status is not a JSON object")
    instances = payload.get("instances", [])
    if not isinstance(instances, list):
        raise TypeError("Bridge status has no instances list")
    instances = [i for i in instances if isinstance(i, dict)]
    if not instances:
        raise LookupError("No running Power BI Desktop instance found")
    if pid is not None:
        matches = [i for i in instances
                   if str(i.get("pid")) == str(pid)]
        if not matches:
            raise LookupError(f"No Desktop instance with PID {pid}")
        instance = matches[0]
    else:
        if len(instances) > 1:
            open_files = ", ".join(
                f"PID {i.get('pid')}: {i.get('currentFilePath')}"
                for i in instances)
            raise LookupError("Several Desktop instances open; pass --pid. "
                              f"Open: {open_files}")
        instance = instances[0]
    if (not isinstance(instance.get("pid"), int)
            or isinstance(instance.get("pid"), bool)):
        raise TypeError("Bridge did not report a numeric PID; "
                        "refusing to capture")
    if not _same_path(str(instance.get("reportDir", "")), report_dir):
        raise LookupError(
            f"Desktop PID {instance.get('pid')} has "
            f"{instance.get('currentFilePath')} open, not {report_dir}")
    opened = instance.get("currentFilePath")
    if not isinstance(opened, str) or not opened.strip():
        raise LookupError("Bridge did not report an opened file path")
    # A Bridge status must not bind one reportDir to another PBIP wrapper.
    # The legacy synthetic port reports the .Report directory itself; when
    # Desktop supplies a real .pbip path, its sibling/stem must agree with
    # the selected PBIR directory before any screenshot can be trusted.
    if opened.lower().endswith(".pbip") and not _same_path(
            opened, str(Path(report_dir).with_suffix(".pbip"))):
        raise LookupError("Bridge currentFilePath contradicts reportDir; "
                          "refusing Desktop source identity")
    if instance.get("bridgeStatus", "connected") != "connected":
        raise LookupError("Desktop Bridge connection is not ready")
    if "hasUnsavedChanges" not in instance:
        raise LookupError("Bridge did not report a save state; refusing "
                          "to capture against unknown staleness")
    if instance.get("hasUnsavedChanges") and not owned_candidate:
        raise LookupError("Desktop has unsaved changes; save or revert, "
                          "then capture again")
    return instance


def _sha256(path: Path) -> str:
    """Bounded file hash; the shared evidence digest caps before reading."""
    from .evidence import digest

    return digest(path)


def _require_bridge() -> list[int]:
    """Gate on a proven Bridge version; LookupError names the gap."""
    from .powerbi.desktop import gate_bridge_version

    try:
        code, output = _bridge(["--version"], timeout=30)
    except FileNotFoundError as exc:
        raise LookupError(str(exc)) from exc
    if code != 0:
        raise LookupError(f"Bridge --version failed: {output[:300]}")
    gate = gate_bridge_version(output)
    if gate["verdict"] != "pass":
        raise LookupError(gate["reason"])
    return gate["version"]


def _require_fresh_staging(renders_path: Path) -> None:
    """Refuse a staging dir with stale files that could mix into evidence."""
    if not renders_path.exists():
        return
    stale = sorted(p.name for p in renders_path.iterdir())
    if stale:
        raise OSError("Staging is not fresh; refusing to mix evidence: "
                      + ", ".join(stale[:8]))


def _safe_page_id(page_id: str) -> str:
    """Reject page ids that escape the renders dir as filenames.

    Aligned with evidence.safe_render_name (leading dots, slashes,
    backslashes, drive colons rejected) so a manifest accepted here is
    never rejected downstream.
    """
    if (not isinstance(page_id, str) or not page_id or page_id != page_id.strip()
            or page_id.startswith(".") or "/" in page_id or "\\" in page_id
            or ":" in page_id):
        raise OSError(f"Unsafe page id for evidence filename: {page_id!r}")
    return page_id


def _png_pixels(path: Path) -> tuple[int, int, bool]:
    """Decode PNG pixels; (width, height, uniform). Raise when unverifiable.

    T08: decoding consolidates on the shared bounded evidence decoder
    (capped file, IHDR-gated allocation, incremental inflation), so
    production capture enforces the same bounds as review evidence.
    Supports 8-bit gray/RGB/RGBA, non-interlaced — the screenshot
    shape. Anything else (or truncated data) raises: unverifiable
    pixels never pass as proven captures.
    """
    from .evidence import _decode_png

    # Shared bounded decode raises ValueError carrying "Unsupported"
    # for non-screenshot pixel types, which the caller maps to an
    # Unsupported (vs Corrupt) capture exactly as before.
    width, height, channels, inflated = _decode_png(path)
    stride = width * channels
    first_pixel: bytes | None = None
    uniform = True
    previous = bytearray(stride)
    offset = 0
    for _ in range(height):
        kind = inflated[offset]
        offset += 1
        if kind > 4:
            raise ValueError("unknown PNG filter type")
        row = bytearray(inflated[offset:offset + stride])
        offset += stride
        for index in range(stride):
            left = row[index - channels] if index >= channels else 0
            up = previous[index]
            upper_left = previous[index - channels] if index >= channels else 0
            if kind == 1:
                row[index] = (row[index] + left) & 0xFF
            elif kind == 2:
                row[index] = (row[index] + up) & 0xFF
            elif kind == 3:
                row[index] = (row[index] + ((left + up) >> 1)) & 0xFF
            elif kind == 4:
                pick = left + up - upper_left
                dist_left = abs(pick - left)
                dist_up = abs(pick - up)
                dist_corner = abs(pick - upper_left)
                if dist_left <= dist_up and dist_left <= dist_corner:
                    row[index] = (row[index] + left) & 0xFF
                elif dist_up <= dist_corner:
                    row[index] = (row[index] + up) & 0xFF
                else:
                    row[index] = (row[index] + upper_left) & 0xFF
        for start in range(0, stride, channels):
            pixel = bytes(row[start:start + channels])
            if first_pixel is None:
                first_pixel = pixel
            elif pixel != first_pixel:
                uniform = False
                break
        if not uniform:
            break
        previous = row
    return width, height, uniform


def _screenshot_map(output: str) -> dict[str, dict[str, str]]:
    """Map pageId to its screenshot record from screenshot-all JSON output.

    R17: each record carries the Bridge-reported ``outputPath`` plus
    its ``viewport`` when the Bridge states one; viewports are
    measured evidence, never invented downstream.
    """
    try:
        start = output.index('{')
        payload, _ = json.JSONDecoder().raw_decode(output[start:])
    except (ValueError, IndexError) as exc:
        raise OSError("Cannot parse screenshot-all output") from exc
    if not isinstance(payload, dict):
        raise OSError("screenshot-all returned no screenshots list")
    shots = payload.get("screenshots", [])
    if not isinstance(shots, list):
        raise OSError("screenshot-all returned no screenshots list")
    mapping = {}
    for shot in shots:
        if isinstance(shot, dict) and shot.get("pageId"):
            record = {"outputPath": str(shot.get("outputPath", ""))}
            viewport = shot.get("viewport")
            if isinstance(viewport, str) and viewport:
                record["viewport"] = viewport
            mapping[str(shot["pageId"])] = record
    return mapping


def _bridge_payload(output: str) -> dict[str, Any]:
    """Decode an actual Bridge JSON result, including partial results."""
    try:
        start = output.index("{")
        payload, _ = json.JSONDecoder().raw_decode(output[start:])
    except (ValueError, IndexError) as exc:
        raise OSError("Bridge capture returned no parseable JSON") from exc
    if not isinstance(payload, dict):
        raise OSError("Bridge capture returned a non-object result")
    return payload


def _capture_failed_pages(*, expected: list[str], initial: str,
                          initial_code: int, instance: dict[str, Any],
                          renders_path: Path, scale: int, wait_seconds: int,
                          verify_identity: Any,
                          initial_all_requested: bool = True,
                          work: dict[str, int] | None = None) -> tuple[dict[str, dict[str, str]],
                                                        dict[str, Any]]:
    """Salvage successful all-page captures; retry ONLY failed pages.

    No visual evidence is accepted from a failed single-page operation,
    stale file, wrong explicit page identity, or a changed Desktop/source.
    Bounded to two extra attempts per failed page.
    """
    payload = _bridge_payload(initial)
    status = payload.get("status")
    if status is None and initial_code == 0 and isinstance(
            payload.get("screenshots"), list):
        status = "ok"  # Bridge/preview versions without a status field.
    if status not in ("ok", "success", "partial"):
        raise OSError(f"Bridge screenshot-all rejected: {initial[:400]}")
    if initial_code != 0 and status != "partial":
        raise OSError("Bridge screenshot-all exited unsuccessfully: "
                      + initial[:400])
    mapping = _screenshot_map(initial)
    failures = {str(item.get("pageId")): item.get("error", {})
                for item in payload.get("failures", [])
                if isinstance(item, dict) and item.get("pageId")}
    details: dict[str, Any] = {}
    recovery_deadline = time.monotonic() + 240
    for page_id in expected:
        shot = mapping.get(page_id, {})
        raw = shot.get("outputPath", "")
        if raw and Path(raw).is_file():
            details[page_id] = {"status": "captured", "method": "screenshot-all",
                                "attempts": 1}
            continue
        failure = failures.get(page_id, {})
        details[page_id] = {"status": "failed", "method": "screenshot",
                            "attempts": int(initial_all_requested), "error": failure}
        if isinstance(failure, dict) and failure.get("retryable") is False:
            details[page_id]["reason"] = "non-retryable bridge error"
            continue
        for attempt in (1, 2):
            if time.monotonic() >= recovery_deadline:
                details[page_id]["reason"] = "recovery wall-clock budget exhausted"
                break
            verify_identity()
            delay_ms = failure.get("retryAfterMs", 0) if isinstance(failure, dict) else 0
            if delay_ms:
                time.sleep(min(max(float(delay_ms) / 1000.0, 0), 4))
            target = renders_path / f".{page_id}.attempt-{attempt}.png"
            if target.exists():
                raise OSError(f"Unexpected stale retry image for {page_id}")
            started = time.monotonic()
            if work is not None:
                work["single_page_requests"] += 1
            try:
                code, output = _bridge(
                    ["screenshot", page_id, "--pid", str(instance["pid"]),
                     "--output", str(target), "--scale", str(scale),
                     "--wait-seconds", str(wait_seconds)],
                    timeout=min(75, max(45, wait_seconds + 15)))
            except OSError as exc:
                code, output = 1, str(exc)
            details[page_id]["attempts"] += 1
            details[page_id]["last_duration_seconds"] = round(
                time.monotonic() - started, 2)
            verify_identity()
            try:
                result = _bridge_payload(output)
            except OSError:
                result = {}
            explicit_id = result.get("pageId")
            if not explicit_id and isinstance(result.get("screenshot"), dict):
                explicit_id = result["screenshot"].get("pageId")
            if code == 0 and target.is_file() and (
                    explicit_id is None or explicit_id == page_id):
                mapping[page_id] = {"outputPath": str(target)}
                if isinstance(result.get("viewport"), str):
                    mapping[page_id]["viewport"] = result["viewport"]
                details[page_id].update(
                    status="captured",
                    method=("screenshot" if not initial_all_requested and attempt == 1
                            else "screenshot-retry"), error=None)
                break
            error = result.get("error", {})
            if not isinstance(error, dict):
                error = {"message": str(error)}
            if not error:
                error = {"message": output[-300:] or "no screenshot produced"}
            if explicit_id is not None and explicit_id != page_id:
                error = {"message": "page identity mismatch",
                         "returned_page_id": explicit_id, "retryable": False}
            details[page_id]["error"] = error
            if error.get("retryable") is False:
                break
            failure = error
    return mapping, {"initial_status": status,
                     "initial_exit_code": initial_code, "pages": details}

_VIEWPORT_RE = re.compile(r"^(\d+)x(\d+)@(\d+(?:\.\d+)?)x$")


def _parse_viewport(viewport: object) -> tuple[int, int, Fraction] | None:
    """Parse a Bridge viewport ``WxH@Dx`` into device pixels + DPR.

    Returns None for anything that is not a well-formed positive
    measurement — an unparseable viewport proves no transform and the
    caller blocks instead of guessing.
    """
    if not isinstance(viewport, str):
        return None
    match = _VIEWPORT_RE.match(viewport.strip())
    if match is None:
        return None
    width, height = int(match.group(1)), int(match.group(2))
    try:
        dpr = Fraction(match.group(3))
    except (ValueError, ZeroDivisionError):
        return None
    if width <= 0 or height <= 0 or dpr <= 0:
        return None
    return width, height, dpr


def _measured_calibration(*, canvas_width: int, canvas_height: int,
                          scale: int, ordered_pages: list[str],
                          pixels_by_page: dict[str, list[int]],
                          viewports_by_page: dict[str, object]) -> dict[str, Any]:
    """Derive measured full-canvas calibration or raise a precise OSError.

    U3: the PNG-to-canvas relation is MEASURED per page from decoded
    pixels and cross-checked against uniform Bridge viewport evidence —
    never assumed from the requested scale:

    - every page's measured per-axis scale must agree exactly (one
      uniform full-canvas transform), else
      ``calibration_nonuniform_scale`` (wrong aspect/content mapping);
    - when the Bridge reports a viewport for every page it must be
      well-formed and uniform; decoded PNG pixels must equal the
      Bridge-reported device pixels
      (``calibration_viewport_pixels_mismatch``) and the measured scale
      must equal the Bridge DPR (``calibration_dpr_mismatch``) — this
      measured path is what admits genuine host-DPI captures whose
      non-integer scale the requested ``--scale`` cannot describe;
    - a malformed viewport or mixed presence/shape across pages blocks
      (``calibration_viewport_unparseable`` /
      ``calibration_viewport_inconsistent``): an unproven transform
      never degrades silently into the strict path;
    - when NO page carries a viewport (the actual Bridge 1.0.0
      contract exposes no viewport/DPR metadata), capture records
      render identity, not geometry: the Bridge-attested page PNG is
      bound by exact PID/path/page/source (sufficient for
      whole-page perceptual review) while ``geometry_calibration``
      stays ``blocked`` with the precise reason. No pixel-to-PBIR
      coordinate transform is claimed, inferred from dimensions, or
      special-cased — coordinate-dependent evidence stays blocked
      downstream.
    """
    parsed: dict[str, tuple[int, int, Fraction]] = {}
    for page_id in ordered_pages:
        raw = viewports_by_page.get(page_id)
        if raw is None:
            continue
        footprint = _parse_viewport(raw)
        if footprint is None:
            raise OSError(
                f"calibration_viewport_unparseable for {page_id}: "
                f"Bridge viewport {raw!r} proves no transform")
        parsed[page_id] = footprint
    if parsed and len(parsed) != len(ordered_pages):
        raise OSError(
            "calibration_viewport_inconsistent: Bridge viewport present "
            "for some pages and absent for others; unproven transform")
    if parsed:
        if len(set(parsed.values())) != 1:
            raise OSError(
                "calibration_viewport_inconsistent: Bridge viewports "
                "differ across pages; unproven transform")
        device_w, device_h, dpr = next(iter(parsed.values()))
        measured: Fraction | None = None
        for page_id in ordered_pages:
            width, height = pixels_by_page[page_id]
            scale_w, scale_h = (Fraction(width, canvas_width),
                                Fraction(height, canvas_height))
            if scale_w != scale_h or (measured is not None
                                      and scale_w != measured):
                raise OSError(
                    f"calibration_nonuniform_scale for {page_id}: "
                    f"measured {width}x{height} against canvas "
                    f"{canvas_width}x{canvas_height} is not one uniform "
                    "scale; full canvas unproven")
            measured = scale_w
        assert measured is not None
        first_w, first_h = pixels_by_page[ordered_pages[0]]
        if (first_w, first_h) != (device_w, device_h):
            raise OSError(
                f"calibration_viewport_pixels_mismatch for "
                f"{ordered_pages[0]}: Bridge reports device "
                f"{device_w}x{device_h} but decoded "
                f"{first_w}x{first_h}")
        if measured != dpr:
            raise OSError(
                f"calibration_dpr_mismatch: measured scale {measured} "
                f"!= Bridge DPR {dpr} (requested scale {scale}); "
                "host-DPI transform unproven")
        first_raw = viewports_by_page[ordered_pages[0]]
        return {"canvas_width": canvas_width,
                "canvas_height": canvas_height,
                "scale": scale,
                "png_pixels": f"{first_w}x{first_h}",
                "method": "bridge-viewport-measured",
                "geometry_calibration": "proven",
                "viewport": first_raw,
                "viewport_device_pixels": [device_w, device_h],
                "viewport_dpr": str(dpr),
                "effective_scale": str(measured)}
    first = pixels_by_page[ordered_pages[0]] if ordered_pages else [0, 0]
    return {"canvas_width": canvas_width, "canvas_height": canvas_height,
            "scale": scale, "png_pixels": f"{first[0]}x{first[1]}",
            "method": "bridge-page-identity",
            "geometry_calibration": "blocked",
            "geometry_reason": ("no-bridge-viewport: the Bridge exposes "
                                "no viewport/DPR metadata, so no "
                                "pixel-to-PBIR coordinate transform is "
                                "proven; this record binds render identity "
                                "(exact PID/path/page/source PNG) for "
                                "whole-page perceptual review only")}


def _resolve_modeling(modeling: Any, target_pid: int | None = None,
                      live_data: bool = False) -> tuple[Any, bool]:
    """Resolve the modeling port: explicit, auto (env opt-in), or skipped.

    Returns (port_or_None, owned). Owned ports are closed by capture;
    injected ones belong to the caller.
    """
    if modeling is not None:
        return modeling, False
    if not live_data and os.environ.get("VQS_MODELING_AUTO") != "1":
        return None, False
    from .powerbi.modeling import StdioModelingClient

    return StdioModelingClient(target_pid=target_pid), True


def _capture_manifest(*, source_sha256: str, page_images: dict[str, str],
                      files: dict[str, str], pixels: dict[str, list[int]],
                      canvas: tuple[int, int], scale: int,
                      bridge_version: list[int], desktop: dict[str, Any],
                      viewport: str | None = None) -> dict[str, Any]:
    """Assemble a capture manifest from measured inputs (pure, unit-testable).

    R17: the calibration viewport comes ONLY from Bridge
    screenshot-all output. An absent viewport stays absent —
    downstream calibration checks then block honestly — instead of
    being invented here.
    """
    calibration: dict[str, Any] = {"canvas_width": canvas[0],
                                  "canvas_height": canvas[1],
                                  "scale": scale}
    if viewport is not None:
        calibration["viewport"] = viewport
    return {"source_sha256": source_sha256,
            "page_images": dict(page_images),
            "files": dict(files),
            "pixels": {page: list(size) for page, size in pixels.items()},
            "canvas": [canvas[0], canvas[1]],
            "scale": scale,
            "bridge_version": list(bridge_version),
            "desktop": dict(desktop),
            "calibration": calibration}


def _prime_owned_model(report_path: Path, instance: dict, page_id: str,
                       scale: int, wait_seconds: int, source_before: str
                       ) -> dict[str, Any]:
    """Render one disposable candidate page before querying its lazy model.

    Prime images are private transient files, NEVER output captures or
    review evidence. Bound to the exact selected Desktop, page and report
    source both before and after. A failed warmup always blocks. The
    actual validated screenshot-all runs only after pre-readiness passes.
    """
    from .evidence import png_size
    from .pbir import source_digest

    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="vqs-model-warmup-") as directory:
        target = Path(directory) / "warmup.png"
        code, output = _bridge(
            ["screenshot", page_id, "--pid", str(instance["pid"]),
             "--output", str(target), "--scale", str(scale),
             "--wait-seconds", str(wait_seconds)],
            timeout=min(75, max(45, wait_seconds + 15)))
        if code != 0 or not target.is_file():
            raise OSError("Bound Desktop model warmup screenshot failed: "
                          + output[:300])
        result = _bridge_payload(output)
        explicit = result.get("pageId")
        if explicit is None and isinstance(result.get("screenshot"), dict):
            explicit = result["screenshot"].get("pageId")
        if explicit is not None and explicit != page_id:
            raise OSError("Model warmup returned wrong page identity")
        if min(png_size(target)) < MIN_REVIEWABLE_PIXELS:
            raise OSError("Model warmup page was below reviewable size")
        recheck = select_instance(
            str(report_path), instance["pid"], wait_seconds,
            owned_candidate=True)
        if recheck["pid"] != instance["pid"]:
            raise OSError("Model warmup changed Desktop PID")
        if source_digest(report_path) != source_before:
            raise OSError("Model warmup changed report source revision")
        return {"method": "transient-bound-page-screenshot",
                "page_id": page_id, "desktop_pid": instance["pid"],
                "duration_seconds": round(time.monotonic() - started, 2),
                "source_sha256": source_before,
                "evidence": "discarded-before-authoritative-capture"}


def _collect_field_refs(
    node: Any,
    tables: set[str],
    measures: set[tuple[str, str]],
    columns: set[tuple[str, str]],
) -> None:
    """Recursively collect every PBIR SourceRef.Entity, Measure, and Column."""
    if isinstance(node, dict):
        src = node.get("SourceRef")
        if isinstance(src, dict):
            entity = src.get("Entity")
            if isinstance(entity, str) and entity.strip():
                tables.add(entity.strip())
        for kind, target in (("Measure", measures), ("Column", columns)):
            spec = node.get(kind)
            if isinstance(spec, dict):
                expr = spec.get("Expression")
                src2 = expr.get("SourceRef") if isinstance(expr, dict) else None
                ent = src2.get("Entity") if isinstance(src2, dict) else None
                prop = spec.get("Property")
                if (isinstance(ent, str) and ent.strip()
                        and isinstance(prop, str) and prop.strip()):
                    target.add((ent.strip(), prop.strip()))
        for val in node.values():
            _collect_field_refs(val, tables, measures, columns)
    elif isinstance(node, list):
        for item in node:
            _collect_field_refs(item, tables, measures, columns)


def _resolve_dax_table_deps(
    report_path: str | Path | None,
    bound_measures: set[tuple[str, str]],
    bound_columns: set[tuple[str, str]],
) -> tuple[set[str], bool]:
    """Resolve transitive table dependencies for bound measures/calc columns.

    Returns ``(extra_tables, needs_full_model)``. Whenever bound measures
    cannot be statically resolved from local TMDL (missing/remote model,
    unreadable TMDL, missing or empty measure expression, or unresolved bare
    DAX reference), ``needs_full_model`` is True so readiness conservatively
    probes the full live model rather than silently omitting fact tables.
    """
    if not bound_measures and not bound_columns:
        return set(), False
    if report_path is None:
        return set(), bool(bound_measures)
    from .data.tmdl import extract_objects
    from .pbir import resolve_model_dir
    from .powerbi.cycles import (
        _BARE_REF,
        _QUALIFIED,
        _dax_clean,
        _dax_code,
        _read_table_texts,
    )

    model_dir = resolve_model_dir(report_path)
    if not model_dir:
        return set(), bool(bound_measures)
    try:
        texts, skipped = _read_table_texts(model_dir)
    except OSError:
        return set(), bool(bound_measures)
    if skipped or not texts:
        return set(), bool(bound_measures)

    all_tables: dict[str, str] = {}
    table_columns: dict[str, set[str]] = {}
    dax_objs: dict[tuple[str, str, str], str] = {}
    by_table_and_name: dict[tuple[str, str], tuple[str, str, str]] = {}
    by_measure_name: dict[str, list[tuple[str, str, str]]] = {}

    for path in sorted(texts):
        extracted = extract_objects(texts[path])
        if extracted.get("unparsed"):
            return set(), bool(bound_measures)
        for tbl, content in extracted["tables"].items():
            tbl_fold = tbl.casefold()
            all_tables[tbl_fold] = tbl
            cols_set = table_columns.setdefault(tbl_fold, set())
            for col_name, col_expr in content["columns"].items():
                cols_set.add(col_name.casefold())
                if col_expr:
                    node = ("column", tbl, col_name)
                    dax_objs[node] = col_expr
                    by_table_and_name[(tbl_fold, col_name.casefold())] = node
            for meas_name, meas_expr in content["measures"].items():
                node = ("measure", tbl, meas_name)
                dax_objs[node] = meas_expr
                by_table_and_name[(tbl_fold, meas_name.casefold())] = node
                by_measure_name.setdefault(meas_name.casefold(), []).append(node)

    extra_tables: set[str] = set()
    needs_full_model = False
    queue: list[tuple[str, str, str]] = []
    visited: set[tuple[str, str, str]] = set()

    for home_tbl, meas_name in sorted(bound_measures):
        node = by_table_and_name.get((home_tbl.casefold(), meas_name.casefold()))
        if node is None:
            candidates = by_measure_name.get(meas_name.casefold(), [])
            if len(candidates) == 1:
                node = candidates[0]
        if node is None or not dax_objs.get(node, "").strip():
            needs_full_model = True
        elif node not in visited:
            queue.append(node)

    for tbl_name, col_name in sorted(bound_columns):
        node = by_table_and_name.get((tbl_name.casefold(), col_name.casefold()))
        if node is not None and node[0] == "column" and node not in visited:
            queue.append(node)

    quoted_table_re = re.compile(r"'((?:[^']|'')+)'")
    ident_re = re.compile(r"\b([A-Za-z_][\w]*)\b")

    while queue:
        node = queue.pop()
        if node in visited:
            continue
        visited.add(node)
        _kind, node_table, _node_name = node
        extra_tables.add(node_table)
        expr = dax_objs.get(node, "")
        if not expr.strip():
            needs_full_model = True
            continue
        code = _dax_code(expr)
        remaining = code
        for match in _QUALIFIED.finditer(code):
            qualifier = match.group(1) or match.group(3) or ""
            if match.group(1):
                qualifier = qualifier.replace("''", "'")
            prop = match.group(2) or match.group(4) or ""
            q_fold = qualifier.casefold()
            if qualifier.strip():
                extra_tables.add(all_tables.get(q_fold, qualifier.strip()))
            ref_node = by_table_and_name.get((q_fold, prop.casefold()))
            if ref_node is not None and ref_node not in visited:
                queue.append(ref_node)
            remaining = remaining.replace(match.group(0), " ", 1)
        # Standalone table arguments such as COUNTROWS('Fact Sales') or ALL(Production).
        for qm in quoted_table_re.finditer(code):
            cand = qm.group(1).replace("''", "'").casefold()
            if cand in all_tables:
                extra_tables.add(all_tables[cand])
        clean = _dax_clean(remaining)
        for im in ident_re.finditer(clean):
            cand = im.group(1).casefold()
            if cand in all_tables:
                extra_tables.add(all_tables[cand])
        for ref in set(_BARE_REF.findall(clean)):
            ref_fold = ref.casefold()
            same = by_table_and_name.get((node_table.casefold(), ref_fold))
            if same is not None:
                if same not in visited:
                    queue.append(same)
                continue
            if ref_fold in table_columns.get(node_table.casefold(), set()):
                continue
            found = by_measure_name.get(ref_fold, [])
            if found:
                for target_node in found:
                    if target_node not in visited:
                        queue.append(target_node)
            else:
                needs_full_model = True

    return extra_tables, needs_full_model


def _bound_report_scope(
    info: dict[str, Any],
    report_path: str | Path | None = None,
) -> tuple[tuple[str, ...], bool]:
    """Return ``(required_tables, require_full_model)`` from PBIR + TMDL.

    Recursively inspects every PBIR field expression (including nested
    ``Aggregation``, ``HierarchyLevel``, ``Column``, ``Measure``, and
    ``sort_definition``) so no bound table is missed, and resolves transitive
    measure/calculated-column dependencies when local TMDL is available.
    """
    tables: set[str] = set()
    bound_measures: set[tuple[str, str]] = set()
    bound_columns: set[tuple[str, str]] = set()
    for page in info.get("pages", ()) or ():
        if not isinstance(page, dict):
            continue
        for visual in page.get("visuals", ()) or ():
            if not isinstance(visual, dict) or visual.get("effective_hidden") is True:
                continue
            bindings = visual.get("field_bindings")
            if isinstance(bindings, dict):
                for projections in bindings.values():
                    if not isinstance(projections, list):
                        continue
                    for proj in projections:
                        if not isinstance(proj, dict):
                            continue
                        field = proj.get("field")
                        if isinstance(field, dict):
                            _collect_field_refs(
                                field, tables, bound_measures, bound_columns)
            sort_def = visual.get("sort_definition")
            if isinstance(sort_def, dict):
                _collect_field_refs(
                    sort_def, tables, bound_measures, bound_columns)
    extra_tables, needs_full_model = _resolve_dax_table_deps(
        report_path, bound_measures, bound_columns)
    tables.update(extra_tables)
    return tuple(sorted(tables)), needs_full_model


def _bound_report_tables(
    info: dict[str, Any],
    report_path: str | Path | None = None,
) -> tuple[str, ...]:
    """Extract unique model table names referenced by PBIR visual bindings."""
    tables, _needs_full = _bound_report_scope(info, report_path)
    return tables


def _readiness_capabilities(fn: Any) -> tuple[bool, bool]:
    """Inspect readiness signature; returns ``(supports_required, supports_full)``."""
    import inspect

    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False, False
    params = sig.parameters
    has_varkw = any(
        p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
    )
    return (
        "required_tables" in params or has_varkw,
        "require_full_model" in params or has_varkw,
    )


def _call_readiness(
    port: Any,
    scope: Any,
    required_tables: tuple[str, ...],
    *,
    require_full_model: bool = False,
) -> object:
    """Invoke port.readiness with scoped arguments when supported.

    Never catches execution-time ``TypeError``/``ValueError`` from the port
    call itself: only signature inspection is guarded, so a runtime error
    cannot silently fall back to an unscoped probe. When full-model readiness
    is required, refuses to downgrade to a partial scoped port that accepts
    ``required_tables`` without ``require_full_model``.
    """
    fn = port.readiness
    supports_required, supports_full = _readiness_capabilities(fn)
    if require_full_model and not supports_full and supports_required:
        raise OSError(
            "Readiness port supports required_tables scoping but lacks "
            "require_full_model capability; refusing to downgrade full-model "
            "readiness to a partial table scope"
        )
    kwargs: dict[str, Any] = {}
    if required_tables and supports_required:
        kwargs["required_tables"] = required_tables
    if require_full_model and supports_full:
        kwargs["require_full_model"] = True
    return fn(scope, **kwargs)


def _validated_readiness(
    value: object,
    *,
    requested_scope: Any,
    expected_pid: int | None = None,
    required_tables: tuple[str, ...] | list[str] = (),
    enforce_required_tables: bool = True,
    require_full_model: bool = False,
    enforce_full_model: bool = False,
) -> dict[str, Any]:
    """Snapshot the existing populatedness probe; never coerce its claims."""
    if not isinstance(value, dict):
        raise OSError("Readiness evidence incomplete or invalid: expected an object")
    if value.get("populated") is not True:
        detail = value.get("detail")
        if isinstance(detail, str) and detail.strip():
            raise OSError(
                f"Data not populated or readiness flag invalid: {detail.strip()}")
        raise OSError("Data not populated or readiness flag invalid")
    counts = (value.get("rowcount"), value.get("data_rows"))
    if any(type(count) is not int or count <= 0 for count in counts):
        raise OSError("Readiness evidence incomplete or invalid: positive counts required")
    method, table, digest, scope = (value.get("method"), value.get("probe_table"),
                                    value.get("query_hash"), value.get("scope_echo"))
    if (not isinstance(method, str) or not method.strip()
            or not isinstance(table, str) or not table.strip()
            or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
            or not isinstance(scope, dict) or any(not isinstance(key, str) for key in scope)):
        raise OSError("Readiness evidence incomplete or invalid: method, table, hash or scope")
    try:
        # Copy nested scope data so a mutable port cannot rewrite the before
        # observation when the second observation is made.
        scope_copy = json.loads(json.dumps(scope, allow_nan=False, ensure_ascii=False))
    except (ValueError, TypeError) as exc:
        raise OSError("Readiness evidence incomplete or invalid: scope is not JSON") from exc
    from .powerbi.modeling import scope_from_dict

    try:
        observed = scope_from_dict(scope_copy)
    except (TypeError, ValueError) as exc:
        raise OSError("Readiness evidence incomplete or invalid: malformed scope") from exc
    if (not observed.model or not observed.model.strip()
            or not requested_scope.source_sha256
            or observed.source_sha256 != requested_scope.source_sha256
            or any(getattr(observed, field) != getattr(requested_scope, field)
                   for field in ("roles", "filters", "period"))):
        raise OSError("Readiness evidence incomplete or invalid: unbound or mismatched scope")
    raw_probed = value.get("probed_tables")
    probed_folded: set[str] | None = None
    if raw_probed is not None:
        if (not isinstance(raw_probed, list)
                or any(not isinstance(t, str) or not t.strip() for t in raw_probed)):
            raise OSError(
                "Readiness evidence incomplete or invalid: malformed probed_tables")
        probed_folded = {t.strip().casefold() for t in raw_probed}
        if len(probed_folded) != len(raw_probed):
            raise OSError(
                "Readiness evidence incomplete or invalid: duplicate probed_tables")
    req_to_verify: list[str] = []
    if enforce_required_tables and required_tables:
        req_to_verify.extend(
            t.strip() for t in required_tables if isinstance(t, str) and t.strip()
        )
    declared_req = value.get("required_tables")
    if declared_req is not None:
        if (not isinstance(declared_req, list)
                or any(not isinstance(t, str) or not t.strip() for t in declared_req)):
            raise OSError(
                "Readiness evidence incomplete or invalid: malformed required_tables")
        for t in declared_req:
            req_to_verify.append(t.strip())
    if req_to_verify:
        if probed_folded is None:
            raise OSError(
                "Readiness evidence incomplete: probed_tables missing for "
                "required-table coverage verification")
        unprobed = sorted({
            req for req in req_to_verify if req.casefold() not in probed_folded
        })
        if unprobed:
            raise OSError(
                "Readiness evidence incomplete: required table(s) not probed: "
                + ", ".join(unprobed))
    coverage = value.get("coverage")
    if coverage is not None and coverage not in ("required_tables", "full_model"):
        raise OSError("Readiness evidence incomplete or invalid: coverage")
    auxiliary = value.get("auxiliary_empty_tables")
    if auxiliary is not None and (
            not isinstance(auxiliary, list)
            or any(not isinstance(t, str) or not t.strip() for t in auxiliary)
            or len({t.strip().casefold() for t in auxiliary}) != len(auxiliary)):
        raise OSError("Readiness evidence incomplete or invalid: auxiliary_empty_tables")
    declared_count = value.get("declared_table_count")
    check_full = (
        (require_full_model and enforce_full_model)
        or coverage == "full_model"
        or declared_count is not None
    )
    if check_full:
        if require_full_model and enforce_full_model and coverage != "full_model":
            raise OSError(
                "Readiness evidence incomplete: full-model coverage not certified")
        if type(declared_count) is not int or declared_count <= 0:
            raise OSError(
                "Readiness evidence incomplete: declared_table_count missing or "
                "invalid for full-model readiness")
        if probed_folded is None or len(probed_folded) != declared_count:
            raise OSError(
                "Readiness evidence incomplete: probed_tables count does not "
                f"match declared_table_count ({declared_count})")
    out: dict[str, Any] = {
        "populated": True, "method": method, "probe_table": table,
        "query_hash": digest, "scope_echo": scope_copy,
        "rowcount": counts[0], "data_rows": counts[1],
    }
    counts_by_table = value.get("table_counts")
    if counts_by_table is not None:
        if (not isinstance(counts_by_table, dict)
                or any(not isinstance(key, str) or not key.strip()
                       or (count is not None and (type(count) is not int or count < 0))
                       for key, count in counts_by_table.items())
                or len({key.strip().casefold() for key in counts_by_table}) != len(counts_by_table)):
            raise OSError("Readiness evidence incomplete or invalid: malformed table_counts")
        folded_counts = {key.strip().casefold(): count for key, count in counts_by_table.items()}
        if probed_folded is not None and set(folded_counts) != probed_folded:
            raise OSError("Readiness evidence incomplete or invalid: table_counts/probed_tables disagree")
        if folded_counts.get(table.strip().casefold()) != counts[1]:
            raise OSError("Readiness evidence incomplete or invalid: table_counts disagree with primary probe")
        if auxiliary is not None:
            auxiliary_ids = {t.strip().casefold() for t in auxiliary}
            if auxiliary_ids != {key for key, count in folded_counts.items() if not count}:
                raise OSError("Readiness evidence incomplete or invalid: table_counts disagree with auxiliary tables")
        elif any(not count for count in folded_counts.values()):
            raise OSError("Readiness evidence incomplete or invalid: empty table_counts without auxiliary evidence")
    for opt_key in ("table_counts", "probed_tables", "auxiliary_empty_tables",
                    "required_tables", "coverage", "declared_table_count"):
        if opt_key in value and value[opt_key] is not None:
            try:
                # The adapter may return the same mutable object on both
                # probes. Freeze all optional evidence before rendering.
                out[opt_key] = json.loads(json.dumps(value[opt_key], allow_nan=False))
            except (TypeError, ValueError) as exc:
                raise OSError(f"Readiness evidence incomplete or invalid: {opt_key}") from exc
    from .powerbi.design_probes import METHOD as DESIGN_PROBE_METHOD
    if method == DESIGN_PROBE_METHOD:
        coverage = value.get("design_answer_coverage")
        keys = {"supported_visuals","unsupported_visuals","unique_questions","omitted_questions",
                "observed_questions","unknown_questions"}
        if (not isinstance(coverage,dict) or set(coverage)!=keys
                or any(type(n) is not int or n<0 for n in coverage.values())
                or coverage["observed_questions"]<1
                or coverage["observed_questions"]+coverage["unknown_questions"]!=coverage["unique_questions"]
                or value.get("data_snapshot_attestation") is not None):
            raise OSError("Invalid scoped design answer evidence")
        out["design_answer_coverage"]=dict(coverage)
    raw_attest = value.get("data_snapshot_attestation")
    if raw_attest is not None:
        from .capture_plan import validate_snapshot_attestation

        try:
            attest_copy = json.loads(json.dumps(raw_attest, allow_nan=False, ensure_ascii=False))
        except (ValueError, TypeError) as exc:
            raise OSError("Readiness evidence incomplete or invalid: attestation is not JSON") from exc
        validated_attest, att_err = validate_snapshot_attestation(
            attest_copy,
            expected_pid=expected_pid,
            expected_source_sha256=requested_scope.source_sha256,
            expected_model=observed.model,
        )
        if att_err is not None or validated_attest is None:
            raise OSError(f"Readiness evidence incomplete or invalid: {att_err}")
        out["data_snapshot_attestation"] = validated_attest
    return out


def capture(report: str, renders: str, pid: int | None = None,
            scale: int = 2, wait_seconds: int = 60,
            state: str = "default",
            interactions: list[str] | None = None,
            expected_scope: dict[str, Any] | None = None,
            modeling: Any = None,
            lease_dir: str | None = None,
            owned_candidate: bool = False,
            live_data: bool = False,
            baseline_bundle: str | None = None,
            parent_bundle_dirs: list[str] | tuple[str, ...] | None = None,
            data_snapshot_sha256: str | None = None,
            viewport: str | None = None,
            _snapshot_model: bool = False,
            _design_pages: tuple[str, ...] | None = None,
            _design_expected_query_hash: str | None = None,
            _design_expected_snapshot_hash: str | None = None) -> dict:
    """Capture every page and write the manifest; raise on any gap.

    New gates (all default-safe for existing callers): proven Bridge
    version, default saved state only, no requested interactions, fresh
    staging, per-PID exclusive lease, pre/post readiness with
    expected-scope verification and drift refusal, post-capture target
    recheck, exact canvas x scale pixels per page, minimum reviewable
    size, and blank-capture refusal. The manifest carries measured
    ``calibration`` always and ``data_readiness`` when a modeling port
    proves it.
    """
    from .evidence import png_size
    from .pbir import report_context, source_digest
    from .powerbi.modeling import ModelBindingUnavailable, ModelingScope, compare_scope

    if (_design_pages is not None or _design_expected_query_hash is not None
            or _design_expected_snapshot_hash is not None) and not _snapshot_model:
        raise OSError("Private design observations require the local design modeling port")
    if _snapshot_model and (not live_data or modeling is not None):
        raise OSError("Design snapshot requires the local owned modeling port")
    if state != "default":
        raise OSError(f"Saved-state {state!r} verification is unsupported; "
                      "capture the default state")
    if interactions:
        raise OSError("Unsupported interactions for static capture: "
                      + ", ".join(sorted(str(i) for i in interactions)))
    report_path = Path(report)
    try:
        info = report_context(report_path)
        expected = [page["id"] for page in info["pages"]]
        if not expected:
            raise ValueError("Report has no pages to capture")
        sizes = {page["id"]: ((page.get("canvas") or [None, None])[0],
                              (page.get("canvas") or [None, None])[1])
                 for page in info["pages"]}
        source_before = source_digest(report_path)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise OSError(f"Cannot read report: {exc}") from exc
    all_pages=list(expected)
    if _design_pages is not None and (
            not isinstance(_design_pages,(list,tuple)) or not _design_pages
            or any(not isinstance(page,str) for page in _design_pages)
            or len(set(_design_pages))!=len(_design_pages)
            or not set(_design_pages)<=set(all_pages)):
        raise OSError("Invalid private design page selection")
    for page_id in expected:
        _safe_page_id(page_id)
    if any(type(width) is not int or type(height) is not int
           or width <= 0 or height <= 0 for width, height in sizes.values()):
        raise OSError("Page canvas size is not a positive integer pair")
    mixed_canvases = len(set(sizes.values())) > 1
    canvas_width, canvas_height = sizes[expected[0]]
    if scale not in (1, 2):
        raise OSError(f"Capture scale must be 1 or 2, not {scale!r}")
    # S01: the source preflight above runs before any external port —
    # a report the preflight blocks never reaches the Bridge binary.
    bridge_version = _require_bridge()
    instance = select_instance(str(report_path), pid, wait_seconds,
                               owned_candidate=owned_candidate)
    renders_path = Path(renders)
    _require_fresh_staging(renders_path)
    renders_path.mkdir(parents=True, exist_ok=True)
    from .run_store import claim_artifact, release_artifact

    locks = Path(lease_dir) if lease_dir else (
        Path(tempfile.gettempdir()) / "vqs-desktop-leases")
    lease_id = f"desktop-pid-{instance['pid']}"
    owner = f"vqs-capture-pid-{os.getpid()}"
    if not claim_artifact(locks, lease_id, owner):
        raise OSError(f"Exclusive lease held for Desktop PID "
                      f"{instance['pid']}; another capture holds it")
    port: Any = None
    owned = False
    readiness_before: dict[str, Any] | None = None
    model_warmup: dict[str, Any] | None = None
    # Diagnostic request accounting, not an authority receipt. The Bridge's
    # internal screenshot attempts are opaque, so count actual CLI invocations
    # and requested pages separately rather than inventing physical frames.
    work = {"screenshot_all_requests": 0, "all_request_pages": 0,
            "single_page_requests": 0, "warmup_requests": 0}
    sealed = False
    fresh_pages = carried_pages = 0
    try:
        # Resolve the port inside the try: a launcher/scope failure here
        # must still release the exclusive Desktop PID lease below.
        if _snapshot_model:
            from .powerbi.snapshot import SnapshotModelingClient

            port, owned = SnapshotModelingClient(
                report_path,target_pid=int(instance["pid"]),allow_scoped=True), True
        else:
            port, owned = _resolve_modeling(
                modeling, target_pid=int(instance["pid"]), live_data=live_data)
        scope = ModelingScope(source_sha256=source_before)
        bound_tables, needs_full_model = _bound_report_scope(info, report_path)
        supports_required, supports_full = (
            _readiness_capabilities(port.readiness)
            if port is not None else (False, False)
        )
        if port is not None:
            # First attempt the mandatory readiness proof. A healthy, bound
            # model does not need a discarded screenshot. Only a narrowly
            # identified uninitialized owned Desktop gets one warmup, never
            # an injected port or a user-owned instance. No warmup image is
            # accepted as post-readiness evidence.
            try:
                raw_readiness = _call_readiness(
                    port, scope, bound_tables, require_full_model=needs_full_model)
            except ModelBindingUnavailable:
                if not (owned and owned_candidate):
                    raise
                work["warmup_requests"] += 1
                model_warmup = _prime_owned_model(
                    report_path, instance, expected[0], scale,
                    wait_seconds, source_before)
                raw_readiness = _call_readiness(
                    port, scope, bound_tables, require_full_model=needs_full_model)
            readiness_before = _validated_readiness(
                raw_readiness,
                requested_scope=scope,
                expected_pid=int(instance["pid"]),
                required_tables=bound_tables,
                enforce_required_tables=supports_required,
                require_full_model=needs_full_model,
                enforce_full_model=supports_full,
            )
            if expected_scope is not None:
                wanted = ModelingScope(
                    model=expected_scope.get("model"),
                    roles=tuple(expected_scope.get("roles", []) or []),
                    filters=expected_scope.get("filters"),
                    period=expected_scope.get("period"))
                # Source binding is enforced by the pre/post source_digest
                # equality check, not by compare_scope (see its docstring).
                mismatched = compare_scope(
                    wanted, readiness_before.get("scope_echo", {}))
                if mismatched:
                    raise OSError("Live scope differs from expected: "
                                  + ", ".join(mismatched))
        desktop_version, version_source = _desktop_version(instance)
        from .capture_plan import _ATTESTATION_CORE_FIELDS, plan_capture

        # S05: Reuse planning ONLY accepts an independent live runtime viewport
        # reported by the bound Desktop Bridge instance — never a caller string
        # and never copied baseline metadata.
        raw_inst_vp = instance.get("viewport")
        live_instance_viewport = (
            raw_inst_vp.strip()
            if isinstance(raw_inst_vp, str) and raw_inst_vp.strip()
            else None
        )
        caller_viewport = (
            viewport.strip() if isinstance(viewport, str) and viewport.strip() else None
        )
        if (caller_viewport is not None
                and live_instance_viewport is not None
                and caller_viewport != live_instance_viewport):
            raise OSError(
                f"Supplied viewport {caller_viewport!r} contradicts live Desktop "
                f"measured viewport {live_instance_viewport!r}; no manifest written"
            )
        attested_before = (
            readiness_before.get("data_snapshot_attestation")
            if isinstance(readiness_before, dict)
            and isinstance(readiness_before.get("data_snapshot_attestation"), dict)
            else None
        )
        if (data_snapshot_sha256 is not None
                and attested_before is not None
                and data_snapshot_sha256 != attested_before["snapshot_sha256"]):
            raise OSError(
                "Supplied data_snapshot_sha256 contradicts modeling port attestation; "
                "no manifest written"
            )
        from .powerbi.design_probes import METHOD as DESIGN_PROBE_METHOD
        from .powerbi.snapshot import METHOD as SNAPSHOT_METHOD
        scoped = (readiness_before is not None and readiness_before.get("method")==DESIGN_PROBE_METHOD)
        snapshot_subset = (
            readiness_before is not None
            and attested_before is not None
            and attested_before.get("method") == SNAPSHOT_METHOD
            and baseline_bundle is None
        )
        if _design_expected_query_hash is not None and (
                not scoped or readiness_before["query_hash"]!=_design_expected_query_hash):
            raise OSError("Independent design answers changed; no candidate screenshots requested")
        if _design_expected_snapshot_hash is not None and (
                not snapshot_subset or attested_before.get("snapshot_sha256") != _design_expected_snapshot_hash):
            raise OSError("Exact design data snapshot changed; no candidate screenshots requested")
        # Affected-page design observation (private design-observation.json,
        # never a full capture manifest or release bundle) is allowed for either
        # scoped enterprise probes or ordinary Import exact-row snapshots when
        # no full baseline bundle is requested.
        subset = bool((scoped or snapshot_subset) and _design_pages is not None
                      and set(_design_pages)!=set(all_pages))
        plan = plan_capture(
            report_path,
            baseline_bundle=None if scoped else baseline_bundle,
            parent_bundle_dirs=parent_bundle_dirs,
            scale=scale,
            state=state,
            interactions=interactions,
            readiness=readiness_before,
            data_snapshot_attestation=attested_before,
            data_snapshot_sha256=data_snapshot_sha256,
            desktop_version=desktop_version,
            bridge_version=bridge_version,
            viewport=live_instance_viewport,
            _trusted_live_modeling=(port is not None),
        )

        if subset:
            expected=[page for page in all_pages if page in set(_design_pages)]
            sizes={page:sizes[page] for page in expected}
            mixed_canvases=len(set(sizes.values()))>1
            canvas_width,canvas_height=sizes[expected[0]]
            plan["strategy"]="design_observation_subset"

        def verify_identity() -> None:
            if source_digest(report_path) != source_before:
                raise OSError("Report changed during page retry; refusing evidence")
            current = select_instance(str(report_path), instance["pid"],
                                      wait_seconds, owned_candidate=owned_candidate)
            if not _same_path(str(current.get("currentFilePath", "")),
                              str(instance.get("currentFilePath", ""))):
                raise OSError("Desktop target path changed during page retry")

        if subset:
            mapping,attempts=_capture_failed_pages(
                expected=expected,initial='{"status":"partial","screenshots":[],"failures":[]}',
                initial_code=0,instance=instance,renders_path=renders_path,scale=scale,
                wait_seconds=wait_seconds,verify_identity=verify_identity,
                initial_all_requested=False,work=work)
        elif plan["strategy"] == "full_capture":
            work["screenshot_all_requests"] += 1
            work["all_request_pages"] += len(expected)
            code, output = _bridge(
                ["screenshot-all", "--pid", str(instance["pid"]),
                 "--output-dir", str(renders_path), "--scale", str(scale),
                 "--wait-seconds", str(wait_seconds)],
                timeout=wait_seconds + 300)
            mapping, attempts = _capture_failed_pages(
                expected=expected, initial=output, initial_code=code,
                instance=instance, renders_path=renders_path, scale=scale,
                wait_seconds=wait_seconds, verify_identity=verify_identity, work=work)
        else:
            if live_instance_viewport is None:
                raise OSError(
                    "Reuse strategy requires independent live runtime viewport measurement; "
                    "no manifest written"
                )
            mapping = {}
            attempts_pages: dict[str, Any] = {}
            for page_id in plan["pages_reusable"]:
                decision = plan["decisions"][page_id]
                src_png = Path(decision["image_path"])
                dst_png = renders_path / f"{page_id}.png"
                shutil.copy2(src_png, dst_png)
                if _sha256(dst_png) != decision["sha256"]:
                    raise OSError(
                        f"Carried baseline capture drifted during copy for {page_id}")
                mapping[page_id] = {
                    "outputPath": str(dst_png),
                    "viewport": live_instance_viewport,
                }
                attempts_pages[page_id] = {
                    "status": "carried_verified",
                    "method": "baseline-bundle-reuse",
                    "attempts": 0,
                    "carried_from_bundle_sha256": decision["carried_from_bundle_sha256"],
                }
            if plan["pages_to_capture"]:
                partial_map, partial_attempts = _capture_failed_pages(
                    expected=plan["pages_to_capture"],
                    initial='{"status":"partial","screenshots":[],"failures":[]}',
                    initial_code=0,
                    instance=instance, renders_path=renders_path, scale=scale,
                    wait_seconds=wait_seconds, verify_identity=verify_identity,
                    initial_all_requested=False, work=work)
                mapping.update(partial_map)
                attempts_pages.update(partial_attempts.get("pages", {}))
            attempts = {
                "initial_status": plan["strategy"],
                "initial_exit_code": 0,
                "pages": attempts_pages,
            }
        (renders_path / "capture-attempts.json").write_text(
            json.dumps(attempts, indent=2), encoding="utf-8")
        if port is not None:
            readiness_after = _validated_readiness(
                _call_readiness(
                    port, scope, bound_tables,
                    require_full_model=needs_full_model,
                ),
                requested_scope=scope,
                expected_pid=int(instance["pid"]),
                required_tables=bound_tables,
                enforce_required_tables=supports_required,
                require_full_model=needs_full_model,
                enforce_full_model=supports_full,
            )
            if readiness_before is None:
                raise OSError("Readiness evidence missing; no manifest written")
            if any(readiness_after.get(key) != readiness_before.get(key) for key in (
                    "rowcount", "data_rows", "query_hash", "probe_table",
                    "scope_echo", "method", "probed_tables",
                    "coverage", "declared_table_count", "table_counts",
                    "auxiliary_empty_tables", "required_tables","design_answer_coverage")):
                raise OSError("Data changed during capture; no manifest written")
            attested_after = readiness_after.get("data_snapshot_attestation")
            if (attested_before is None) != (attested_after is None):
                raise OSError("Data snapshot attestation drifted during capture; no manifest written")
            if (attested_before is not None and attested_after is not None
                    and any(attested_after[k] != attested_before[k] for k in _ATTESTATION_CORE_FIELDS)):
                raise OSError("Data snapshot changed during capture; no manifest written")
        recheck = select_instance(str(report_path), instance["pid"],
                                  wait_seconds,
                                  owned_candidate=owned_candidate)
        if str(recheck.get("pid")) != str(instance["pid"]):
            raise OSError("Capture target PID changed during capture; "
                          "no manifest written")
        if live_instance_viewport is not None:
            raw_recheck_vp = recheck.get("viewport")
            recheck_vp = (
                raw_recheck_vp.strip()
                if isinstance(raw_recheck_vp, str) and raw_recheck_vp.strip()
                else None
            )
            if recheck_vp != live_instance_viewport:
                raise OSError(
                    f"Desktop live viewport drifted during capture ({live_instance_viewport!r} "
                    f"-> {recheck_vp!r}); no manifest written"
                )
        page_images = {}
        files = {}
        pixels: dict[str, list[int]] = {}
        missing = []
        for page_id in expected:
            shot = mapping.get(page_id)
            raw = shot.get("outputPath", "") if isinstance(shot, dict) else ""
            target = renders_path / f"{page_id}.png"
            if not raw or not Path(raw).is_file():
                missing.append(page_id)
                continue
            source = Path(raw)
            renders_norm = os.path.normcase(renders_path.resolve())
            inside = [os.path.normcase(parent)
                      for parent in source.resolve().parents]
            if renders_norm not in inside:
                raise OSError("Bridge screenshot outside output dir: "
                              f"{raw[:200]}")
            if source.resolve() != target.resolve():
                os.replace(source, target)
            try:
                png_size(target)
            except (ValueError, OSError) as exc:
                raise OSError(f"Corrupt capture for {page_id}: {exc}") from exc
            try:
                width, height, uniform = _png_pixels(target)
            except (ValueError, OSError) as exc:
                # _png_pixels messages carry no paths, so this sniff
                # cannot misfire on directory names.
                kind = ("Unsupported capture"
                        if "unsupported" in str(exc).lower()
                        else "Corrupt capture")
                raise OSError(f"{kind} for {page_id}: {exc}") from exc
            if min(width, height) < MIN_REVIEWABLE_PIXELS:
                raise OSError(f"Capture for {page_id} below reviewable "
                              f"minimum {MIN_REVIEWABLE_PIXELS}px")
            if uniform:
                raise OSError(f"Blank capture for {page_id}: uniform pixels")
            page_images[page_id] = target.name
            files[target.name] = _sha256(target)
            pixels[page_id] = [width, height]
        if missing:
            raise OSError("Bridge did not capture pages after bounded retries: "
                          + ", ".join(sorted(missing))
                          + "; see capture-attempts.json for per-page errors")
        try:
            source_after = source_digest(report_path)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise OSError(f"Cannot re-read report: {exc}") from exc
        # Digest comparison cannot see A->B->A flaps or post-digest edits;
        # no manifest is written here, so unmanifested renders can never
        # pass evidence binding later.
        if source_after != source_before:
            raise OSError("Report changed during capture; no manifest written")
        shot_viewports: dict[str, object] = {}
        for page_id in expected:
            shot = mapping.get(page_id)
            shot_viewports[page_id] = (
                shot.get("viewport") if isinstance(shot, dict) else None)
        if mixed_canvases:
            # Tooltips can have a different PBIR page size. Do not invent
            # one report-wide coordinate transform; retain exact per-page
            # canvas identity for native whole-page perceptual evidence.
            calibration = {
                "canvas_width": canvas_width, "canvas_height": canvas_height,
                "page_canvases": {pid: list(sizes[pid]) for pid in expected},
                "scale": scale, "method": "bridge-page-identity",
                "geometry_calibration": "blocked",
                "geometry_reason": "mixed-page-canvases: no shared pixel-to-PBIR transform; per-page geometry remains unproven",
            }
        else:
            calibration = _measured_calibration(
                canvas_width=canvas_width, canvas_height=canvas_height,
                scale=scale, ordered_pages=expected,
                pixels_by_page=pixels, viewports_by_page=shot_viewports)
        final_fingerprints = plan["fingerprints"]
        measured_viewport = (
            calibration.get("viewport")
            if isinstance(calibration, dict) and isinstance(calibration.get("viewport"), str)
            and calibration["viewport"].strip()
            else None
        )
        # R09 + S05: Never seal a supplied or live viewport that contradicts Bridge's
        # measured viewport (or cannot be verified against a measured Bridge viewport).
        if caller_viewport is not None:
            if measured_viewport is None:
                raise OSError(
                    f"Supplied viewport {caller_viewport!r} could not be verified "
                    "against Bridge measured viewport; no manifest written"
                )
            if caller_viewport != measured_viewport:
                raise OSError(
                    f"Supplied viewport {caller_viewport!r} contradicts Bridge "
                    f"measured viewport {measured_viewport!r}; no manifest written"
                )
        if (plan["strategy"] in ("full_capture","design_observation_subset")
                and live_instance_viewport is None
                and measured_viewport is not None):
            from .capture_plan import compute_page_fingerprints

            final_fingerprints = compute_page_fingerprints(
                report_path,
                scale=scale,
                state=state,
                interactions=interactions,
                readiness=readiness_before,
                data_snapshot_attestation=attested_before,
                desktop_version=desktop_version,
                bridge_version=bridge_version,
                viewport=measured_viewport,
                _trusted_live_modeling=(port is not None),
            )
        elif (measured_viewport is not None
                and final_fingerprints.get("viewport") is not None
                and final_fingerprints.get("viewport") != measured_viewport):
            raise OSError(
                f"Capture plan viewport {final_fingerprints.get('viewport')!r} contradicts "
                f"Bridge measured viewport {measured_viewport!r}; no manifest written"
            )
        page_provenance: dict[str, Any] = {}
        for page_id in expected:
            decision = plan["decisions"][page_id]
            origin = (
                "carried_verified"
                if decision["action"] == "reusable_verified"
                else "fresh_capture"
            )
            entry: dict[str, Any] = {
                "origin": origin,
                "page_fingerprint": final_fingerprints["pages"][page_id],
                "sha256": files[page_images[page_id]],
            }
            if origin == "carried_verified":
                entry["carried_from_bundle_sha256"] = decision["carried_from_bundle_sha256"]
                entry["original_source_sha256"] = decision["original_source_sha256"]
                entry["carried_from_page_fingerprint"] = decision["carried_from_page_fingerprint"]
                entry["data_snapshot_sha256"] = decision["data_snapshot_sha256"]
            page_provenance[page_id] = entry
        manifest: dict[str, Any] = {
            "source_sha256": source_after,
            "page_images": page_images,
            "files": files,
            "page_fingerprints": final_fingerprints,
            "page_provenance": page_provenance,
            "capture_strategy": plan["strategy"],
            "desktop": {"pid": instance["pid"],
                        "report": instance.get("currentFilePath"),
                        "scale": scale,
                        "bridge_version": bridge_version,
                        "desktop_version": desktop_version,
                        "desktop_version_source": version_source,
                        "save_state": {
                            "reported_unsaved": bool(instance.get(
                                "hasUnsavedChanges")),
                            "policy": ("run-owned-candidate"
                                       if owned_candidate
                                       else "user-clean-required")}},
            "state": state,
            "interactions_applied": [],
            "calibration": calibration,
        }
        # Optional measured canvas-only images. Raw evidence remains
        # byte-identical and keeps its original calibration (blocked when
        # Bridge provides no viewport). The derived images have their OWN
        # hashes and per-page pixel-bound provenance; no clean-canvas PASS
        # is implied when a single page cannot be independently located.
        if calibration.get("geometry_calibration") == "blocked":
            from .visual.canvas import extract_report_canvases

            frame_proof = extract_report_canvases(
                renders_path, expected,
                sizes if mixed_canvases else (canvas_width, canvas_height))
            measured_methods = sorted({
                frame["method"]
                for frame in frame_proof["pages"].values()
                if frame.get("status") == "measured"
                and isinstance(frame.get("method"), str)
            })
            review_method = (
                measured_methods[0] if len(measured_methods) == 1
                else ("desktop-measured-canvas-boundary-v1"
                      if len(measured_methods) > 1
                      else "desktop-dotted-page-boundary-v1")
            )
            manifest["canvas_review"] = {
                "status": frame_proof["status"],
                "method": review_method,
                "proof_file": "canvas-evidence.json",
                "page_images": {
                    page_id: frame["canvas_image"]
                    for page_id, frame in frame_proof["pages"].items()
                    if frame.get("status") == "measured"
                },
                "files": {
                    frame["canvas_image"]: frame["canvas_sha256"]
                    for frame in frame_proof["pages"].values()
                    if frame.get("status") == "measured"
                },
                "pixels": {
                    page_id: frame["canvas_pixels"]
                    for page_id, frame in frame_proof["pages"].items()
                    if frame.get("status") == "measured"
                },
            }
        if port is not None:
            if readiness_before is None:
                raise OSError("Readiness evidence missing; no manifest written")
            manifest["data_readiness"] = {
                "populated": readiness_before["populated"],
                "method": readiness_before.get(
                    "method", "modeling-mcp:repeat-query"),
                "scope": readiness_before.get("scope_echo", {}),
                "rowcount": readiness_before.get("rowcount"),
                "query_hash": readiness_before.get("query_hash"),
                "probe_table": readiness_before.get("probe_table"),
                "data_rows": readiness_before.get("data_rows")}
            for opt_key in ("table_counts", "probed_tables",
                            "auxiliary_empty_tables", "required_tables",
                            "coverage", "declared_table_count","design_answer_coverage"):
                if opt_key in readiness_before:
                    manifest["data_readiness"][opt_key] = readiness_before[opt_key]
            manifest["modeling"] = {"status": "ready"}
            if model_warmup is not None:
                manifest["model_warmup"] = model_warmup
        else:
            # Render identity only: a cache-less candidate renders (Blank)
            # everywhere and still captures. Say so; never imply data.
            manifest["modeling"] = {
                "status": "skipped",
                "reason": "no modeling port supplied (pass one or set "
                          "VQS_MODELING_AUTO=1)",
                "data_population": "unproven",
                "next_action": ("re-run with --live-data before any visual "
                                "or data review; pages may render (Blank)")}
        if subset:
            manifest["design_observation"]={
                "schema":"vqs.design-page-observation/1",
                "observation_basis":(
                    "scoped_dax_probes_affected_pages" if scoped
                    else "exact_row_snapshot_affected_pages"
                ),
                "observed_pages":expected,
                "unobserved_pages":[page for page in all_pages if page not in expected],
                "full_report_equivalence":"unproven",
            }
        # A partial observation is intentionally NOT a normal capture
        # manifest, so ordinary pack/verify/release paths cannot accept it.
        filename="design-observation.json" if subset else "capture-manifest.json"
        with (renders_path/filename).open("x",encoding="utf-8") as handle:
            json.dump(manifest,handle,indent=2)
        sealed = True
        fresh_pages = sum(entry["origin"] == "fresh_capture" for entry in page_provenance.values())
        carried_pages = sum(entry["origin"] == "carried_verified" for entry in page_provenance.values())
        return manifest
    finally:
        # Keep failed-run work too, without allowing telemetry to manufacture
        # evidence, affect acceptance or prevent lease/port cleanup.
        try:
            diagnostic = {
                **work,
                "bridge_screenshot_requests": (work["screenshot_all_requests"]
                                               + work["single_page_requests"]
                                               + work["warmup_requests"]),
                "requested_page_attempts": (work["all_request_pages"]
                                            + work["single_page_requests"]
                                            + work["warmup_requests"]),
                "semantic_queries": getattr(port, "query_count", None),
                "fresh_verified_pages": fresh_pages,
                "carried_verified_pages": carried_pages,
                "status": "manifest_written" if sealed else "unsealed",
            }
            with (renders_path / "capture-work.json").open("x", encoding="utf-8") as handle:
                json.dump(diagnostic, handle, indent=2)
        except OSError:
            pass  # diagnostic only; absence is unknown, never zero
        if owned and port is not None:
            try:
                port.close()
            except OSError:
                pass
        release_artifact(locks, lease_id, owner)
