"""Generate private, read-only Desktop file identity evidence; no Desktop edits."""
from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Mapping
from pathlib import Path

from vqs.pbir import source_digest
from vqs.powerbi.desktop_native_provenance import _snapshot_project
from vqs.powerbi.desktop_source import (
    collect,
    is_link_or_junction,
    local_semantic_model,
    project_artifacts,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("--desktop-pid", required=True, type=int)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--native-save-witness", type=Path,
                        help="Private source-bound native Save receipt; default strict age unchanged")
    args = parser.parse_args(argv)
    if args.output.exists() or args.output.is_symlink():
        parser.error("refusing overwrite of existing private identity receipt")
    try:
        witness = json.loads(args.native_save_witness.read_text(encoding="utf-8")) if args.native_save_witness else None
        if witness is not None and not isinstance(witness, Mapping):
            raise ValueError("native Save witness is not a JSON object")
    except (OSError, ValueError, TypeError) as exc:
        parser.error(f"native Save witness unreadable: {exc}")
    result = (collect(args.project, args.desktop_pid, native_save_witness=witness)
              if witness is not None else collect(args.project, args.desktop_pid))
    try:
        if witness is not None:
            # Bind emitted digests strictly to the verified single-pass witness inventory.
            # Never re-read definition.pbir or a potentially switched model from disk after verify().
            if result.get("loaded_file_attested") is True:
                wrapper_sha = result.get("verified_wrapper_sha256")
                report_sha = result.get("verified_report_source_sha256")
                if not isinstance(wrapper_sha, str) or not isinstance(report_sha, str):
                    raise ValueError("verified native-save digests missing from attestation")
                result["wrapper_sha256"] = wrapper_sha
                result["report_source_sha256"] = report_sha
                result["model_source_sha256"] = result.get("verified_model_source_sha256")
                result["model_reference_status"] = result.get("local_model_reference")
        else:
            wrapper, report = project_artifacts(args.project)
            model, reference_kind = local_semantic_model(args.project, report, wrapper)
            result["model_reference_status"] = reference_kind
            if model is not None and reference_kind == "byPath_source_checked":
                _, _, _, _, _, _, digests = _snapshot_project(args.project, collect_bytes=False)
                result["wrapper_sha256"] = digests["wrapper_sha256"]
                result["report_source_sha256"] = digests["report_source_sha256"]
                result["model_source_sha256"] = digests["model_source_sha256"]
            else:
                if is_link_or_junction(report) or (model is not None and is_link_or_junction(model)):
                    raise ValueError("symlinked or junctioned report/model is not an attested source")
                result["report_source_sha256"] = source_digest(report)
                result["wrapper_sha256"] = hashlib.sha256(wrapper.read_bytes()).hexdigest()
                result["model_source_sha256"] = None
    except (OSError, ValueError, TypeError) as exc:
        result["status"] = "blocked"
        result["loaded_file_attested"] = False
        result["reason"] = f"source inventory unavailable: {type(exc).__name__}"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf8") as stream:
        json.dump(result, stream, indent=2, ensure_ascii=False)
        stream.write("\n")
    print(json.dumps({"status": result["status"],
                      "loaded_file_attested": result["loaded_file_attested"],
                      "desktop_pid": args.desktop_pid,
                      "reason": result["reason"], "receipt": str(args.output)}))
    return 0 if result["loaded_file_attested"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
