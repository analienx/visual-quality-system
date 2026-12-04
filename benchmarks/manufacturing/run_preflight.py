"""Read-only preflight of two explicit synthetic PBIPs with an installed VQS CLI."""

import argparse
import json
import subprocess
from pathlib import Path


def source_subject(pbip):
    pbip = pbip.resolve()
    doc = json.loads(pbip.read_text(encoding="utf-8-sig"))
    reports = [item["report"]["path"] for item in doc["artifacts"] if "report" in item]
    if len(reports) != 1:
        raise ValueError(f"Expected one report artifact: {pbip}")
    report = (pbip.parent / reports[0]).resolve()
    binding = json.loads((report / "definition.pbir").read_text(encoding="utf-8-sig"))
    model = (report / binding["datasetReference"]["byPath"]["path"] / "definition").resolve()
    if not model.is_dir():
        raise ValueError(f"Local model definition missing: {model}")
    return report, model


def preflight(vqs, pbip, out):
    report, model = source_subject(pbip)
    out.mkdir(parents=True, exist_ok=False)
    stages = []
    for command, path in (("inventory", report), ("cycles", model), ("spacing-audit", report)):
        proc = subprocess.run(
            [str(vqs), command, str(path)],
            cwd=out,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            check=False,
        )
        (out / f"{command}.json").write_text(proc.stdout, encoding="utf-8")
        (out / f"{command}.stderr.txt").write_text(proc.stderr, encoding="utf-8")
        try:
            result = json.loads(proc.stdout)
        except ValueError:
            result = {}
        if not isinstance(result, dict):
            result = {}
        stages.append(
            {
                "command": command,
                "exit_code": proc.returncode,
                "status": result.get("status"),
                "finding_count": result.get("finding_count"),
                "acyclic": result.get("acyclic"),
                "json_object": bool(result),
            }
        )
    return {"subject": str(pbip), "stages": stages}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vqs", required=True, type=Path, help="Absolute installed executable path")
    parser.add_argument("--contoso", required=True, type=Path)
    parser.add_argument("--manufacturing", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path, help="New private output directory")
    args = parser.parse_args()
    exe = args.vqs.resolve()
    if not exe.is_file():
        raise SystemExit("VQS executable does not exist")
    if args.contoso.resolve() == args.manufacturing.resolve():
        raise SystemExit("Two distinct subject paths required")
    root = args.out.resolve()
    root.mkdir(parents=True, exist_ok=False)
    version = subprocess.run(
        [str(exe), "--version"], cwd=root, capture_output=True, text=True, timeout=30, check=True
    ).stdout.strip()
    results = [
        preflight(exe, args.contoso, root / "contoso"),
        preflight(exe, args.manufacturing, root / "manufacturing"),
    ]
    ready = all(
        s["json_object"]
        and (s["exit_code"] == 0 if s["command"] != "spacing-audit" else s["exit_code"] in (0, 1))
        for subject in results
        for s in subject["stages"]
    )
    summary = {
        "schema": "vqs.manufacturing-preflight/1",
        "vqs_version": version,
        "source_preflight": "completed" if ready else "blocked",
        "native_acceptance": "not_run",
        "subjects": results,
    }
    (root / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    raise SystemExit(0 if ready else 2)


if __name__ == "__main__":
    main()
