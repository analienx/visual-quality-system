"""See the report: render pages in Power BI Desktop, optionally next to the original.

Opens disposable copies (never the report itself), captures the pages, closes only the windows it opened
and deletes the copies. The pictures show real report data, so they stay in a local folder.
"""
from __future__ import annotations

import hashlib
import html
import itertools
import json
import os
import shutil
import subprocess
import tempfile
import time
from collections import Counter
from pathlib import Path
from typing import Any

from vqs.check import _facts
from vqs.evidence import _decode_png, _unfilter_scanlines
from vqs.meaning import _model_digest, _visuals
from vqs.pbir import is_visual_group, resolve_visual_canvas_geometry
from vqs.pbix import is_pbix, unpack
from vqs.reader import write_prompts
from vqs.repair.runtime import BridgeUnavailable, LocalBridgePort, _same_path
from vqs.source_paths import resolve_project_input
from vqs.theme import _read_json
from vqs.visual.canvas import CanvasUnproven, crop_canvas, locate_desktop_canvas

_TRIES, _PAUSE = 8, 3.0  # a page is ready when two captures in a row are identical
_EMPTIED = 0.25  # a chart that shows less than this part of what it drew before
_VISIBLE, _PIXELS = 24, 12  # a pixel differs by more than this (of 255), and at least so many of them, before a visual counts as changed
_UIA_TIMEOUT = 45


def _is_windows() -> bool:
    return os.name == "nt"


def _uia_timeout(pages: dict[str, Any]) -> int:
    return max(_UIA_TIMEOUT, 20 + 8 * len(pages))

