"""Opt-in local rendered design loop; reuses existing capture and authoring ports.

No original launch, provider, mutation or promotion. Private state carries
only verified bundle identities and actual comparison decisions.
"""
from __future__ import annotations

import json
from pathlib import Path

from .capture import capture
from .evidence import digest
from .pbir import source_digest
from .repair.runtime import LocalBridgePort, open_candidate_instance, reload_instance
from .review.bundle import pack, verify
from .visual.candidate import controlled_context, source_scope
from .visual.compare import _compare_renders

MAX_RENDER_CANDIDATES = 2


class RenderSession:
    def __init__(self, report: Path, sha: str, out: Path, baseline_bundle=None):
        self.original=report
        self.original_sha=sha
        self.out=out
        self.report=report
        self.sha=sha
        self.bundle=Path(baseline_bundle).resolve() if baseline_bundle is not None else None
        self.parents=[]
        self.owned=False
        self.scale=2
        self.manifest_sha=None
        self.bundle_sha=None
        self.attempts=[]
        self.port=None

    def _checked_bundle(self, bundle, report, parents):
        info=verify(str(bundle),report=str(report),
                    parent_bundle_dirs=[str(p) for p in parents] or None)
        if info["lineage_status"]=="parent_bundle_unverified":
            raise ValueError("baseline lineage is not verified")
        manifest=json.loads((bundle/"capture-manifest.json").read_text(encoding="utf-8-sig"))
        return info,manifest,digest(bundle/"capture-manifest.json")

    def prepare(self):
        """Use a supplied verified baseline or capture an already-open original."""
        if source_digest(self.original)!=self.original_sha:
            raise ValueError("baseline source changed")
        if self.bundle is None:
            renders=self.out/"baseline-renders"
            # Capture only the exact existing clean original instance.
            # Do not open/reload/save the original.
            capture(str(self.original),str(renders),scale=self.scale,
                    live_data=True,_snapshot_model=True)
            self.bundle=self.out/"baseline-bundle"
            pack(str(self.original),str(renders),str(self.bundle),"vqs-design")
        info,manifest,self.manifest_sha=self._checked_bundle(self.bundle,self.original,[])
        if info["source_sha256"]!=self.original_sha:
            raise ValueError("baseline bundle stale")
        # No pointless candidate screenshots when the baseline lacks even
        # controlled table-data/default-state evidence. Raw receipt
        # consistency is not independent answer or interaction parity.
        pages=info["pages"]
        if not controlled_context(manifest,manifest,pages,set(pages),
                                  reports=(self.original,self.original),
                                  allow_fresh_measured_canvas=True):
            raise ValueError("baseline lacks controlled snapshot/default-state evidence")
        from .powerbi.snapshot import METHOD, _source_model
        att=manifest["page_fingerprints"]["data_snapshot_attestation"]
        if att["method"]!=METHOD or att["model"]!="source-model:"+_source_model(self.original)[1]:
            raise ValueError("baseline snapshot method/identity incompatible with local design; capture a new baseline")
        self.scale=manifest["desktop"]["scale"]
        self.bundle_sha=info["bundle_sha256"]
        return self.bundle

    def compare(self, candidate: Path, sha: str, *, source_improved=False):
        """One isolated capture and comparison; no unbounded retries."""
        if len(self.attempts)>=MAX_RENDER_CANDIDATES:
            raise ValueError("render candidate budget exhausted")
        attempt={"number":len(self.attempts)+1,"candidate_sha256":sha}
        self.attempts.append(attempt)
        try:
            if source_digest(self.original)!=self.original_sha or source_digest(self.report)!=self.sha:
                raise ValueError("selected baseline changed")
            if source_digest(candidate)!=sha:
                raise ValueError("candidate changed before capture")
            scope=source_scope(self.report,candidate,self.sha,sha)
            attempt["scope"]=scope
            if scope["status"]!="presentation_only":
                action="retain_baseline" if scope["status"] in ("protected_change","regression") else "hold_candidate"
                attempt["decision"]={"action":action,"reason":scope["reason"]}
                return attempt
            info,_,manifest_sha=self._checked_bundle(self.bundle,self.report,self.parents)
            if info["bundle_sha256"]!=self.bundle_sha or manifest_sha!=self.manifest_sha:
                raise ValueError("selected baseline evidence changed")
            number=attempt["number"]
            if self.port is None:
                self.port=LocalBridgePort()
            proof=open_candidate_instance(self.port,str(self.original),str(candidate),
                                          source_digest=sha,run_lease=f"design-{number}")
            # Record ownership before reload: a failed reload still leaves
            # an opened disposable window. The pinned authoring skill
            # prohibits closing/killing it automatically.
            attempt["opened_pid"]=proof["instance"]["pid"]
            attempt["desktop_lifecycle"]="owner_close_or_keep"
            instance=reload_instance(self.port,proof["instance"])
            pid=instance["pid"]
            renders=self.out/f"render-{number}"
            bundle=self.out/f"render-bundle-{number}"
            manifest=capture(str(candidate),str(renders),pid=pid,scale=self.scale,
                             owned_candidate=True,live_data=True,_snapshot_model=True,
                             baseline_bundle=str(self.bundle),
                             parent_bundle_dirs=[str(p) for p in self.parents] or None)
            attempt["capture"]={"strategy":manifest.get("capture_strategy"),
                                "fresh_pages":sum(p.get("origin")=="fresh_capture"
                                                  for p in manifest["page_provenance"].values()),
                                "carried_pages":sum(p.get("origin")=="carried_verified"
                                                    for p in manifest["page_provenance"].values())}
            pack(str(candidate),str(renders),str(bundle),"vqs-design")
            ancestors=[self.bundle,*self.parents]
            info,_,manifest_sha=self._checked_bundle(bundle,candidate,ancestors)
            result,details=_compare_renders(self.bundle,bundle,baseline_report=self.report,
                                            candidate_report=candidate,owned_candidate=True,
                                            owned_baseline=self.owned,
                                            source_improved=source_improved,
                                            parent_bundle_dirs=ancestors)
            if (source_digest(self.original)!=self.original_sha
                    or source_digest(self.report)!=self.sha or source_digest(candidate)!=sha):
                raise ValueError("source changed during rendered comparison")
            check,_,check_sha=self._checked_bundle(bundle,candidate,ancestors)
            if check["bundle_sha256"]!=info["bundle_sha256"] or check_sha!=manifest_sha:
                raise ValueError("candidate capture changed during comparison")
            baseline_check,_,baseline_manifest=self._checked_bundle(self.bundle,self.report,self.parents)
            if baseline_check["bundle_sha256"]!=self.bundle_sha or baseline_manifest!=self.manifest_sha:
                raise ValueError("baseline capture changed during comparison")
            attempt.update(bundle=bundle.relative_to(self.out).as_posix(),
                           bundle_sha256=info["bundle_sha256"],comparison=result,
                           decision=details["decision"],comparison_details=details)
            if details["decision"]["action"]=="prefer_candidate_for_review":
                self.parents=ancestors
                self.bundle=bundle
                self.bundle_sha=info["bundle_sha256"]
                self.manifest_sha=manifest_sha
                self.report=candidate
                self.sha=sha
                self.owned=True
            return attempt
        except (OSError,ValueError,TypeError,KeyError,LookupError,RuntimeError) as exc:
            attempt["decision"]={"action":"hold_candidate","reason":"local render or evidence unavailable"}
            attempt["error"]={"type":type(exc).__name__,"detail":str(exc)}
            return attempt
