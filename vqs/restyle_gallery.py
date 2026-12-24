"""`vqs restyle --gallery`: one self-contained HTML page sketching a report in every preset.

The sketch uses the report's own page layout (positions, titles, visual types) with fixed placeholder
marks. It carries no data and is NOT a Power BI render. Everything read from the report is untrusted and
goes through html.escape; the file has no scripts, no network references and no external fonts.
"""
from __future__ import annotations

import html
import math
import re
from pathlib import Path
from typing import Any

from vqs.pbir import read_report_files
from vqs.pbix import accepts_pbix
from vqs.restyle import _page_names
from vqs.theme import ThemeError, _validate_report, load_palette, palette_presets, resolve_report_dir
from vqs.visual.composition import composition_facts


def _num(value: Any) -> float | None:
    ok = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    return float(value) if ok else None


def pick_page(report_dir: Path, wanted: str | None) -> dict[str, Any]:
    """The page with the most visible visuals, or the one called `wanted` (id or display name)."""
    names = _page_names(report_dir)
    read = read_report_files(report_dir)
    pages = [{**p, "visuals": [v for v in p["visuals"] if not v.get("is_visual_group")]}
             for p in composition_facts(read) if _num(p.get("width")) and _num(p.get("height"))]
    if not pages:
        raise ThemeError("no page with a usable size to sketch")
    if wanted is not None:
        hits = [p for p in pages if wanted in (p["page"], names.get(p["page"]))]
        if not hits:
            raise ThemeError("no such page; choose one of: " + ", ".join(
                sorted({names.get(p["page"], p["page"]) for p in pages})))
        return {**hits[0], "name": names.get(hits[0]["page"], hits[0]["page"])}
    best = max(pages, key=lambda p: len(p["visuals"]))  # max keeps the first of equals
    return {**best, "name": names.get(best["page"], best["page"])}


def _marks(kind: str, x: float, y: float, w: float, h: float, p: dict[str, Any]) -> str:
    """Fixed placeholder marks for one visual type; never values."""
    series, ink, muted = p["dataColors"], p["foreground"], p["gridline"]
    px, py, pw, ph = x + w * 0.08, y + h * 0.28, w * 0.84, h * 0.62  # drawing area under the title
    low = kind.casefold()
    out = []
    if "slicer" in low:
        for i in range(3):
            yy = py + ph * (i / 3.0 + 0.05)
            fill = p["selection"] if i == 0 else "none"
            out.append(f'<rect x="{px:.1f}" y="{yy:.1f}" width="{h * 0.07:.1f}" height="{h * 0.07:.1f}" '
                       f'fill="{fill}" stroke="{p["outline"]}"/>'
                       f'<rect x="{px + h * 0.12:.1f}" y="{yy:.1f}" width="{pw * 0.5:.1f}" height="{h * 0.07:.1f}" '
                       f'fill="{muted}"/>')
    elif "table" in low or "pivot" in low or "matrix" in low:
        out.append(f'<rect x="{px:.1f}" y="{py:.1f}" width="{pw:.1f}" height="{ph * 0.16:.1f}" fill="{p["tableHeader"]}"/>')
        for i in range(4):
            yy = py + ph * (0.2 + i * 0.2)
            fill = p["rowAlternate"] if i % 2 else p["surface"]
            out.append(f'<rect x="{px:.1f}" y="{yy:.1f}" width="{pw:.1f}" height="{ph * 0.16:.1f}" fill="{fill}"/>'
                       f'<rect x="{px + pw * 0.03:.1f}" y="{yy + ph * 0.06:.1f}" width="{pw * 0.5:.1f}" '
                       f'height="{ph * 0.04:.1f}" fill="{muted}"/>')
    elif any(s in low for s in ("card", "kpi", "gauge")):
        out.append(f'<rect x="{px:.1f}" y="{py + ph * 0.1:.1f}" width="{pw * 0.5:.1f}" height="{ph * 0.4:.1f}" '
                   f'rx="3" fill="{ink}"/><rect x="{px:.1f}" y="{py + ph * 0.65:.1f}" width="{pw * 0.3:.1f}" '
                   f'height="{ph * 0.1:.1f}" fill="{p["accent"]}"/>')
    elif any(s in low for s in ("pie", "donut")):
        r = min(pw, ph) * 0.45
        cx, cy = px + pw / 2, py + ph / 2
        circ = 2 * math.pi * r * 0.7
        out.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r * 0.7:.1f}" fill="none" stroke="{series[2]}" '
                   f'stroke-width="{r * 0.5:.1f}"/>'
                   f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r * 0.7:.1f}" fill="none" stroke="{series[0]}" '
                   f'stroke-width="{r * 0.5:.1f}" stroke-dasharray="{circ * 0.5:.1f} {circ:.1f}"/>'
                   f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r * 0.7:.1f}" fill="none" stroke="{series[1]}" '
                   f'stroke-width="{r * 0.5:.1f}" stroke-dasharray="{circ * 0.25:.1f} {circ:.1f}" '
                   f'stroke-dashoffset="{-circ * 0.5:.1f}"/>')
    elif "line" in low or "area" in low:
        for s, shape in enumerate(((0.7, 0.5, 0.6, 0.25, 0.35), (0.9, 0.8, 0.75, 0.6, 0.55))):
            pts = " ".join(f"{px + pw * i / 4:.1f},{py + ph * v:.1f}" for i, v in enumerate(shape))
            out.append(f'<polyline points="{pts}" fill="none" stroke="{series[s]}" stroke-width="2.5"/>')
    elif "bar" in low or "column" in low or "waterfall" in low or "histogram" in low:
        for s, frac in enumerate((0.5, 0.8, 0.35, 0.65, 0.45)):
            bw = pw / 6.5
            out.append(f'<rect x="{px + s * bw * 1.3:.1f}" y="{py + ph * (1 - frac):.1f}" width="{bw:.1f}" '
                       f'height="{ph * frac:.1f}" fill="{series[s % len(series)]}"/>')
    elif "textbox" in low:
        for i in range(3):
            out.append(f'<rect x="{px:.1f}" y="{py + ph * i * 0.25:.1f}" width="{pw * (0.9 - i * 0.2):.1f}" '
                       f'height="{ph * 0.08:.1f}" fill="{muted}"/>')
    else:
        out.append(f'<rect x="{px:.1f}" y="{py:.1f}" width="{pw:.1f}" height="{ph:.1f}" fill="none" '
                   f'stroke="{muted}" stroke-dasharray="4 3"/>')
    return "".join(out)


