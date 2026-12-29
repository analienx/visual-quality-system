"""One restyle across a folder of reports: every report gets a checked copy, people read only the exceptions."""
from __future__ import annotations

import json
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from vqs.pbix import is_pbix
from vqs.theme import ThemeError

_WORKERS = 4  # each report runs Microsoft's validator twice


def find_reports(folder: str | Path) -> list[Path]:
    root = Path(folder).resolve()
    if not root.is_dir():
        raise ValueError(f"not a folder: {folder}")
    found = [*(p.parent for p in root.rglob("definition.pbir")), *(p for p in root.rglob("*") if is_pbix(p) and p.is_file())]
    return sorted(p for p in found if not any(part.startswith((".", "~$")) for part in p.relative_to(root).parts))


def _one(report: Path, root: Path, out: Path, restyle: Callable[..., dict[str, Any]], options: dict[str, Any]) -> dict[str, Any]:
    row: dict[str, Any] = {"report": report.relative_to(root).as_posix()}
    try:
        result = restyle(report, out=out, **options)
    except Exception as exc:  # noqa: BLE001 - one bad report must not stop the other 199
        return {**row, "status": "refused", "why": [str(exc)[:300] or type(exc).__name__]}
    check, why = result["validation"], list(result["warnings"])
    if check["state"] in ("new_errors", "new_warnings"):
        why.append(f"Microsoft validation: {check['state'].replace('_', ' ')} in the copy")
    elif check["state"] != "ok":
        why.append(f"not validated: {check['reason']}")
    if check.get("themeUnchecked"):
        why.append("theme not checked against Microsoft's schema: its download failed")
    broken = result["integrity"] != "pass" or not result["originalUnmodified"]
    if broken:
        why.append("integrity check failed, discard this copy")
    if result["coloursLeft"]:
        why.append(f"{result['coloursLeft']} custom colours left unchanged")
    status = "failed" if broken or check["state"] == "new_errors" else "check" if why else "done"
    return {**row, "status": status, "why": why, "open": result["open"], "coloursChanged": result["coloursChanged"]}


def fleet(folder: str | Path, out: Path | None = None, restyle: Callable[..., dict[str, Any]] | None = None,
          **options: Any) -> dict[str, Any]:
    """Restyle every report under `folder` into `out`; options are those of `vqs restyle`."""
    from vqs import restyle as engine

    root, reports = Path(folder).resolve(), find_reports(folder)
    if not reports:
        raise ValueError(f"no Power BI reports (.pbix, or project folders with a definition.pbir) under {folder}")
    out = Path(out).resolve() if out is not None else engine.default_out()
    if out == root or root in out.parents or out in root.parents:
        raise ThemeError("--out must be outside the folder with the reports")
    if out.exists() and any(out.iterdir()):
        raise ThemeError(f"--out is not empty: {out}")
    engine.resolve_palette(options.get("palette"), options.get("brand"), options.get("mode"), options.get("style"))
    out.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(_WORKERS) as pool:
        rows = list(pool.map(lambda job: _one(job[1], root, out / f"{job[0]:03d}-{job[1].stem[:40].strip()}",
                                              restyle or engine.request, options), enumerate(reports, 1)))
    counts = {s: sum(r["status"] == s for r in rows) for s in ("done", "check", "failed", "refused")}
    result = {"tool": "vqs.fleet", "exit": 2 if not counts["done"] + counts["check"] else int(counts["done"] < len(rows)),
              "folder": str(root), "out": str(out), "total": len(rows), "counts": counts, "reports": rows}
    (out / "fleet.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return result


def exceptions(result: dict[str, Any], limit: int = 50) -> dict[str, Any]:
    """The short result: counts and only the reports somebody has to look at."""
    rows = [{k: r[k] for k in ("report", "status", "why")} for r in result["reports"] if r["status"] != "done"]
    return {**{k: result[k] for k in ("tool", "out", "total", "counts")}, "exceptions": rows[:limit],
            "exceptions_total": len(rows), "details": str(Path(result["out"]) / "fleet.json")}


def render_text(result: dict[str, Any]) -> str:
    c = result["counts"]
    lines = [f"{result['total']} reports: {c['done']} done, {c['check']} done but worth a look, "
             + f"{c['failed']} failed a check, {c['refused']} refused", f"Copies: {result['out']} (originals not modified)"]
    for row in result["reports"]:
        if row["status"] != "done":
            lines.append(f"- {row['report']} [{row['status']}]: " + "; ".join(row["why"]))
    lines.append("Not an approval: open a few copies in Power BI Desktop, or run vqs look on them.")
    return "\n".join(lines)
