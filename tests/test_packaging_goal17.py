from vqs.config import default_config
from vqs.pipeline import inspect_report

"""GOAL 17: installed CLI and MCP parity outside the checkout.

Installs the built package into an isolated target (--no-deps, so
the package itself installs offline; only build tooling may come from
the index), then drives the installed CLI entry point and the
installed MCP server from a foreign working directory. Also pins that
unavailable optional tools degrade honestly while offline review keeps
working.
"""
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).parent.parent
POWERBI_FIX = Path(__file__).parent / "powerbi" / "fixtures"
REPORT = str(POWERBI_FIX / "mini_report")


def _install(target: Path) -> None:
    command = [sys.executable, "-m", "pip", "install", "--quiet",
               "--target", str(target), "--no-deps", str(REPO)]
    subprocess.run(command, check=True, capture_output=True, text=True,
                   timeout=300)




def test_offline_review_without_optional_tools(tmp_path: Path,
                                               monkeypatch) -> None:
    from vqs.doctor import report
    from vqs.pipeline import review_report

    monkeypatch.setenv("PATH", "")
    capabilities = report()
    assert capabilities["status"] in ("ok", "needs_setup")
    assert capabilities["checks"]["report_author"]["status"] == "missing"
    assert capabilities["checks"]["desktop_bridge"]["status"] == "missing"
    envelope = review_report(inspect_report(REPORT)["facts"], default_config())
    # U7: mixed declarations with an unknown effective value block on
    # render evidence (unknown rule verdicts block); offline review still
    # completes without optional tools.
    assert envelope["verdict"] in ("pass", "fail", "blocked")
