"""Fail-closed validation and precise annotations for the consumer action."""
from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import subprocess
from pathlib import Path, PurePosixPath
from typing import Any

_SHA = re.compile(r"[0-9a-f]{40}\Z")
_REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")


def _fail(message: str) -> None:
    raise SystemExit(f"VQS consumer gate blocked: {message}")


def _relative(value: str, label: str) -> str:
    if not value or "\\" in value or any(ord(character) < 32 for character in value):
        _fail(f"{label} must be a non-empty repository-relative POSIX path")
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in ("", ".", "..") for part in path.parts):
        _fail(f"{label} must stay within its repository checkout")
    return path.as_posix()


def _event(path: Path) -> tuple[str, str, str, str]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        pull = document["pull_request"]
        head, base = pull["head"]["sha"], pull["base"]["sha"]
        head_repository = pull["head"]["repo"]["full_name"]
        base_repository = pull["base"]["repo"]["full_name"]
    except (OSError, ValueError, KeyError, TypeError):
        _fail("the event is not a valid pull_request payload")
    if not isinstance(head, str) or not _SHA.fullmatch(head):
        _fail("pull_request.head.sha is missing or malformed")
    if not isinstance(base, str) or not _SHA.fullmatch(base):
        _fail("pull_request.base.sha is missing or malformed")
    if not isinstance(head_repository, str) or not _REPOSITORY.fullmatch(head_repository):
        _fail("pull_request.head.repo.full_name is missing or malformed")
    if not isinstance(base_repository, str) or not _REPOSITORY.fullmatch(base_repository):
        _fail("pull_request.base.repo.full_name is missing or malformed")
    return head, base, head_repository, base_repository


def validate(event: Path, output: Path) -> None:
    head, base, head_repository, base_repository = _event(event)
    report = _relative(os.environ.get("VQS_REPORT_PATH", ""), "report-path")
    base_report = os.environ.get("VQS_BASE_REPORT_PATH", "") or report
    base_report = _relative(base_report, "base-report-path")
    with output.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(f"head_sha={head}\nbase_sha={base}\n")
        stream.write(f"head_repository={head_repository}\nbase_repository={base_repository}\n")
        stream.write(f"report_path={report}\nbase_report_path={base_report}\n")


def _contained(root: Path, relative: str, label: str) -> Path:
    root = root.resolve(strict=True)
    candidate = (root / Path(relative)).resolve(strict=True)
    if not candidate.is_relative_to(root):
        _fail(f"{label} resolves outside its repository checkout")
    return candidate


def _attest_tree(root: Path, selected: Path, label: str) -> None:
    """Reject source indirection that could make VQS read outside checkout."""
    paths = [selected]
    if selected.is_dir():
        paths.extend(selected.rglob("*"))
    for path in paths:
        try:
            resolved = path.resolve(strict=True)
        except OSError:
            _fail(f"{label} contains an unreadable source path")
        if path.is_symlink() or not resolved.is_relative_to(root.resolve(strict=True)):
            _fail(f"{label} contains a source path outside its repository checkout")


def _revision(root: Path) -> str:
    completed = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True,
        encoding="utf-8", errors="strict", check=False,
    )
    if completed.returncode:
        _fail(f"cannot attest checkout at {root}")
    return completed.stdout.strip()


def attest(head_root: Path, base_root: Path) -> None:
    report = _relative(os.environ.get("VQS_REPORT_PATH", ""), "report-path")
    base_report = _relative(os.environ.get("VQS_BASE_REPORT_PATH", ""), "base-report-path")
    expected = ((head_root, os.environ.get("VQS_HEAD_SHA", ""), report, "head report"),
                (base_root, os.environ.get("VQS_BASE_SHA", ""), base_report, "base report"))
    for root, sha, path, label in expected:
        if not _SHA.fullmatch(sha) or _revision(root) != sha:
            _fail(f"{label} checkout is not the exact event revision")
        selected = _contained(root, path, label)
        _attest_tree(root, selected, label)
        if selected.is_file() and selected.suffix.lower() == ".pbip":
            for project in selected.parent.glob("*.Report"):
                _attest_tree(root, project, label)
            for project in selected.parent.glob("*.SemanticModel"):
                _attest_tree(root, project, label)


