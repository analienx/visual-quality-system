"""Portable review bundles for cross-machine, cross-agent handoff.

A bundle is a directory carrying everything an independent reviewer
needs and nothing else: the capture manifest, page PNGs, the report
inventory, and a ``bundle.json`` header pinning fixer, source hash,
policy version, and the SHA-256 of every other member. ``verify``
re-hashes every member, enforces the allowlisted membership (extras,
subdirectories, and symlinks are rejected), and cross-checks page
inventory, manifest sources, and render bindings; ``--report``
additionally binds the bundle to a live report folder. Bundles may
contain business-data pixels: keep them private, never commit them.
"""
from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA = 1
FIXED_MEMBERS = ("capture-manifest.json", "inventory.json")


def _utcnow() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def pack(report: str, renders: str, out: str, fixer_id: str) -> dict:
    """Assemble a verified bundle; raise when evidence is incomplete."""
    from ..evidence import digest, image_evidence
    from ..pbir import report_context, source_digest
    from ..policy import POLICY_VERSION

    if not fixer_id or not fixer_id.strip():
        raise ValueError("Bundle needs a non-empty fixer id")
    report_path = Path(report)
    try:
        info = report_context(report_path)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise OSError(f"Cannot read report: {exc}") from exc
    expected = [page["id"] for page in info["pages"]]
    canvases = {page["id"]: page.get("canvas") for page in info["pages"]}
    pages, issues = image_evidence(Path(renders), source_digest(report_path),
                                   expected, canvases=canvases)
    if issues or len(pages) != len(expected):
        detail = "; ".join(sorted({i.get("rule", "?") for i in issues}))
        raise ValueError(f"Renders incomplete or unbound: {detail}")
    from ..visual.review import verified_review_canvases

    capture_manifest = json.loads(
        (Path(renders) / "capture-manifest.json").read_text(
            encoding="utf-8-sig"))
    clean = verified_review_canvases(Path(renders), capture_manifest, expected)
    out_path = Path(out)
    if out_path.exists():
        raise OSError(f"Refusing to overwrite: {out}")
    header = {"schema": SCHEMA, "kind": "vqs-review-bundle",
              "fixer_id": fixer_id, "source_sha256": info["source_sha256"],
              "policy_version": POLICY_VERSION, "pages": expected,
              "created_utc": _utcnow(), "files": {}}
    if clean:
        header["review_images"] = {
            page: {"image": item["image"], "sha256": item["sha256"],
                   "pixels": item["pixels"]}
            for page, item in clean.items()}
    try:
        out_path.mkdir(parents=True)
        shutil.copy2(Path(renders) / "capture-manifest.json",
                     out_path / "capture-manifest.json")
        for page in pages:
            shutil.copy2(Path(renders) / page["image"],
                         out_path / page["image"])
        if clean:
            shutil.copy2(Path(renders) / "canvas-evidence.json",
                         out_path / "canvas-evidence.json")
            for item in clean.values():
                shutil.copy2(Path(renders) / item["image"],
                             out_path / item["image"])
        (out_path / "inventory.json").write_text(
            json.dumps(info, indent=2, ensure_ascii=False), encoding="utf-8")
        members = list(FIXED_MEMBERS) + [page["image"] for page in pages]
        if clean:
            members += ["canvas-evidence.json"]
            members += [item["image"] for item in clean.values()]
        header["files"] = {name: digest(out_path / name) for name in members}
        (out_path / "bundle.json").write_text(json.dumps(header, indent=2),
                                              encoding="utf-8")
    except FileExistsError as exc:
        # A foreign dir appeared after the exists-check: never rmtree it.
        raise OSError(f"Refusing to overwrite: {out}") from exc
    except (OSError, shutil.Error) as exc:
        shutil.rmtree(out_path, ignore_errors=True)
        raise OSError(f"Bundle assembly failed, rolled back: {exc}") from exc
    return {"status": "packed", "fixer_id": fixer_id,
            "source_sha256": info["source_sha256"],
            "pages": expected, "bundle": str(out_path),
            "files": {page["image"]: digest(out_path / page["image"])
                      for page in pages}}