# Strictly read-only page-tab selection (SelectionItemPattern) + visual error inspection,
# scoped to the exact Desktop PID launched by VQS. Never clicks pixels or touches other windows.
_UIA_SCRIPT = r'''
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$req = [System.IO.File]::ReadAllText($env:VQS_UIA_REQ, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
$targetPid = [int]$req.pid
$root = [System.Windows.Automation.AutomationElement]::RootElement
$pidCond = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::ProcessIdProperty, $targetPid)

function Read-UiaProp($obj, [string]$propName) {
    if ($null -eq $obj) { throw "null object reading $propName" }
    $pi = $obj.GetType().GetProperty($propName, [System.Reflection.BindingFlags]'Public,Instance')
    if ($null -ne $pi) { return $pi.GetValue($obj, $null) }
    $mp = $obj.PSObject.Properties[$propName]
    if ($null -eq $mp) { throw "missing property $propName" }
    if ($mp -is [System.Management.Automation.PSScriptProperty]) {
        $vars = [System.Collections.Generic.List[psvariable]]::new()
        $vars.Add([psvariable]::new("this", $obj))
        return $mp.GetterScript.InvokeWithContext($null, $vars, $null)
    }
    return $mp.Value
}

function Find-Canvas($win) {
    try {
        $all = $win.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
    } catch {
        return $null
    }
    for ($i = 0; $i -lt $all.Count; $i++) {
        try {
            $el = $all.Item($i)
            $elCur = Read-UiaProp $el "Current"
            if ([string](Read-UiaProp $elCur "ClassName") -like "*displayAreaContainer*") { return $el }
        } catch {}
    }
    return $null
}

$mainWin = $null
$canvas = $null
for ($try = 0; $try -lt 5 -and $null -eq $canvas; $try++) {
    $wins = $root.FindAll([System.Windows.Automation.TreeScope]::Children, $pidCond)
    foreach ($w in $wins) {
        $c = Find-Canvas $w
        if ($null -ne $c) { $mainWin = $w; $canvas = $c; break }
    }
    if ($null -eq $canvas) { Start-Sleep -Milliseconds 1500 }
}
if ($null -eq $mainWin -or $null -eq $canvas) {
    [pscustomobject]@{ ok = $false; reason = "Desktop report canvas was not exposed to UI Automation"; pages = @() } | ConvertTo-Json -Depth 5 -Compress
    exit 0
}

$tabElements = New-Object 'System.Collections.Generic.Dictionary[string, object]'([System.StringComparer]::Ordinal)
$allWin = $mainWin.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
for ($i = 0; $i -lt $allWin.Count; $i++) {
    $el = $allWin.Item($i)
    try {
        $elCur = Read-UiaProp $el "Current"
        $elCt = [string](Read-UiaProp (Read-UiaProp $elCur "ControlType") "ProgrammaticName")
        $elCls = [string](Read-UiaProp $elCur "ClassName")
        if ($elCt -eq "ControlType.TabItem" -and $elCls -like "*thumbnail-container*" -and $elCls -like "*section*") {
            $tabName = [string](Read-UiaProp $elCur "Name")
            if ($tabName -and -not $tabElements.ContainsKey($tabName)) { $tabElements[$tabName] = $el }
        }
    } catch {}
}

$results = @()
foreach ($pageName in @($req.pages)) {
    $checked = $false
    $reason = ""
    $errors = @()
    if ($tabElements.ContainsKey($pageName)) {
        $tab = $tabElements[$pageName]
        try {
            $sel = $tab.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern)
            if (-not [bool](Read-UiaProp (Read-UiaProp $sel "Current") "IsSelected")) {
                try {
                    $scr = $tab.GetCurrentPattern([System.Windows.Automation.ScrollItemPattern]::Pattern)
                    $scr.ScrollIntoView()
                } catch {}
                $sel.Select()
                Start-Sleep -Milliseconds 1800
            }
            $checked = [bool](Read-UiaProp (Read-UiaProp $sel "Current") "IsSelected")
            if (-not $checked) { $reason = "page tab did not become active" }
        } catch {
            $reason = "could not select page tab"
        }
    } elseif ($tabElements.Count -eq 0) {
        $reason = "page tabs were not exposed to UI Automation"
    } else {
        $reason = "page tab not found in Desktop"
    }

    if ($checked) {
        if (-not (Get-Command Read-UiaProp -ErrorAction SilentlyContinue)) {
            function Read-UiaProp($obj, [string]$propName) {
                if ($null -eq $obj) { throw "null object reading $propName" }
                $pi = $obj.GetType().GetProperty($propName, [System.Reflection.BindingFlags]'Public,Instance')
                if ($null -ne $pi) { return $pi.GetValue($obj, $null) }
                $mp = $obj.PSObject.Properties[$propName]
                if ($null -eq $mp) { throw "missing property $propName" }
                if ($mp -is [System.Management.Automation.PSScriptProperty]) {
                    $vars = [System.Collections.Generic.List[psvariable]]::new()
                    $vars.Add([psvariable]::new("this", $obj))
                    return $mp.GetterScript.InvokeWithContext($null, $vars, $null)
                }
                return $mp.Value
            }
        }
        $expectCount = 1
        if ($null -ne $req.expected_visuals) {
            foreach ($prop in $req.expected_visuals.PSObject.Properties) {
                if ($prop.Name -ceq $pageName) { $expectCount = [int]$prop.Value; break }
            }
        }
        $retryMs = 1500
        if ($null -ne $req -and $req.PSObject.Properties.Name -contains "retry_ms" -and $null -ne $req.retry_ms) {
            $parsedRetry = 0
            if ([int]::TryParse([string]$req.retry_ms, [ref]$parsedRetry) -and $parsedRetry -ge 0) {
                $retryMs = $parsedRetry
            }
        }
        $inspectedVisuals = 0
        $inspectFailures = 0
        $loadingVisuals = 0
        for ($attempt = 0; $attempt -lt 4; $attempt++) {
            $c = $null
            try {
                $c = Find-Canvas $mainWin
            } catch {
                $checked = $false
                $reason = "could not inspect report canvas after switching page"
                break
            }
            if ($null -eq $c) {
                $checked = $false
                $reason = "report canvas disappeared after switching page"
                break
            }
            $inspectedVisuals = 0
            $inspectFailures = 0
            $loadingVisuals = 0
            $errors = @()
            $desc = $null
            try {
                $desc = $c.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
            } catch {
                $inspectFailures += 1
            }
            if ($null -ne $desc) {
                for ($j = 0; $j -lt $desc.Count; $j++) {
                    $vc = $null
                    $vcur = $null
                    $vcls = ""
                    try {
                        $vc = $desc.Item($j)
                        $vcur = Read-UiaProp $vc "Current"
                        $vcls = [string](Read-UiaProp $vcur "ClassName")
                    } catch {
                        $inspectFailures += 1
                        continue
                    }
                    if ($vcls -notmatch "(?:^|\s)visualContainer(?:\s|$)") { continue }
                    $inspectedVisuals += 1
                    try {
                        $vname = [string](Read-UiaProp $vcur "Name")
                        $vct = [string](Read-UiaProp (Read-UiaProp $vcur "ControlType") "ProgrammaticName")
                        if (-not $vct) { throw "empty ControlType.ProgrammaticName on visualContainer" }
                        $kids = $vc.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
                        $hasErr = ($vname -match "(?i)visual error:")
                        $vcLoading = ($vname -match "(?i)visuals?\s+(?:are|is)\s+loading")
                        $title = ""
                        $errSpanEls = @()
                        $errBoxEls = @()
                        $texts = @()
                        for ($k = 0; $k -lt $kids.Count; $k++) {
                            $kd = $kids.Item($k)
                            try {
                                $kcur = Read-UiaProp $kd "Current"
                                $kcls = [string](Read-UiaProp $kcur "ClassName")
                                $kct  = [string](Read-UiaProp (Read-UiaProp $kcur "ControlType") "ProgrammaticName")
                                if (-not $kct) { throw "empty ControlType.ProgrammaticName" }
                                $knm  = ([string](Read-UiaProp $kcur "Name")).Trim()
                                $khlp = ([string](Read-UiaProp $kcur "HelpText")).Trim()
                                if ($knm -match "(?i)^visuals?\s+(?:are|is)\s+loading\.{0,3}$" -or $khlp -match "(?i)^visuals?\s+(?:are|is)\s+loading\.{0,3}$") {
                                    $isOff = $false
                                    $offPi = $kcur.GetType().GetProperty("IsOffscreen", [System.Reflection.BindingFlags]'Public,Instance')
                                    if ($null -ne $offPi) {
                                        $isOff = [bool]$offPi.GetValue($kcur, $null)
                                    } elseif ($null -ne $kcur.PSObject.Properties["IsOffscreen"]) {
                                        $isOff = [bool](Read-UiaProp $kcur "IsOffscreen")
                                    }
                                    if (-not $isOff) { $vcLoading = $true }
                                }
                                if ($kcls -match "(?i)\b(?:errorSpan|visualError)\b") {
                                    $hasErr = $true
                                    $errSpanEls += $kd
                                } elseif ($kcls -match "(?i)\b(?:errorSeeMore|errorContainer)\b") {
                                    $hasErr = $true
                                    $errBoxEls += $kd
                                }
                                if (-not $title -and $kcls -like "*visualTitle*") {
                                    if ($khlp) { $title = $khlp } elseif ($knm) { $title = $knm }
                                }
                                if ($kct -eq "ControlType.Text" -and $knm -and $kcls -notmatch "(?i)(?:visualTitle|subTitle)") {
                                    if ($knm -notmatch "^[\uE000-\uF8FF]+$" -and $knm -notmatch "(?i)^visuals?\s+(?:are|is)\s+loading\.{0,3}$") {
                                        $texts += $knm
                                    }
                                }
                            } catch {
                                $inspectFailures += 1
                            }
                        }
                        if ($vcLoading) { $loadingVisuals += 1 }
                        if ($hasErr) {
                            if (-not $title -and $vname -match "^(.*?)\s*\.?\s*(?i:visual error:)") {
                                $title = $Matches[1].Trim()
                            }
                            $skipTexts = @("See details", "Fix this", "Fix References", "Visuals are loading...")
                            $errEls = @($errSpanEls) + @($errBoxEls)
                            $errTexts = @()
                            foreach ($ee in $errEls) {
                                try {
                                    $ecur = Read-UiaProp $ee "Current"
                                    $ecls = [string](Read-UiaProp $ecur "ClassName")
                                    $ect  = [string](Read-UiaProp (Read-UiaProp $ecur "ControlType") "ProgrammaticName")
                                    if (-not $ect) { throw "empty ControlType.ProgrammaticName" }
                                    $enm  = ([string](Read-UiaProp $ecur "Name")).Trim()
                                    if ($ect -eq "ControlType.Text" -and $enm -and $ecls -notmatch "(?i)(?:visualTitle|subTitle)" -and $enm -ne $title -and $enm -notin $skipTexts -and $enm -notmatch "^[\uE000-\uF8FF]+$") {
                                        $errTexts += $enm
                                    }
                                    $eKids = $ee.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
                                    for ($m = 0; $m -lt $eKids.Count; $m++) {
                                        $ek = $eKids.Item($m)
                                        try {
                                            $ekcur = Read-UiaProp $ek "Current"
                                            $ekcls = [string](Read-UiaProp $ekcur "ClassName")
                                            $ekct  = [string](Read-UiaProp (Read-UiaProp $ekcur "ControlType") "ProgrammaticName")
                                            if (-not $ekct) { throw "empty ControlType.ProgrammaticName" }
                                            $ekn   = ([string](Read-UiaProp $ekcur "Name")).Trim()
                                            if ($ekct -eq "ControlType.Text" -and $ekn -and $ekcls -notmatch "(?i)(?:visualTitle|subTitle)" -and $ekn -ne $title -and $ekn -notin $skipTexts -and $ekn -notmatch "^[\uE000-\uF8FF]+$") {
                                                $errTexts += $ekn
                                            }
                                        } catch {
                                            $inspectFailures += 1
                                        }
                                    }
                                } catch {
                                    $inspectFailures += 1
                                }
                            }
                            $msg = ""
                            foreach ($t in $errTexts) { $msg = $t; break }
                            if (-not $msg -and $vname -match "(?i)visual error:\s*(.+)$") {
                                $msg = $Matches[1].Trim()
                            }
                            if (-not $msg) {
                                foreach ($t in $texts) {
                                    if ($t -ne $title -and $t -notin $skipTexts) {
                                        $msg = $t; break
                                    }
                                }
                            }
                            if (-not $msg) { $msg = "visual error reported by Power BI Desktop" }
                            $errors += [pscustomobject]@{ visual = $title; message = $msg }
                        }
                    } catch {
                        $inspectFailures += 1
                    }
                }
            }
            $needMore = ($loadingVisuals -gt 0) -or ($expectCount -gt 0 -and $inspectedVisuals -lt $expectCount)
            if ($inspectFailures -gt 0 -or -not $needMore) { break }
            if ($attempt -lt 3 -and $retryMs -gt 0) { Start-Sleep -Milliseconds $retryMs }
        }
        if ($checked) {
            if ($inspectFailures -gt 0) {
                $checked = $false
                $reason = "visual inspection failed on $inspectFailures element(s)"
            } elseif ($loadingVisuals -gt 0) {
                $checked = $false
                $reason = "$loadingVisuals visual(s) were still loading during UI Automation inspection"
            } elseif ($expectCount -gt 0 -and $inspectedVisuals -lt $expectCount) {
                $checked = $false
                if ($inspectedVisuals -eq 0) {
                    $reason = "no visuals were exposed to UI Automation on this page"
                } else {
                    $reason = "only $inspectedVisuals of $expectCount visual(s) were exposed to UI Automation on this page"
                }
            }
        }
    }
    $results += [pscustomobject]@{ name = $pageName; checked = $checked; reason = $reason; errors = @($errors) }
}
[pscustomobject]@{ ok = $true; reason = ""; pages = @($results) } | ConvertTo-Json -Depth 6 -Compress
'''