def _plain(kind: str) -> bool:
    """Drawn without a card behind it: text, shapes, images and buttons."""
    return any(s in kind.casefold() for s in ("textbox", "shape", "image", "button"))


def _kind_name(kind: str) -> str:
    """clusteredBarChart -> Clustered bar chart; an add-on visual's generated id says nothing."""
    words = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", kind.removesuffix("Ex")).lower()
    return "" if re.search(r"\d{3}", kind) else words[:1].upper() + words[1:]


def _svg(page: dict[str, Any], p: dict[str, Any]) -> str:
    pw, ph = float(page["width"]), float(page["height"])
    parts = [(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {pw:g} {ph:g}" role="img" '
             f'font-family="Segoe UI, system-ui, sans-serif" aria-label="Layout sketch, not a Power BI render">'
             f'<rect width="{pw:g}" height="{ph:g}" fill="{p["canvas"]}"/>')]
    boxes = []
    for v in page["visuals"]:
        pos = v.get("position") if isinstance(v.get("position"), dict) else {}
        x, y, w, h = (_num(pos.get(k)) for k in ("x", "y", "width", "height"))
        if None in (x, y, w, h) or w <= 0 or h <= 0:
            continue
        boxes.append((_num(pos.get("z")) or 0.0, v, x, y, w, h))
    for _z, v, x, y, w, h in sorted(boxes, key=lambda b: b[0]):
        kind = str(v.get("type") or "unknown")
        title = v.get("title_text") if v.get("title_shown") is not False and isinstance(v.get("title_text"), str) \
            and v.get("title_text") else ("" if _plain(kind) else _kind_name(kind))
        size = max(9.0, min(16.0, h * 0.11))
        room = max(3, int(w * 0.9 / (size * 0.55)))
        shown = title if len(title) <= room else title[:room - 1] + "…"
        box = 'fill="none"' if _plain(kind) else f'fill="{p["surface"]}" stroke="{p["gridline"]}"'
        parts.append(f'<g><rect x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" rx="4" {box}/>'
                     f'<text x="{x + w * 0.08:.1f}" y="{y + size * 1.4:.1f}" font-size="{size:.1f}" '
                     f'fill="{p["foreground"]}">{html.escape(shown)}</text>'
                     f'{_marks(kind, x, y, w, h, p)}</g>')
    parts.append("</svg>")
    return "".join(parts)


def build_gallery(report: Path, report_dir: Path, wanted: str | None) -> str:
    page = pick_page(report_dir, wanted)
    tiles, shown = [], []
    for preset in palette_presets():
        for mode in ("light", "dark"):
            p = load_palette(mode, None, preset)
            if p in shown:  # some presets are dark-only and fall back to executive-blue in light mode
                continue
            shown.append(p)
            cmd = f'vqs restyle "{report}" --palette {preset} --mode {mode}'
            tiles.append(f'<figure><div class="svg">{_svg(page, p)}</div><figcaption><b>{html.escape(preset)}</b> '
                         f'{mode}<br><code>{html.escape(cmd)}</code></figcaption></figure>')
    count = len(page["visuals"])
    return ('<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">'
            '<title>VQS restyle gallery</title><style>'
            'body{font-family:sans-serif;margin:24px;background:#f4f4f4;color:#111}'
            '.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(360px,1fr));gap:16px}'
            'figure{margin:0;background:#fff;border:1px solid #ccc;padding:8px}'
            'svg{width:100%;height:auto;display:block}code{font-size:11px;word-break:break-all}'
            '.note{background:#fff3cd;border:1px solid #d6b656;padding:8px}'
            '</style></head><body><h1>VQS restyle gallery</h1>'
            '<p class="note"><b>Layout sketch, not a Power BI render.</b> Boxes follow this report\'s page '
            f'"{html.escape(page["name"])}" ({count} visuals): real positions, titles and visual types, with '
            'fixed placeholder shapes instead of data. Real fonts, number formats and exceptions you set on '
            'individual visuals are not shown. Apply a palette to a copy and open it in Power BI Desktop '
            'to judge it.</p><div class="grid">' + "".join(tiles) + '</div></body></html>\n')


@accepts_pbix("report")
def write_gallery(report: str | Path, out: Path, wanted: str | None) -> Path:
    report_dir = resolve_report_dir(report)
    _validate_report(report_dir)
    text = build_gallery(Path(report), report_dir, wanted)
    target = Path(out) / "restyle-gallery.html"
    if target.exists():
        raise ThemeError(f"{target} already exists")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target