def verify(
    bundle: str,
    report: str | None = None,
    *,
    parent_bundle_dirs: list[str] | tuple[str, ...] | None = None,
) -> dict:
    """Re-hash and cross-check a bundle; raise on any mismatch.

    R6-DEC-06: on success the returned authority object carries the
    verified per-page render bindings (member, digest, decoded
    pixels), the verified capture calibration, and the bundle
    identity digest, so adjudication corroborates the form against
    verified material instead of bare 64-hex syntax.
    """
    from ..evidence import (
        calibration_expected_pixels,
        canonical_json_sha256,
        check_calibration,
        decode_png_pixels,
        digest,
        safe_render_name,
    )
    from ..pbir import source_digest

    root = Path(bundle)
    try:
        header = json.loads((root / "bundle.json").read_text(
            encoding="utf-8-sig"))
        manifest = json.loads((root / "capture-manifest.json").read_text(
            encoding="utf-8-sig"))
        inventory = json.loads((root / "inventory.json").read_text(
            encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"Bundle unreadable: {exc}") from exc
    if not all(isinstance(part, dict)
               for part in (header, manifest, inventory)):
        raise ValueError("Bundle unreadable: expected JSON objects")
    problems = []
    if header.get("schema") != SCHEMA:
        problems.append("bundle schema mismatch")
    if header.get("kind") != "vqs-review-bundle":
        problems.append("not a vqs review bundle")
    for key in ("fixer_id", "policy_version", "created_utc", "pages",
              "source_sha256"):
        if not header.get(key):
            problems.append(f"bundle header missing {key}")
    member_hashes = header.get("files")
    if not isinstance(member_hashes, dict) or not member_hashes:
        problems.append("bundle header missing file inventory")
        member_hashes = {}
    files = manifest.get("files", {})
    if not isinstance(files, dict):
        raise TypeError("Bundle invalid: manifest files is not an object")
    mapping = manifest.get("page_images", {})
    if not isinstance(mapping, dict):
        raise TypeError("Bundle invalid: manifest page_images is not an object")
    allowed = {"bundle.json", *FIXED_MEMBERS}
    claim = manifest.get("canvas_review")
    claimed_clean = (isinstance(claim, dict)
                     and claim.get("status") == "complete")
    declared_clean = header.get("review_images")
    if claimed_clean and not isinstance(declared_clean, dict):
        problems.append("complete canvas images missing from bundle header")
    if not claimed_clean and declared_clean is not None:
        problems.append("unclaimed canvas images in bundle header")
    if claimed_clean:
        allowed.add("canvas-evidence.json")
        if isinstance(declared_clean, dict):
            for entry in declared_clean.values():
                if isinstance(entry, dict):
                    name = entry.get("image")
                    if safe_render_name(name) is not None:
                        allowed.add(name)
    for name in mapping.values():
        if safe_render_name(name) is not None:
            allowed.add(name)
    try:
        entries = sorted(root.iterdir(), key=lambda p: p.name)
    except OSError as exc:
        raise ValueError(f"Bundle unreadable: {exc}") from exc
    on_disk = set()
    for entry in entries:
        if entry.is_symlink():
            problems.append(f"symlink member: {entry.name}")
            continue
        if not entry.is_file() or entry.name not in allowed:
            problems.append(f"unexpected bundle member: {entry.name}")
            continue
        on_disk.add(entry.name)
    required_members = set(FIXED_MEMBERS) | {
        name for name in mapping.values() if safe_render_name(name) is not None}
    if claimed_clean:
        required_members.add("canvas-evidence.json")
        if isinstance(declared_clean, dict):
            for entry in declared_clean.values():
                if isinstance(entry, dict):
                    name = entry.get("image")
                    if safe_render_name(name) is not None:
                        required_members.add(name)
    for name in sorted(required_members):
        if name not in member_hashes:
            problems.append(f"member hash missing: {name}")
    for name, expected in member_hashes.items():
        if name not in allowed:
            problems.append(f"unexpected bundle member: {name}")
            continue
        if name not in on_disk:
            problems.append(f"missing member: {name}")
            continue
        try:
            current = digest(root / name)
        except OSError:
            problems.append(f"unreadable member: {name}")
            continue
        except ValueError:
            problems.append(f"oversized member: {name}")
            continue
        if current != expected:
            problems.append(f"tampered member: {name}")
    inv_pages = inventory.get("pages", [])
    hdr_pages = header.get("pages") or []
    if (not isinstance(inv_pages, list)
            or not isinstance(hdr_pages, list)
            or [page.get("id") if isinstance(page, dict) else None
                for page in inv_pages] != list(hdr_pages)):
        problems.append("inventory pages differ from bundle header")
    inv_ids = [page.get("id") if isinstance(page, dict) else None
               for page in inv_pages] if isinstance(inv_pages, list) else []
    if len(set(hdr_pages)) != len(hdr_pages) or len(set(inv_ids)) != len(inv_ids):
        problems.append("duplicate page ids in bundle")
    if manifest.get("source_sha256") != header.get("source_sha256"):
        problems.append("manifest source differs from bundle header")
    if inventory.get("source_sha256") != header.get("source_sha256"):
        problems.append("inventory source differs from bundle header")
    for page_id, name in mapping.items():
        if safe_render_name(name) is None:
            problems.append(f"unsafe render filename: {name}")
            continue
        path = root / name
        if path.is_symlink() or not path.is_file():
            problems.append(f"missing render: {name}")
            continue
        try:
            current = digest(path)
        except OSError:
            problems.append(f"unreadable render: {name}")
            continue
        except ValueError:
            problems.append(f"oversized render: {name}")
            continue
        if files.get(name) != current:
            problems.append(f"tampered render: {name}")
        if page_id not in (header.get("pages") or []):
            problems.append(f"render outside bundle pages: {page_id}")
    for page_id in header.get("pages") or []:
        if page_id not in (manifest.get("page_images") or {}):
            problems.append(f"page without render: {page_id}")
    calibration = manifest.get("calibration")
    shape_issues = check_calibration(calibration)
    render_pixels: dict[str, list[int]] = {}
    if shape_issues or not isinstance(calibration, dict):
        problems.append("bundle calibration invalid")
    else:
        inv_canvas = {}
        if isinstance(inv_pages, list):
            for page in inv_pages:
                if isinstance(page, dict):
                    inv_canvas[page.get("id")] = page.get("canvas")
        per_page = calibration.get("page_canvases")
        if isinstance(per_page, dict) and set(per_page) != set(header.get("pages") or []):
            problems.append("per-page calibration inventory differs from report pages")
        for page_id in header.get("pages") or []:
            if not isinstance(page_id, str):
                continue
            canvas = inv_canvas.get(page_id)
            if (not isinstance(canvas, (list, tuple)) or len(canvas) != 2
                    or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in canvas)):
                problems.append(f"inventory canvas missing or invalid: {page_id}")
                continue
            declared = (calibration["page_canvases"].get(page_id)
                        if isinstance(calibration.get("page_canvases"), dict)
                        else [calibration["canvas_width"], calibration["canvas_height"]])
            if declared != [canvas[0], canvas[1]]:
                problems.append(f"render canvas differs from source canvas: {page_id}")
                continue
            name = mapping.get(page_id)
            if safe_render_name(name) is None:
                continue
            path = root / name
            if path.is_symlink() or not path.is_file():
                continue
            try:
                pixels = decode_png_pixels(path)
            except (OSError, ValueError):
                problems.append(f"unreadable render dimensions: {name}")
                continue
            render_pixels[page_id] = list(pixels)
            if (isinstance(calibration, dict)
                    and calibration.get("geometry_calibration")
                    == "blocked"):
                # Render identity without a proven pixel transform:
                # observed pixels are recorded as identity evidence;
                # no equality against a transform is claimed.
                pass
            else:
                expected = calibration_expected_pixels(calibration)
                if expected is None or list(pixels) != expected:
                    problems.append(
                        f"render pixels differ from scaled source "
                        f"canvas: {page_id}")
    has_carried_pages = False
    if "page_provenance" in manifest:
        from ..capture_plan import validate_page_provenance

        provisional_identity = canonical_json_sha256({
            "header": {key: header.get(key) for key in
                       ("schema", "kind", "fixer_id", "source_sha256",
                        "policy_version", "pages", "created_utc")},
            "files": {name: member_hashes[name]
                      for name in sorted(member_hashes)}})
        problems.extend(validate_page_provenance(
            manifest["page_provenance"],
            expected_pages=header.get("pages") or [],
            page_images=mapping,
            files=files,
            page_fingerprints=manifest.get("page_fingerprints"),
            manifest_source_sha256=manifest.get("source_sha256"),
            bundle_sha256=provisional_identity,
            parent_bundle_dirs=parent_bundle_dirs,
        ))
        if isinstance(manifest["page_provenance"], dict):
            has_carried_pages = any(
                isinstance(entry, dict) and entry.get("origin") == "carried_verified"
                for entry in manifest["page_provenance"].values()
            )
    if report is not None:
        try:
            live = source_digest(Path(report))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise OSError(f"Cannot read report: {exc}") from exc
        if live != header.get("source_sha256"):
            problems.append("bundle source is stale against live report")
    if problems:
        raise ValueError("Bundle invalid: " + "; ".join(sorted(problems)))
    clean_renders = {}
    if claimed_clean:
        from ..visual.canvas import CanvasUnproven
        from ..visual.review import verified_review_canvases

        try:
            clean_renders = verified_review_canvases(
                root, manifest, list(header["pages"]))
        except (CanvasUnproven, OSError, ValueError, TypeError) as exc:
            raise ValueError(f"Bundle invalid: unverified canvas images: {exc}") from exc
        expected_clean = {
            page: {"image": record["image"], "sha256": record["sha256"],
                   "pixels": record["pixels"]}
            for page, record in clean_renders.items()}
        if declared_clean != expected_clean:
            raise ValueError("Bundle invalid: clean-image header mismatch")
    # R6-DEC-06: verified render authority. Every binding below was
    # re-hashed or decoded from current bundle bytes; the identity
    # digest pins the exact verified content. Defensive guard: any
    # gap fails closed instead of crashing on malformed members.
    renders: dict[str, dict[str, Any]] = {}
    for page_id in header.get("pages") or []:
        name = mapping.get(page_id)
        if (not isinstance(page_id, str) or not isinstance(name, str)
                or name not in files or page_id not in render_pixels):
            raise ValueError("Bundle invalid: verified render missing "
                             f"for page {page_id!r}")
        renders[page_id] = {"image": name, "sha256": files[name],
                            "pixels": render_pixels[page_id]}
    if not clean_renders and calibration.get("method") == "bridge-viewport-measured":
        from ..visual.canvas import verify_direct_canvas

        canvas = (calibration["canvas_width"], calibration["canvas_height"])
        # All dimensions and source bindings have already been checked above.
        # A calibrated full-page image is itself the verified review canvas.
        clean_renders = {
            page: {**record, "method": "bridge-viewport-measured",
                   "effective_scale": verify_direct_canvas(
                       calibration, canvas, tuple(record["pixels"]))}
            for page, record in renders.items()
        }
    identity = canonical_json_sha256({
        "header": {key: header.get(key) for key in
                   ("schema", "kind", "fixer_id", "source_sha256",
                    "policy_version", "pages", "created_utc")},
        "files": {name: member_hashes[name]
                  for name in sorted(member_hashes)}})
    lineage_status = (
        "all_fresh"
        if not has_carried_pages
        else ("parent_bundle_verified" if parent_bundle_dirs is not None else "parent_bundle_unverified")
    )
    return {"status": "valid", "authority": "vqs.bundle.verify/1",
            "source_sha256": header["source_sha256"],
            "pages": list(header["pages"]), "fixer_id": header["fixer_id"],
            "renders": renders,
            "review_images": (clean_renders or renders),
            "review_image_basis": ("verified_canvas" if clean_renders
                                   else "raw_desktop_window"),
            "calibration": dict(calibration),
            "lineage_status": lineage_status,
            "bundle_sha256": identity}


def unpack(bundle: str, dest: str) -> dict:
    """Copy a bundle to a destination and verify the copy."""
    if Path(dest).exists():
        raise OSError(f"Refusing to overwrite: {dest}")
    try:
        shutil.copytree(bundle, dest, symlinks=True)
    except FileExistsError as exc:
        raise OSError(f"Refusing to overwrite: {dest}") from exc
    except (OSError, shutil.Error) as exc:
        shutil.rmtree(dest, ignore_errors=True)
        raise OSError(f"Bundle copy failed, rolled back: {exc}") from exc
    try:
        return verify(dest)
    except (OSError, ValueError, TypeError) as exc:
        shutil.rmtree(dest, ignore_errors=True)
        raise OSError(f"Unpacked copy failed verification, rolled back: "
                      f"{exc}") from exc
