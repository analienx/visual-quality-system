"""v0.1.1: source input, safe summary and dual-era MCP contracts."""
from __future__ import annotations

from pathlib import Path

import pytest

from vqs.mcp.server import SUPPORTED_VERSIONS, handle_message
from vqs.powerbi.author.skill_attest import (
    APPROVED_FILE_COUNT,
    APPROVED_TREE_SHA256,
    _tree_digest,
)
from vqs.source_paths import resolve_project_input

ROOT = Path(__file__).resolve().parents[1]


def test_vendored_approved_skill_is_byte_for_byte_attested():
    bundled = ROOT / "vqs" / "approved_skill" / "powerbi-report-cli"
    digest, count = _tree_digest(bundled)
    assert (digest, count) == (APPROVED_TREE_SHA256, APPROVED_FILE_COUNT)
    assert (bundled.parent / "powerbi-report-cli-upstream.json").is_file()


def test_public_pbip_path_and_model_are_discovered():
    fixture = ROOT / "examples" / "contoso-retail-verified"
    report, model = resolve_project_input(str(fixture / "Contoso Retail.pbip"))
    assert report.endswith("Contoso Retail.Report")
    assert model is not None
    assert Path(model).name == "definition"
    assert Path(model).parent.name == "Contoso Retail.SemanticModel"
    assert resolve_project_input(str(fixture))[0] == report


def test_ambiguous_project_and_missing_paths_are_not_guessed(tmp_path):
    for name in ("A.Report", "B.Report"):
        (tmp_path / name).mkdir()
    with pytest.raises(ValueError, match="2 report folders"):
        resolve_project_input(str(tmp_path))
    with pytest.raises(ValueError, match="must be an existing"):
        resolve_project_input(str(tmp_path / "missing.pbip"))




def _modern(method, ident, **kwargs):
    return {"jsonrpc": "2.0", "id": ident, "method": method,
            "params": {"_meta": {
                "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                "io.modelcontextprotocol/clientCapabilities": {},
                "io.modelcontextprotocol/clientInfo": {
                    "name": "vqs-test", "version": "1.0.0"}},
                **kwargs}}


def test_modern_stateless_discovery_and_tool_list():
    discovery = handle_message({"jsonrpc": "2.0", "id": 1,
                                "method": "server/discover"}, None)
    assert discovery["result"]["resultType"] == "complete"
    assert "2026-07-28" in discovery["result"]["supportedVersions"]
    assert "2024-11-05" in SUPPORTED_VERSIONS
    tools = handle_message(_modern("tools/list", 2), None)["result"]
    assert tools["resultType"] == "complete"
    assert tools["cacheScope"] == "public"
    assert any(x["name"] == "vqs_restyle" for x in tools["tools"])
    assert all("outputSchema" in x for x in tools["tools"])




















def test_vqs_fix_default_run_root_is_user_private():
    import os

    from vqs.cli import _private_run_root

    root = _private_run_root()
    assert root.is_absolute()
    assert root.name == "runs"
    assert root != Path(".vqs-runs")
    if os.name == "nt":
        assert root.parent.name == "VQS"
    else:
        assert root.parent.name == "vqs"


def test_bundled_microsoft_license_notice_is_available():
    from importlib.resources import files

    license_text = (files("vqs").joinpath(
        "approved_skill/MICROSOFT_SKILLS_FOR_FABRIC_LICENSE.txt"
    ).read_text(encoding="utf-8"))
    assert "MIT License" in license_text
    assert "Copyright (c) 2026 Microsoft Corporation" in license_text
    assert "Permission is hereby granted" in license_text