def _visible_visual_count(page_dir: Path) -> int:
    """Count visible non-group visuals on a page so UIA can detect missing or partial trees; malformed metadata blocks."""
    visuals_root = page_dir / "visuals"
    if not visuals_root.exists():
        return 0
    if not visuals_root.is_dir():
        raise ValueError(f"malformed visuals directory: {page_dir.name}")
    docs: dict[str, dict[str, Any]] = {}
    seen_norm: set[str] = set()
    for vf in sorted(visuals_root.glob("*/visual.json")):
        try:
            doc = json.loads(vf.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            raise ValueError(f"malformed visual.json: {page_dir.name}/{vf.parent.name}") from exc
        if not isinstance(doc, dict):
            raise ValueError(f"malformed visual.json: {page_dir.name}/{vf.parent.name}")  # noqa: TRY004
        has_visual = "visual" in doc
        has_group = "visualGroup" in doc
        if (has_visual and not isinstance(doc["visual"], dict)) or (has_group and not isinstance(doc["visualGroup"], dict)) or (
                has_visual == has_group):
            raise ValueError(f"malformed visual.json: {page_dir.name}/{vf.parent.name}")
        if "isHidden" in doc and not isinstance(doc["isHidden"], bool):
            raise ValueError(f"malformed visual.json: {page_dir.name}/{vf.parent.name}")
        if "parentGroupName" in doc and doc["parentGroupName"] is not None and not isinstance(doc["parentGroupName"], str):
            raise ValueError(f"malformed visual.json: {page_dir.name}/{vf.parent.name}")
        if "name" in doc and (not isinstance(doc["name"], str) or not doc["name"].strip()):
            raise ValueError(f"malformed visual.json: {page_dir.name}/{vf.parent.name}")
        vid = doc.get("name", vf.parent.name)
        norm_id = vid.strip().casefold()
        if norm_id in seen_norm:
            raise ValueError(f"malformed visual.json: duplicate visual id {vid!r} on {page_dir.name}")
        seen_norm.add(norm_id)
        docs[vid] = doc

    def hidden(doc: dict[str, Any]) -> bool:
        cur: dict[str, Any] | None = doc
        visited: set[int] = set()
        while isinstance(cur, dict) and id(cur) not in visited:
            visited.add(id(cur))
            if cur.get("isHidden") is True:
                return True
            parent = cur.get("parentGroupName")
            cur = docs.get(parent) if isinstance(parent, str) else None
        return False

    return sum(1 for d in docs.values() if isinstance(d.get("visual"), dict) and not hidden(d))


def _pages(report: Path) -> dict[str, dict[str, Any]]:
    """Visible pages in report order: {id: {name, canvas, visuals}}; hidden ones are left out."""
    root, found = report / "definition" / "pages", {}
    try:
        order = json.loads((root / "pages.json").read_text(encoding="utf-8-sig")).get("pageOrder") or []
    except (OSError, ValueError, AttributeError):
        order = []
    files = {f.parent.name: f for f in root.glob("*/page.json")}
    for page in [*(p for p in order if p in files), *sorted(files.keys() - set(order))]:
        doc = json.loads(files[page].read_text(encoding="utf-8-sig"))
        if not isinstance(doc, dict):
            raise ValueError(f"malformed page.json: {page}")  # noqa: TRY004
        if doc.get("visibility") != "HiddenInViewMode":
            found[page] = {"name": str(doc.get("displayName") or page), "canvas": (doc.get("width"), doc.get("height")),
                           "visuals": _visible_visual_count(files[page].parent)}
    return found


def _changed(report: Path, baseline: Path) -> dict[str, Any]:
    from vqs.pbir import read_report_files
    from vqs.xray import _diff_against_baseline

    diff = _diff_against_baseline(report, read_report_files(report), baseline)
    if "error" in diff:
        raise ValueError(diff["error"])
    return diff


def _expected(sides: dict[str, tuple[str, str | None]], everything: bool) -> dict[str, set[str]] | None:
    """{page: visuals that may look different}, by their own files and the formulas they show; None when all may.

    None among a page's visuals means any of them: its filters, a slicer or its other settings changed.
    """
    from vqs.reach import reach

    if everything:
        return None
    (base, base_model), (head, head_model) = sides["before"], sides["after"]
    out: dict[str, set[str]] = {}
    docs = [_visuals(Path(r)) for r in (base, head)]
    for page, visual in docs[0].keys() | docs[1].keys():
        if docs[0].get((page, visual)) != docs[1].get((page, visual)):
            changed = out.setdefault(page, set())
            changed.add(visual)
            if any("slicer" in str((d.get((page, visual), {}).get("visual") or {}).get("visualType")).casefold() for d in docs):
                changed.add(None)
    files = [{f.parent.name: _read_json(f) for f in (Path(r) / "definition" / "pages").glob("*/page.json")} for r in (base, head)]
    for page in files[0].keys() | files[1].keys():
        if files[0].get(page) != files[1].get(page):
            out.setdefault(page, set()).add(None)
    for places in (reach(base, base_model, head, head_model) or {"visuals": {}})["visuals"].values():
        for page, visual in places:
            out.setdefault(page, set()).add(visual)
    return out


def _moved(before: Path, after: Path, canvas: tuple[Any, Any], boxes: list[tuple[str, tuple[float, ...]]]) -> list[str] | None:
    """Visuals whose pixels differ between two pictures of a page; None when the pictures cannot be compared.

    A difference belongs to the smallest visual around it, so a panel behind a changed card is not reported.
    """
    (width, height, channels, _), other = (shots := [_decode_png(p) for p in (before, after)])
    if (width, height, channels) != other[:3] or not all(isinstance(n, (int, float)) and n > 0 for n in canvas):
        return None
    if abs(width / height - canvas[0] / canvas[1]) > 0.02:  # the whole window: the page was not found in it
        return None
    old, new = (_unfilter_scanlines(width, channels, s[3]) for s in shots)
    scale, stride, areas = width / canvas[0], width * channels, []
    for name, (x, y, w, h) in sorted(boxes, key=lambda b: b[1][2] * b[1][3]):
        areas.append((name, max(0, round(x * scale)), max(0, round(y * scale)), min(width, round((x + w) * scale)), min(height, round((y + h) * scale))))
    hits = dict.fromkeys((a[0] for a in areas), 0)
    for row in range(height):
        a, b = old[row * stride:(row + 1) * stride], new[row * stride:(row + 1) * stride]
        if a == b or not (here := [area for area in areas if area[2] <= row < area[4]]):
            continue
        for x in range(width):
            i = x * channels
            if (a[i:i + channels] != b[i:i + channels] and max(abs(p - q) for p, q in zip(a[i:i + channels], b[i:i + channels])) > _VISIBLE
                    and (name := next((n for n, left, _, right, _ in here if left <= x < right), None))):
                hits[name] += 1
    return [name for name in hits if hits[name] >= _PIXELS]


def _drawn(shot: Path, canvas: tuple[Any, Any], boxes: dict[str, tuple[float, ...]]) -> dict[str, float]:
    """The part of each visual's box, 0 to 1, that is not its most common colour. Every second pixel is enough."""
    width, _, channels, packed = _decode_png(shot)
    raw, scale, out = _unfilter_scanlines(width, channels, packed), width / canvas[0], {}
    for name, (x, y, w, h) in boxes.items():
        left, right = max(0, round((x + 4) * scale)), min(width, round((x + w - 4) * scale))
        rows = range(max(0, round((y + 4) * scale)), min(len(raw) // (width * channels), round((y + h - 4) * scale)), 2)
        seen = Counter(raw[i:i + channels] for row in rows for i in range((row * width + left) * channels, (row * width + right) * channels, 2 * channels))
        if seen:
            most = seen.most_common(1)[0][0]
            out[name] = sum(n for colour, n in seen.items() if max(abs(p - q) for p, q in zip(colour, most)) > _VISIBLE) / seen.total()
    return out


def _differences(rows: dict[str, dict[str, Any]], reports: dict[str, Path], canvases: dict[str, tuple[Any, Any]], expected: dict[str, set[str]] | None) -> None:
    """Say on each row which visuals look different, and which of them have no reason in the files."""
    docs, was = _visuals(reports["after"]), _visuals(reports["before"])
    for page, row in rows.items():
        if "before" not in row or "after" not in row:
            continue
        here = {visual: doc for (p, visual), doc in docs.items() if p == page}
        boxes, labels = [], {}
        for visual, doc in here.items():
            place = resolve_visual_canvas_geometry(here, visual)
            if (at := place["canvas_position"]) and not place["effective_hidden"] and not is_visual_group(doc):
                boxes.append((visual, (at["x"], at["y"], at["width"], at["height"])))
                facts = _facts(doc)
                labels[visual] = f"“{facts['label']}” ({facts['kind']})" if facts["label"] != facts["kind"] else facts["kind"]
        earlier = {visual: doc for (p, visual), doc in was.items() if p == page}  # a removed visual's group may still be there
        for visual, doc in ((v, d) for v, d in earlier.items() if v not in here):  # what it covered shows up now
            place = resolve_visual_canvas_geometry(earlier, visual)
            if (at := place["canvas_position"]) and not place["effective_hidden"] and not is_visual_group(doc):
                boxes.append((visual, (at["x"], at["y"], at["width"], at["height"])))
                labels[visual] = f"“{_facts(doc)['label']}” (removed)"
        moved = _moved(Path(row["before"]), Path(row["after"]), canvases[page], boxes)
        if moved is None:
            row["looks_different"] = "not compared: the pictures differ in size or show the whole window"
            continue
        place = dict(boxes)
        data = {v: place[v] for v in moved if v in here and v in earlier and _facts(here[v])["fields"]
                and "slicer" not in (kind := str(here[v]["visual"].get("visualType")).casefold())
                and kind == str((earlier[v].get("visual") or {}).get("visualType")).casefold()}  # another kind of visual may well be emptier
        was_drawn, now_drawn = (_drawn(Path(row[side]), canvases[page], data) for side in ("before", "after"))
        if empty := [labels[v] for v in data if v in now_drawn and was_drawn.get(v, 0) >= 0.02 and now_drawn[v] < _EMPTIED * was_drawn[v]]:
            row["nearly_empty_now"] = empty
        row["looks_different"] = [labels[v] for v in moved] if len(moved) < len(boxes) or len(boxes) < 2 else "every visual"
        if expected is not None:
            may = expected.get(page, set())
            if None not in may and (odd := [labels[v] for v in moved if v not in may]):
                row["without_a_reason_in_the_files"] = odd
            if same := [labels[v] for v in sorted(may & labels.keys()) if v not in moved]:
                row["changed_but_looks_the_same"] = same


def _stage(source: str | Path, report: Path, model: str | None, cache: Path | None, root: Path) -> Path:
    """Disposable copy with data; returns the file to open."""
    root.mkdir(parents=True)
    if is_pbix(source):
        return Path(shutil.copyfile(source, root / f"{report.stem}.pbix"))
    shutil.copytree(report, root / report.name, ignore=shutil.ignore_patterns(".pbi"))
    if model is not None:
        folder = Path(model).parent
        if folder.parent != report.parent:
            raise ValueError("the semantic model is outside the report's project folder")
        shutil.copytree(folder, root / folder.name, ignore=shutil.ignore_patterns(".pbi"))
        (root / folder.name / ".pbi").mkdir()
        shutil.copyfile(cache, root / folder.name / ".pbi" / "cache.abf")
    pbip = root / f"{report.name.removesuffix('.Report')}.pbip"
    pbip.write_text(json.dumps({"version": "1.0", "artifacts": [{"report": {"path": report.name}}],
                                "settings": {"enableAutoRecovery": False}}), encoding="utf-8")
    return pbip


def _dotted_frame(shot: Path, canvas: tuple[Any, Any]) -> dict[str, Any]:
    """Page box from Desktop's dotted left and right page edges, for a page that fills the window height.

    Looser than the evidence-grade locator on purpose: this crop is only for looking.
    """
    width, height, channels, packed = _decode_png(shot)
    raw, stride = _unfilter_scanlines(width, channels, packed), width * channels

    def dotted(x: int) -> bool:
        dark = [value < 160 for value in raw[x * channels::stride]]
        return 0.4 * height < sum(dark) < 0.6 * height and sum(a != b for a, b in itertools.pairwise(dark)) > height / 5

    edges = [x for x in range(width) if dotted(x)]
    page = edges[-1] - edges[0] + 1 if edges else 0
    if abs(page - height * canvas[0] / canvas[1]) > 0.01 * width:
        raise CanvasUnproven("no dotted page edges that fit the page")
    return {"crop": [edges[0], 0, page, height], "raw_pixels": [width, height],
            "source_sha256": hashlib.sha256(shot.read_bytes()).hexdigest()}


def _open(port: LocalBridgePort, pbip: Path) -> int:
    """Open the copy and return the process Desktop started for it."""
    code, text = port._run(["open", str(pbip), "--timeout", "120"])
    try:
        return int(json.loads(text)["launched"]["launchedProcessId"])
    except (ValueError, KeyError, TypeError) as exc:
        raise BridgeUnavailable(f"Power BI Desktop did not open the copy (exit {code}): {text[:300]}") from exc


def _close(pid: int) -> None:
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False)


def _wait_loaded(port: LocalBridgePort, pid: int, pbip: Path) -> None:
    state = "no answer"
    for _ in range(40):
        for item in port.status().get("instances") or []:
            if isinstance(item, dict) and str(item.get("pid")) == str(pid):
                if item.get("bridgeStatus") == "connected" and _same_path(str(item.get("currentFilePath") or ""), str(pbip)):
                    return
                state = str((item.get("error") or {}).get("message") or item.get("bridgeStatus"))
        time.sleep(_PAUSE)
    raise BridgeUnavailable(f"Power BI Desktop opened but the report did not load: {state[:300]}. If it is not signed in, "
                            "it waits at its sign-in window: sign in once, or close that window while look is running")


def _parse_uia_errors(raw: Any, pages: dict[str, dict[str, Any]]) -> tuple[dict[str, list[str]], list[str]]:
    """Validate and format UI Automation visual error results; malformed shapes never crash or silently pass."""
    if not isinstance(raw, dict):
        return {}, ["visual error check returned malformed data"]
    if raw.get("ok") is False:
        reason = str(raw.get("reason") or "unknown error").strip()[:200]
        return {}, [f"visual error check did not run: {reason}"]
    if raw.get("ok") is not True:
        return {}, ["visual error check returned malformed status"]
    entries = raw.get("pages")
    if not isinstance(entries, list):
        return {}, ["visual error check returned malformed page list"]
    by_name: dict[str, list[dict[str, Any]]] = {}
    notes: list[str] = []
    malformed_page = False
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str) or not entry["name"]:
            malformed_page = True
            continue
        by_name.setdefault(entry["name"], []).append(entry)
    if malformed_page:
        notes.append("visual error check returned malformed page entry")
    found: dict[str, list[str]] = {}
    for page_id, info in pages.items():
        name = str(info["name"])
        matched = by_name.get(name)
        if not matched:
            notes.append(f"{name}: visual error check did not return a result")
            continue
        if len(matched) > 1:
            notes.append(f"{name}: visual error check returned duplicate page results")
        formatted: list[str] = []
        bad_entry = False
        for entry in matched:
            checked = entry.get("checked") is True
            if not checked:
                reason = str(entry.get("reason") or "page was not inspected").strip()[:200]
                notes.append(f"{name}: visual error check did not inspect this page ({reason})")
            raw_errors = entry.get("errors")
            if raw_errors is None and not checked:
                continue
            if not isinstance(raw_errors, list):
                notes.append(f"{name}: visual error check returned malformed error list")
                continue
            for item in raw_errors:
                if not isinstance(item, dict):
                    bad_entry = True
                    continue
                raw_visual, raw_message = item.get("visual"), item.get("message")
                if (raw_visual is not None and not isinstance(raw_visual, str)) or (
                        raw_message is not None and not isinstance(raw_message, str)):
                    bad_entry = True
                    continue
                visual = (raw_visual or "").strip()
                message = (raw_message or "").strip()
                if not message and not visual:
                    bad_entry = True
                    continue
                text = f"“{visual}”: {message or 'visual error'}" if visual else message
                if text not in formatted:
                    formatted.append(text)
        if bad_entry:
            notes.append(f"{name}: visual error check returned malformed error entry")
        if formatted:
            found[page_id] = formatted
    return found, notes


def _uia_visual_errors(pid: int, pages: dict[str, dict[str, Any]], timeout: int | None = None) -> tuple[dict[str, list[str]], list[str]]:
    """Inspect `pages` on Desktop `pid` via built-in Windows UI Automation (read-only, zero third-party deps)."""
    if not _is_windows() or not pages:
        return {}, []
    timeout = _uia_timeout(pages) if timeout is None else timeout
    with tempfile.TemporaryDirectory(prefix="vqs-uia-", ignore_cleanup_errors=True) as tmp:
        req = Path(tmp) / "req.json"
        req.write_text(json.dumps({
            "pid": pid,
            "pages": [str(info["name"]) for info in pages.values()],
            "expected_visuals": {str(info["name"]): int(info.get("visuals", 1)) for info in pages.values()},
        }, ensure_ascii=False), encoding="utf-8")
        try:
            proc = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _UIA_SCRIPT],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=timeout, check=False, env={**os.environ, "VQS_UIA_REQ": str(req)})
        except subprocess.TimeoutExpired:
            return {}, ["visual error check timed out"]
        except OSError as exc:
            return {}, [f"visual error check could not start: {exc}"]
    if proc.returncode != 0 or not proc.stdout.strip():
        detail = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:200]
        return {}, [f"visual error check failed: {detail}"]
    try:
        payload = json.loads(proc.stdout)
    except ValueError as exc:
        return {}, [f"visual error check returned invalid JSON: {exc}"]
    return _parse_uia_errors(payload, pages)


