"""Keep the human-facing agent quickstart aligned with the live MCP contract."""
from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

from vqs.mcp.schemas import TOOL_SPECS

ROOT = Path(__file__).resolve().parents[1]
GUIDE = ROOT / "docs" / "AI_AGENT_QUICKSTART.md"


def test_quickstart_is_discoverable_from_readme_and_docs_hub():
    assert GUIDE.is_file()
    assert "AI_AGENT_QUICKSTART.md" in (ROOT / "README.md").read_text(encoding="utf-8")
    assert "AI_AGENT_QUICKSTART.md" in (ROOT / "docs" / "README.md").read_text(
        encoding="utf-8"
    )
    assert "How VQS works" in (ROOT / "README.md").read_text(
        encoding="utf-8"
    )


def test_both_documented_mcp_config_shapes_launch_real_server():
    guide = GUIDE.read_text(encoding="utf-8")
    sections = re.findall(r"```json\n(.*?)\n```", guide, re.DOTALL)
    assert len(sections) == 2
    scripts = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["scripts"]
    for section, section_name in zip(sections, ("mcpServers", "servers")):
        configuration = json.loads(section)
        entry = configuration[section_name]["vqs"]
        assert entry["command"] in scripts and "args" not in entry


def test_documented_mcp_tools_exist_and_links_resolve():
    guide = GUIDE.read_text(encoding="utf-8")
    actual = {spec["name"] for spec in TOOL_SPECS}
    assert len(actual) == 7 and all(f"`{name}`" in guide for name in actual)
    for target in re.findall(r"\]\(([^)]+\.md)(?:#[^)]*)?\)", guide):
        assert (GUIDE.parent / target).exists(), target
    assert "blocked" in guide and "owner" in guide.lower()





def test_premium_homepage_has_working_agent_navigation_and_real_theme_gallery():
    """Marketing claims must point to real artifacts, not screenshot mockups."""
    from urllib.parse import unquote

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    first = readme.split("## Real Power BI showcase", 1)[0]
    assert "New in v0.14.0:" in first
    assert "## How VQS works" in first
    assert "vqs-mcp" in first and "vqs gate" in first
    assert "Missing evidence is reported" in first
    assert "original stays as it is" in first
    for path in ("docs/AI_AGENT_QUICKSTART.md",
                 "docs/CAPABILITIES.md",
                 "docs/OWNER_DECISIONS_AND_PR_GATE.md"):
        assert path in first
        assert (ROOT / path).is_file()

    gallery = readme.split("## Real Power BI showcase", 1)[1]
    assert "docs/REAL_THEME_SHOWCASE.md" in gallery
    assert "docs/VERIFIED_CONTOSO_SHOWCASE.md" in gallery
    assert (ROOT / "docs/images/adaptive-showcase/organic-palette-dark/executive-overview.webp").is_file()
    assert "docs/media/contoso-verified/executive-overview.webp" not in readme
    assert "sunny-palette" not in readme
    assert readme.count("docs/images/adaptive-showcase/organic-palette-") == 5
    adaptive_images = re.findall(r"docs/images/adaptive-showcase/[^)\s\"']+\.webp", readme)
    assert len(adaptive_images) == 5 and all("organic-palette-" in p for p in adaptive_images)

    # Verify both Markdown and HTML targets, not merely displayed link labels.
    markdown_targets = re.findall(r"]\(([^)]+)\)", readme)
    html_targets = re.findall(r'(?:href|src)="([^"]+)"', readme)
    for target in markdown_targets + html_targets:
        if target.startswith(("https://", "http://", "#")):
            continue
        path = unquote(target.split("#", 1)[0])
        assert (ROOT / path).is_file(), target

    assert readme.count("## Agent connection reference") == 0
    assert "\\" + "`" not in readme
    assert readme.count("```") % 2 == 0
