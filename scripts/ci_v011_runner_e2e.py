"""Runner-side, installed-wheel E2E. No editable checkout or fake Desktop proof.

Runs from a private directory outside the checkout and invokes the actual
vqs and vqs-mcp console entry points, including the pinned Microsoft CLI.
All example data is fictional. Every assertion is a release gate.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
import venv
import zipfile
from pathlib import Path

EXPECTED_VERSION = tomllib.loads(
    (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8")
)["project"]["version"]
# The checkout's own pin of Microsoft's skill, which the installed package must match.
EXPECTED_SKILL = json.loads(
    (Path(__file__).resolve().parents[1] / ".agents/skills/powerbi-report-cli-upstream.json").read_text(encoding="utf-8"))


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def fingerprint(folder: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(folder.rglob("*")):
        if path.is_symlink():
            raise AssertionError(f"unexpected symlink in test source: {path}")
        if path.is_file():
            digest.update(path.relative_to(folder).as_posix().encode("utf-8"))
            digest.update(path.read_bytes())
    return digest.hexdigest()


def run(command: list[str], cwd: Path, env: dict, *,
        allowed: tuple[int, ...] = (0,), timeout: int = 110) -> tuple[int, str]:
    started = time.monotonic()
    proc = subprocess.run(command, cwd=cwd, env=env, text=True,
                          encoding="utf-8", errors="replace",
                          capture_output=True, timeout=timeout, check=False)
    print(json.dumps({"command": Path(command[0]).name,
                      "arguments": [str(v) for v in command[1:4]],
                      "code": proc.returncode,
                      "seconds": round(time.monotonic() - started, 2),
                      "stdout_bytes": len(proc.stdout.encode("utf-8")),
                      "stderr": proc.stderr[-700:]}, ensure_ascii=False),
          flush=True)
    require(proc.returncode in allowed,
            f"unexpected exit {proc.returncode} for {command!r}: "
            f"stdout={proc.stdout[-1800:]!r}, stderr={proc.stderr[-1800:]!r}")
    return proc.returncode, proc.stdout


def json_command(command: list[str], cwd: Path, env: dict, *,
                 allowed: tuple[int, ...] = (0,), timeout: int = 110) -> tuple[int, dict]:
    code, output = run(command, cwd, env, allowed=allowed, timeout=timeout)
    parsed = json.loads(output)
    require(isinstance(parsed, dict), "console output must be one JSON object")
    return code, parsed


def mcp_exchange(binary: Path, requests: list[dict], cwd: Path,
                 env: dict) -> list[dict]:
    payload = "".join(json.dumps(req) + "\n" for req in requests)
    proc = subprocess.run([str(binary)], cwd=cwd, env=env, input=payload,
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=75, check=False)
    require(proc.returncode == 0,
            f"installed MCP stdio exited {proc.returncode}: {proc.stderr[-1100:]}")
    require(not proc.stderr.strip(), f"MCP stderr: {proc.stderr[-400:]}")
    responses = [json.loads(line) for line in proc.stdout.splitlines()]
    expected = sum("id" in req for req in requests)
    require(len(responses) == expected,
            f"MCP frames: expected {expected}, got {len(responses)}")
    for response in responses:
        require("error" not in response,
                f"unexpected MCP protocol error: {response}")
    return responses


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dist-dir", type=Path, required=True)
    parser.add_argument("--evidence-dir", type=Path, required=True)
    args = parser.parse_args()

    repo = Path(__file__).resolve().parents[1]
    dist = args.dist_dir.resolve()
    evidence = args.evidence_dir.resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    temp = Path(os.environ.get("RUNNER_TEMP") or tempfile.gettempdir()).resolve()
    private = Path(tempfile.mkdtemp(prefix="vqs-011-gh-runner-",
                                   dir=temp))
    # Remove the checkout from runtime import resolution. No hidden skill env override.
    env = os.environ.copy()
    for name in ("PYTHONPATH", "VQS_APPROVED_SKILL_ROOT", "PYTHONHOME"):
        env.pop(name, None)
    env["PYTHONNOUSERSITE"] = "1"

    # Derived from EXPECTED_VERSION so a version bump cannot leave this
    # gate globbing for the previous release's filenames.
    wheel_files = list(
        dist.glob(f"visual_quality_system-{EXPECTED_VERSION}-*.whl"))
    archives = list(
        dist.glob(f"visual_quality_system-{EXPECTED_VERSION}.tar.gz"))
    require(len(wheel_files) == 1 and len(archives) == 1,
            f"must build exactly one v{EXPECTED_VERSION} wheel and source "
            f"archive; found {sorted(p.name for p in dist.glob('*'))}")
    wheel, archive = wheel_files[0], archives[0]
    with zipfile.ZipFile(wheel) as z:
        names = z.namelist()
        reviewed = [name for name in names
                    if name.startswith("vqs/approved_skill/powerbi-report-cli/")
                    and name.endswith((".md", ".json", ".yaml", ".yml"))]
        require(len(reviewed) == EXPECTED_SKILL["file_count"],
                f"wheel must contain {EXPECTED_SKILL['file_count']} locked skill files, got {len(reviewed)}")
        require("vqs/approved_skill/powerbi-report-cli-upstream.json" in names,
                "wheel must contain skill provenance lock")
        mit = "vqs/approved_skill/MICROSOFT_SKILLS_FOR_FABRIC_LICENSE.txt"
        require(mit in names, "wheel must carry upstream Microsoft MIT license")
        lic = z.read(mit).decode("utf-8")
        require("Copyright (c) 2026 Microsoft Corporation" in lic
                and "Permission is hereby granted" in lic,
                "vendored copyright and license not intact")
    with tarfile.open(archive, "r:gz") as z:
        names = z.getnames()
        reviewed = [name for name in names
                    if "/vqs/approved_skill/powerbi-report-cli/" in name
                    and name.endswith((".md", ".json", ".yaml", ".yml"))]
        require(len(reviewed) == EXPECTED_SKILL["file_count"], "source archive omits reviewed skill files")
        license_names = [n for n in names if n.endswith(
            "vqs/approved_skill/MICROSOFT_SKILLS_FOR_FABRIC_LICENSE.txt")]
        require(len(license_names) == 1, "source archive missing Microsoft license")
    print(f"Verified independent distributions: wheel={hashlib.sha256(wheel.read_bytes()).hexdigest()}, "
          f"sdist={hashlib.sha256(archive.read_bytes()).hexdigest()}", flush=True)

    venv_dir = private / "installed consumer venv"
    venv.EnvBuilder(with_pip=True).create(venv_dir)
    bindir = venv_dir / ("Scripts" if os.name == "nt" else "bin")
    python = bindir / ("python.exe" if os.name == "nt" else "python")
    vqs = bindir / ("vqs.exe" if os.name == "nt" else "vqs")
    mcp = bindir / ("vqs-mcp.exe" if os.name == "nt" else "vqs-mcp")
    run([str(python), "-m", "pip", "install", "--no-deps", str(wheel)],
        private, env, timeout=110)
    require(vqs.exists() and mcp.exists(), "installed wheel must create both console entrypoints")
    _, installation = run([str(python), "-c",
                           "import json, pathlib, vqs; print(json.dumps({'path': str(pathlib.Path(vqs.__file__).resolve()), 'version': vqs.__version__}))"],
                          private, env)
    installed = json.loads(installation)
    require(installed["version"] == EXPECTED_VERSION,
            f"installed code must be version {EXPECTED_VERSION}")
    require(Path(installed["path"]).is_relative_to(venv_dir.resolve()),
            "runtime is importing source checkout rather than installed wheel")
    run([str(vqs), "agents-md", str(private)], private, env)
    require((private / ".claude/skills/vqs/SKILL.md").is_file() and (private / ".agents/skills/vqs/SKILL.md").is_file(),
            "installed wheel must carry the agent skill")
    _, doctor = json_command([str(vqs), "doctor"], private, env, timeout=55)
    preflight = doctor["checks"]["authoring_preflight"]
    require(preflight["status"] == "pass",
            f"pinned Microsoft authoring preflight failed: {preflight}")
    require(preflight["assurance"] == "microsoft_structural_only",
            "real Microsoft-backed authoring assurance required")
    require(preflight["skill"]["snapshot"]["file_count"] == EXPECTED_SKILL["file_count"],
            "attested skill file count mismatched")
    require(preflight["skill"]["snapshot"]["sha256"] == EXPECTED_SKILL["sha256"],
            "attested Microsoft skill bytes differ")
    require("2026-07-28" in doctor["checks"]["mcp_protocols"],
            "modern protocol unavailable")

    clean = private / "clean contoso project"
    shutil.copytree(repo / "examples" / "contoso-retail-verified", clean)
    original = clean / "Contoso Retail.Report"
    clean_digest = fingerprint(clean)

    # The promised path: overview, copy in new colours, gate, one manual edit, undo.
    _, brief = run([str(vqs), "xray", str(original), "--brief"], private, env)
    require("card-b8ef7dc2" in brief or "Executive" in brief, "overview names no page or visual")
    styled = private / "styled"
    run([str(vqs), "restyle", str(original), "--brand", "#0B5FFF,#FF7A00", "--mode", "dark",
         "--out", str(styled)], private, env)
    copy = styled / original.name
    _, passed = json_command([str(vqs), "gate", str(copy), "--baseline", str(original), "--style-only"],
                             private, env, allowed=(0, 1))
    require(passed["verdict"] == "pass", f"gate must pass a pure restyle: {passed['new'][:3]}")

    styled_digest = fingerprint(styled)
    _, edited = run([str(vqs), "set", str(copy), "card-b8ef7dc2 title.fontSize=17"], private, env)
    require(fingerprint(styled) != styled_digest, "vqs set changed nothing")
    undo = re.search(r"--undo +(\"[^\"]+\"|\S+)", edited)
    require(undo is not None, "vqs set printed no undo command")
    run([str(vqs), "set", str(copy), "--undo", undo[1].strip('"')], private, env)
    require(fingerprint(styled) == styled_digest, "undo did not restore the exact files")

    # Negative controls: a lost visual must fail a style-only gate; an ambiguous project must block.
    shutil.rmtree(next(copy.glob("definition/pages/*/visuals/card-b8ef7dc2")))
    _, failed = json_command([str(vqs), "gate", str(copy), "--baseline", str(original), "--style-only"],
                             private, env, allowed=(1,))
    require(failed["verdict"] == "fail", "gate missed a deleted visual")
    malformed = private / "ambiguous-project"
    for name in ("A.Report", "B.Report"):
        (malformed / name).mkdir(parents=True)
    _, negative = json_command([str(vqs), "gate", str(malformed), "--baseline", str(original)],
                               private, env, allowed=(2,))
    require(negative["verdict"] == "blocked", "ambiguous project must block")

    meta = {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
            "io.modelcontextprotocol/clientCapabilities": {},
            "io.modelcontextprotocol/clientInfo": {"name": "gh-runner-e2e", "version": "1.0"}}
    calls = [("tools/list", {}),
             ("tools/call", {"name": "vqs_restyle", "arguments": {
                 "report_dir": str(original), "palette": "petrol-gold", "out": str(private / "mcp copy")}}),
             ("tools/call", {"name": "vqs_gate", "arguments": {
                 "report_dir": str(private / "mcp copy" / original.name), "baseline": str(original),
                 "style_only": True}}),
             ("tools/call", {"name": "vqs_check", "arguments": {"report_dir": str(original)}})]
    modern = mcp_exchange(mcp, [{"jsonrpc": "2.0", "id": n, "method": method, "params": {"_meta": meta, **params}}
                                for n, (method, params) in enumerate(calls)], private, env)
    names = {tool["name"] for tool in modern[0]["result"]["tools"]}
    require(names == {"vqs_check", "vqs_set", "vqs_xray", "vqs_restyle", "vqs_gate", "vqs_look", "vqs_fleet"},
            f"unexpected MCP tools: {names}")
    for answer in modern[1:3]:
        require(answer["result"]["structuredContent"]["verdict"] == "pass", f"MCP call failed: {answer}")
    require("PAGE " in modern[3]["result"]["structuredContent"]["judge"], "vqs_check returned no sheet")
    legacy = mcp_exchange(mcp, [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                    "clientInfo": {"name": "legacy-e2e", "version": "1"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}], private, env)
    require(len(legacy[1]["result"]["tools"]) == 7, "legacy tool listing regressed")
    require(fingerprint(clean) == clean_digest, "the original project was modified")

    report = {
        "scope": "installed wheel, source files only; not Power BI Desktop",
        "python": sys.version.split()[0], "os": sys.platform, "installed": installed,
        "package": wheel.name,
        "wheel_sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
        "sdist_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
        "official_authoring_skill_sha256": preflight["skill"]["snapshot"]["sha256"],
        "source_unchanged": True, "native_desktop_acceptance": "NOT RUN", "result": "PASS"}
    (evidence / "runner-e2e-result.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
