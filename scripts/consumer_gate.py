"""Fail-closed validation and precise annotations for the consumer action."""
from __future__ import annotations

import argparse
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
    if not value or any(char in value for char in "\\:") or any(ord(char) < 32 for char in value):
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
    try:
        root = root.resolve(strict=True)
        candidate = (root / Path(relative)).resolve(strict=True)
    except (OSError, RuntimeError):
        _fail(f"{label} is missing or unreadable")
    if not candidate.is_relative_to(root):
        _fail(f"{label} resolves outside its repository checkout")
    return candidate


def _attest_tree(root: Path, selected: Path, label: str) -> None:
    """Reject source indirection that could make VQS read outside checkout."""
    canonical_root = root.resolve(strict=True)
    paths = [selected]
    if selected.is_dir():
        paths.extend(selected.rglob("*"))
    for path in paths:
        try:
            resolved = path.resolve(strict=True)
        except OSError:
            _fail(f"{label} contains an unreadable source path")
        if path.is_symlink() or not resolved.is_relative_to(canonical_root):
            _fail(f"{label} contains a source path outside its repository checkout")


def _definition_model(report: Path, root: Path, label: str) -> Path | None:
    definition = report / "definition.pbir"
    if not definition.is_file():
        return None
    try:
        document = json.loads(definition.read_text(encoding="utf-8-sig"))
        reference = document.get("datasetReference", {}).get("byPath", {}).get("path")
    except (OSError, ValueError, AttributeError):
        _fail(f"{label} definition.pbir is unreadable or malformed")
    if reference is None:
        return None
    if not isinstance(reference, str) or not reference or "\x00" in reference:
        _fail(f"{label} model byPath is malformed")
    try:
        model = (report / reference).resolve(strict=True)
    except OSError:
        _fail(f"{label} model byPath is missing")
    if not model.is_relative_to(root.resolve(strict=True)):
        _fail(f"{label} model byPath resolves outside its repository checkout")
    definition_model = model / "definition"
    return definition_model if definition_model.is_dir() else model


def _project_sources(root: Path, relative: str, label: str) -> tuple[Path, Path | None]:
    """Use installed VQS resolution, then enforce physical repository ownership."""
    from vqs.source_paths import resolve_project_input

    selected = _contained(root, relative, label)
    try:
        report_raw, model_raw = resolve_project_input(str(selected))
    except ValueError as exc:
        _fail(f"{label} cannot be resolved: {exc}")
    report = Path(report_raw).resolve(strict=True)
    model = Path(model_raw).resolve(strict=True) if model_raw else None
    root_resolved = root.resolve(strict=True)
    if not report.is_relative_to(root_resolved):
        _fail(f"{label} report resolves outside its repository checkout")
    if model is not None and not model.is_relative_to(root_resolved):
        _fail(f"{label} model resolves outside its repository checkout")
    _attest_tree(root, report, label)
    referenced_model = _definition_model(report, root, label)
    if model is not None and referenced_model is not None and model != referenced_model:
        _fail(f"{label} canonical model disagrees with definition.pbir byPath")
    model = referenced_model or model
    if model is not None:
        _attest_tree(root, model, f"{label} model")
    return report, model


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
        _project_sources(root, path, label)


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


def _geometry_line(head: Path, base: Path, item: dict[str, Any]) -> int | None:
    if item.get("check") not in ("layout.visuals_within_page", "layout.no_visual_overlap"):
        return None
    try:
        after_text = head.read_text(encoding="utf-8-sig")
        before_text = base.read_text(encoding="utf-8-sig")
        after_doc, before_doc = json.loads(after_text), json.loads(before_text)
        after_position, before_position = after_doc["position"], before_doc["position"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(after_position, dict) or not isinstance(before_position, dict):
        return None
    keys = [key for key in ("x", "y", "width", "height")
            if before_position.get(key) != after_position.get(key)]
    if len(keys) != 1:
        return None
    lines = after_text.splitlines()
    if len(lines) == 1:
        return 1
    position_lines = [index for index, line in enumerate(lines)
                      if re.search(r'"position"\s*:', line)]
    if len(position_lines) != 1:
        return None
    (position_line,) = position_lines
    depth = 0
    started = False
    for index in range(position_line, len(lines)):
        line = lines[index]
        depth += line.count("{") - line.count("}")
        started = started or "{" in line
        if re.search(rf'"{re.escape(keys[0])}"\s*:', line):
            return index + 1
        if started and depth <= 0:
            break
    return None


def _safe_id(value: Any) -> bool:
    return (isinstance(value, str) and bool(value) and value not in (".", "..")
            and not any(char in value for char in "/\\:")
            and not any(ord(char) < 32 for char in value))


def _valid_result(result: Any) -> bool:
    if not isinstance(result, dict) or result.get("verdict") not in ("pass", "fail", "blocked"):
        return False
    if result["verdict"] == "blocked":
        return isinstance(result.get("reason"), str)
    items = result.get("new")
    if not isinstance(items, list):
        return False
    for item in items:
        if (not isinstance(item, dict) or not isinstance(item.get("check"), str)
                or not isinstance(item.get("message"), str)):
            return False
        for key in ("page", "visual"):
            if item.get(key) is not None and not _safe_id(item[key]):
                return False
        pair = item.get("pair")
        if pair is not None and (not isinstance(pair, list)
                                 or not all(isinstance(value, str) for value in pair)):
            return False
        if (item["check"] == "layout.no_visual_overlap" and pair is not None
                and (len(pair) != 2 or not all(_safe_id(value) for value in pair))):
            return False
    return True


def annotations(result: dict[str, Any], head_root: Path, base_root: Path,
                report_path: str, base_report_path: str) -> list[str]:
    if not _valid_result(result):
        return ["::error title=vqs.gate.blocked::gate result missing or malformed"]
    if result.get("verdict") == "blocked":
        reason = str(result.get("reason") or "gate result missing or malformed")
        return [f"::error title=vqs.gate.blocked::{_escape(reason)}"]
    head_report, _ = _project_sources(head_root, report_path, "head report")
    base_report, _ = _project_sources(base_root, base_report_path, "base report")
    lines = []
    for item in result["new"]:
        candidates = [item]
        if item["check"] == "layout.no_visual_overlap" and isinstance(item.get("pair"), list):
            candidates = [{**item, "visual": visual} for visual in item["pair"]]
        selected = _artifact(head_report, candidates[0])
        line = None
        for candidate in candidates:
            head_file = _artifact(head_report, candidate)
            suffix = head_file.relative_to(head_report)
            exact = _geometry_line(head_file, base_report / suffix, candidate)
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
        print("::error title=vqs.gate.blocked::VQS did not produce a readable gate result")
        raise SystemExit(2) from None
    report = _relative(os.environ.get("VQS_REPORT_PATH", ""), "report-path")
    base_report = _relative(os.environ.get("VQS_BASE_REPORT_PATH", ""), "base-report-path")
    for line in annotations(result, head_root, base_root, report, base_report):
        print(line)
    if not _valid_result(result):
        raise SystemExit(2)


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
