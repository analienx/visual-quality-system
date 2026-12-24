"""Page-level optimizer: actual gaps, hierarchy and bounded search."""
from __future__ import annotations

from itertools import pairwise

from vqs.visual.spacing_audit import audit_spacing


def _page(xs, *, width=350, heights=None, kind="card"):
    heights = heights or [100] * len(xs)
    return {"page": "P1", "width": width, "height": 300, "visuals": [
        {"visual": chr(97+i), "type": kind, "position":
         {"x": x, "y": 20, "width": 100, "height": heights[i]}}
        for i, x in enumerate(xs)]}




def _gaps(page):
    rects = sorted((v["position"] for v in page["visuals"]), key=lambda r: r["x"])
    return [b["x"]-a["x"]-a["width"] for a,b in pairwise(rects)]










def test_min_padding_does_not_mandate_equal_peer_padding():
    page = _page([20,144], width=264)
    for v,n in zip(page["visuals"], (8,12), strict=True):
        v["padding"] = dict.fromkeys(("top","right","bottom","left"), n)
    sha = "a"*64
    policy = {"schema": "vqs.spacing-policy/1", "source_sha256": sha,
              "rules": {"min_container_padding": 6}}
    audit = audit_spacing([page], policy=policy, source_sha256=sha)
    findings = [f for f in audit["findings"] if f["subtype"] == "peer_padding_inconsistency"]
    assert findings and all(f["severity"] == "review" for f in findings)
    assert all(f["evidence_basis"] == "measured_source_signal" for f in findings)


