def _capture(port: LocalBridgePort, pbip: Path, pages: dict[str, dict[str, Any]], out: Path,
             errors: dict[str, list[str]] | None = None, uia_notes: list[str] | None = None) -> list[str]:
    """Capture `pages` into out/<n>.png; returns notes. Closes the window it opened, and no other."""
    notes, pid = [], _open(port, pbip)
    try:
        _wait_loaded(port, pid, pbip)
        for n, (page, info) in enumerate(pages.items(), 1):
            shot, last, text = out / f"{n:02d}-window.png", None, ""
            for _ in range(_TRIES):
                code, text = port._run(["screenshot", page, "--pid", str(pid), "--output", str(shot), "--scale", "1"])
                if code != 0:  # a page that is still loading refuses at first
                    time.sleep(_PAUSE)
                    continue
                now = hashlib.sha256(shot.read_bytes()).hexdigest()
                if now == last:
                    break
                last = now
                time.sleep(_PAUSE)
            else:
                if last is None:
                    raise BridgeUnavailable(f"capture of {info['name']} failed: {text[:300]}")
                notes.append(f"{info['name']}: the page was still changing when it was captured")
            final = out / f"{n:02d}.png"
            for locate in (locate_desktop_canvas, _dotted_frame):
                try:
                    crop_canvas(shot, final, locate(shot, info["canvas"]))
                    shot.unlink()
                    break
                except (CanvasUnproven, TypeError, ZeroDivisionError):
                    continue
            else:  # still useful: the page plus Desktop's margins and filter pane
                shot.replace(final)
        if errors is not None:
            if hasattr(port, "visual_errors"):
                found, err_notes = _parse_uia_errors(port.visual_errors(pid, pages), pages)
            elif isinstance(port, LocalBridgePort) and _is_windows():
                found, err_notes = _uia_visual_errors(pid, pages)
            else:
                found, err_notes = {}, []
            errors.update(found)
            notes += err_notes
            if uia_notes is not None:
                uia_notes += err_notes
    finally:
        _close(pid)
    return notes


