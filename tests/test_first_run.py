"""A new user's path: xray -> fix --format text -> gate. Each step must say what is wrong,
where the fixed copy is, what is left and what to run next, without blocking on a sound report."""
from __future__ import annotations

import re
import shutil
from pathlib import Path

from vqs.cli import main

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "contoso-retail"


def test_first_run_path_is_readable_honest_and_points_onward(tmp_path, capsys):
    project = tmp_path / "project"
    shutil.copytree(EXAMPLE, project)
    pbip = str(project / "Contoso Retail.pbip")
    runs = tmp_path / "runs"

    assert main(["xray", pbip]) in (0, 1)
    xray = capsys.readouterr().out
    assert "## Next" in xray and "vqs fix" in xray

    code = main(["fix", pbip, "--format", "text", "--run-root", str(runs),
                 "--authoring-backend", "direct"])
    text = capsys.readouterr().out
    assert text.startswith("VQS fix: ")
    if code == 2:
        # A stop must say what the owner can do about it, never only "blocked".
        assert "Answer (owner only): vqs decisions template" in text or "Needs evidence" in text, text
        assert "option " in text or "Needs evidence" in text
    assert "Still on the candidate:" in text or "Still on the original:" in text
    copy = re.search(r"^Fixed copy: (.+)$", text, re.MULTILINE)
    if copy:
        candidate = Path(copy.group(1))
        assert candidate.is_dir() and runs in candidate.parents
        assert f'--run-root "{runs}"' in text
        assert main(["gate", str(candidate), "--baseline", pbip]) in (0, 1)
        capsys.readouterr()
    # The project folder stays clean: runs never land in the user's checkout.
    assert not (project / ".vqs-runs").exists()


def test_fix_text_paths_stay_local_and_questions_say_how_to_answer(tmp_path):
    from vqs.cli import _fix_text

    summary = {"verdict": "blocked", "outcome": "needs_review", "status": "blocked", "run_id": "run-1",
               "changes": {"edits": []},
               "needs_review": [{"decision_id": "dec-1", "question": "Intentional?",
                                 "options": [{"id": "defer", "label": "Defer"},
                                             {"id": "accept", "label": "Keep"}]}],
               "consistency": {"subject": "original", "status": "unknown", "review": 0, "advisory": 0}}
    text = _fix_text(summary, {"summary": {"candidate": "C:/secret/copy"}}, tmp_path)
    assert "option accept: Keep" in text and "vqs decisions template" in text
    assert "secret" not in text  # an unverified run never points at its candidate
    assert "Still on" not in text  # unknown counts are not reported as a number