def _escape(value: str, *, property_value: bool = False) -> str:
    value = value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return value.replace(":", "%3A").replace(",", "%2C") if property_value else value


def _artifact(report: Path, item: dict[str, Any]) -> Path:
    page, visual = item.get("page"), item.get("visual")
    pair = item.get("pair")
    if not visual and isinstance(pair, list) and pair:
        visual = pair[0]
    target = report / "definition" / "report.json"
    if isinstance(page, str) and page:
        target = report / "definition" / "pages" / page
        target = (target / "visuals" / visual / "visual.json"
                  if isinstance(visual, str) and visual else target / "page.json")
    return target


def _changed_line(head: Path, base: Path) -> int | None:
    try:
        after = head.read_text(encoding="utf-8-sig").splitlines()
        before = base.read_text(encoding="utf-8-sig").splitlines() if base.is_file() else []
    except OSError:
        return None
    for tag, _a1, _a2, b1, b2 in difflib.SequenceMatcher(a=before, b=after).get_opcodes():
        if tag in ("replace", "insert") and b2 > b1:
            return b1 + 1
    return None


def annotations(result: dict[str, Any], head_root: Path, base_root: Path,
                report_path: str, base_report_path: str) -> list[str]:
    if result.get("verdict") == "blocked" or not isinstance(result.get("new"), list):
        reason = str(result.get("reason") or "gate result missing or malformed")
        return [f"::error title=vqs.gate.blocked::{_escape(reason)}"]
    head_report = head_root / report_path
    base_report = base_root / base_report_path
    lines = []
    for item in result["new"]:
        if not isinstance(item, dict):
            continue
        candidates = [item]
        if isinstance(item.get("pair"), list):
            candidates = [{**item, "visual": visual} for visual in item["pair"]]
        selected = _artifact(head_report, candidates[0])
        line = None
        for candidate in candidates:
            head_file = _artifact(head_report, candidate)
            suffix = head_file.relative_to(head_report)
            exact = _changed_line(head_file, base_report / suffix)
            if exact is not None:
                selected, line = head_file, exact
                break
        try:
            relative = selected.resolve(strict=True).relative_to(head_root.resolve(strict=True)).as_posix()
        except (OSError, ValueError):
            relative = report_path
            line = None
        properties = [f"file={_escape(relative, property_value=True)}"]
        if line is not None:
            properties.append(f"line={line}")
        title = str(item.get("check") or "vqs.gate")
        properties.append(f"title={_escape(title, property_value=True)}")
        lines.append(f"::error {','.join(properties)}::{_escape(str(item.get('message') or title))}")
    return lines


def annotate(result_path: Path, head_root: Path, base_root: Path) -> None:
    try:
        result = json.loads(result_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        result = {"verdict": "blocked", "reason": "VQS did not produce a valid gate result"}
    report = _relative(os.environ.get("VQS_REPORT_PATH", ""), "report-path")
    base_report = _relative(os.environ.get("VQS_BASE_REPORT_PATH", ""), "base-report-path")
    for line in annotations(result, head_root, base_root, report, base_report):
        print(line)


def main() -> None:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    validate_parser = commands.add_parser("validate")
    validate_parser.add_argument("--event", type=Path, required=True)
    validate_parser.add_argument("--output", type=Path, required=True)
    attest_parser = commands.add_parser("attest")
    attest_parser.add_argument("--head-root", type=Path, required=True)
    attest_parser.add_argument("--base-root", type=Path, required=True)
    annotate_parser = commands.add_parser("annotate")
    annotate_parser.add_argument("--result", type=Path, required=True)
    annotate_parser.add_argument("--head-root", type=Path, required=True)
    annotate_parser.add_argument("--base-root", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "validate":
        validate(args.event, args.output)
    elif args.command == "attest":
        attest(args.head_root, args.base_root)
    else:
        annotate(args.result, args.head_root, args.base_root)


if __name__ == "__main__":
    main()