def _write_html(out: Path, title: str, rows: list[dict[str, Any]]) -> Path:
    body = []
    for row in rows:
        shots = "".join(f'<figure><figcaption>{side}</figcaption><img src="{Path(row[side]).parent.name}/'
                        f'{Path(row[side]).name}" alt="{html.escape(row["name"])}, {side}"></figure>'
                        for side in ("before", "after") if side in row)
        said = [f"{text}: {html.escape(', '.join(row[key]) if isinstance(row[key], list) else row[key]) or 'nothing'}" for key, text in (
            ("visual_errors", "Visual errors in Power BI Desktop"), ("visual_errors_before", "Visual errors before"),
            ("nearly_empty_now", "Shows almost nothing now"), ("looks_different", "Looks different"), ("without_a_reason_in_the_files", "Changed without a reason in the files"),
            ("changed_but_looks_the_same", "Changed in the files, but looks the same")) if key in row]
        body.append(f"<h2>{html.escape(row['name'])}</h2><p>{'<br>'.join(said)}</p><div>{shots}</div>")
    path = out / "look.html"
    path.write_text(
        '<!doctype html><html lang="en"><meta charset="utf-8"><title>' + html.escape(title) + "</title><style>"
        "body{font:15px system-ui;margin:24px;background:#f4f4f5;color:#18181b}div{display:flex;gap:16px;flex-wrap:wrap}"
        "figure{margin:0;flex:1 1 560px}img{width:100%;border:1px solid #d4d4d8}</style>"
        f"<h1>{html.escape(title)}</h1>" + "".join(body) + "</html>\n", encoding="utf-8")
    return path


def look(report: str | Path, baseline: str | Path | None = None, out: Path | None = None,
         pages: list[str] | None = None, port: LocalBridgePort | None = None) -> dict[str, Any]:
    """Render `report` (and `baseline`); with a baseline only changed pages, unless `pages` names them."""
    if port is None and not _is_windows():
        raise ValueError("look needs Windows with Power BI Desktop")
    files = {**({"before": baseline} if baseline is not None else {}), "after": report}
    if any(str(path).casefold().endswith(".pbit") for path in files.values()):
        raise ValueError("a template (.pbit) holds no data to show: open it in Power BI Desktop, load the data and save it as .pbix")
    with tempfile.TemporaryDirectory(prefix="vqs-", ignore_cleanup_errors=True) as tmp:
        sides = {side: (str(unpack(path, Path(tmp).resolve() / side)), None) if is_pbix(path)
                 else resolve_project_input(str(path)) for side, path in files.items()}
        return _look(files, sides, out, pages, port)


def _look(files: dict[str, str | Path], sides: dict[str, tuple[str, str | None]], out: Path | None,
          pages: list[str] | None, port: LocalBridgePort | None) -> dict[str, Any]:
    from vqs.cli import _private_run_root

    baseline = files.get("before")
    reports = {side: Path(path) for side, (path, _) in sides.items()}
    listed = {side: _pages(path) for side, path in reports.items()}
    wanted, notes = listed["after"], []
    diff = _changed(reports["after"], reports["before"]) if baseline is not None else {}
    if pages:
        keys = {p.casefold() for p in pages}
        wanted = {p: i for p, i in wanted.items() if p.casefold() in keys or i["name"].casefold() in keys}
        if len(wanted) < len(keys):
            raise ValueError("unknown page; pages are: " + ", ".join(i["name"] for i in listed["after"].values()))
    elif baseline is not None:
        changed = set(diff["recommended_recapture_pages"])
        if why := diff.get("every_page_because"):
            notes.append(f"every page is shown, because a change in the model may reach them all: {why}")
        wanted = {p: i for p, i in wanted.items() if p in changed}
        if hidden := len(changed - listed["after"].keys()):
            notes.append(f"{hidden} changed hidden page(s) not rendered")
    if not wanted:
        return {"tool": "vqs.look", "verdict": "pass", "pages": [], "notes": [*notes, "no visible page changed"]}
    caches = {}
    digests = {side: _model_digest(model) for side, (_, model) in sides.items()}
    for side, (_, model) in sides.items():
        if model is None:
            continue
        # A copy made by restyle has no data; a model that is identical but for formulas on the pages can lend its own.
        same = len(set(digests.values())) == 1 or (diff.get("model_changed") and "every_page_because" not in diff)
        donors = [side, *(s for s in sides if s != side and same)]
        caches[side] = next((c for s in donors if (c := Path(sides[s][1]).parent / ".pbi" / "cache.abf").is_file()), None)
        if caches[side] is None:
            raise ValueError(f"{reports[side].name} has no loaded data, so its pages would be blank: open the original "
                             "in Power BI Desktop, refresh, save, then run look with it as the baseline")
    port = port or LocalBridgePort(timeout=240)
    out = Path(out).resolve() if out is not None else _private_run_root() / f"look-{time.strftime('%Y%m%d-%H%M%S')}"
    if out.exists() and any(out.iterdir()):
        raise ValueError(f"--out is not empty: {out}")
    rows = {p: {"page": p, "name": i["name"]} for p, i in wanted.items()}
    uia_failed: list[str] = []
    with tempfile.TemporaryDirectory(prefix="vqs-look-", ignore_cleanup_errors=True) as tmp:
        for side, (_, model) in sides.items():
            shown = {p: listed[side][p] for p in wanted if p in listed[side]}
            if not shown:
                continue
            (out / side).mkdir(parents=True, exist_ok=True)
            pbip = _stage(files[side], reports[side], model, caches.get(side), Path(tmp).resolve() / side)
            side_errors: dict[str, list[str]] = {}
            side_uia_notes: list[str] = []
            notes += [f"{side}: {n}" for n in _capture(port, pbip, shown, out / side, errors=side_errors, uia_notes=side_uia_notes)]
            uia_failed += [f"{side}: {n}" for n in side_uia_notes]
            for n, page in enumerate(shown, 1):
                rows[page][side] = str(out / side / f"{n:02d}.png")
                if page in side_errors:
                    rows[page]["visual_errors" if side == "after" else "visual_errors_before"] = side_errors[page]
        for _ in range(10):  # Desktop releases its files a moment after it is closed
            shutil.rmtree(tmp, ignore_errors=True)
            if not Path(tmp).exists():
                break
            time.sleep(1)
        else:
            notes.append(f"could not delete the temporary copy, which contains report data: {tmp}")
    if baseline is not None:
        _differences(rows, reports, {p: i["canvas"] for p, i in wanted.items()}, _expected(sides, bool(diff.get("global_changed"))))
    done = list(rows.values())
    prompts = write_prompts(out, done, reports["before"]) if baseline is not None else []
    broken = any("visual_errors" in row for row in done)
    empty = any("nearly_empty_now" in row for row in done)
    reasons = [
        *(["Power BI Desktop reported visual errors on rendered pages: see visual_errors"] if broken else []),
        *(["Power BI Desktop visual error check could not verify all rendered pages: see notes"] if uia_failed else []),
        *(["a visual that showed data before shows almost nothing now: see nearly_empty_now"] if empty else []),
    ]
    return {"tool": "vqs.look", "verdict": "needs_review" if (broken or empty or uia_failed) else "pass",
            **({"reason": "; ".join(reasons)} if reasons else {}),
            "html": str(_write_html(out, reports["after"].stem, done)),
            "pages": done, "notes": notes,
            **({"reader_test": {"prompts": prompts, "next": "optional: give each prompt to 3 fresh small models, save the "
                                f"replies as answers-before-1.json, answers-after-1.json and so on in {out}, then run: "
                                f"vqs reader {out}"}} if prompts else {}),
            "note": "pictures for a person or agent to compare; VQS reports Desktop visual errors, changed visuals and emptied charts"}
