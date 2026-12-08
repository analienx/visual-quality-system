"""Opt-in local rendered design loop; reuses existing capture and authoring ports.

No original launch, provider, mutation or promotion. Private state carries
only verified bundle identities and actual comparison decisions.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from .capture import capture
from .evidence import digest
from .pbir import source_digest
from .repair.runtime import (
    LocalBridgePort,
    apply_report_revision,
    open_candidate_instance,
    reload_instance,
    stage_render_workspace,
)
from .review.bundle import pack, verify
from .stage_timer import stage
from .visual.candidate import controlled_context, select_observed_candidate, source_scope
from .visual.compare import _compare_renders

MAX_RENDER_CANDIDATES = 2


# Owner-approved declared tolerances (#216, 2026-12-08), recorded in every
# comparison. Edge: Desktop 2.159 places a visual's edge up to ~2 px from its
# exact scaled box (Manufacturing, scale 2.30; Contoso shows up to 2.8 px).
# Unedited visuals: Desktop re-rasterizes them by 1-2 levels after an edit
# (Contoso Shape Map, a Manufacturing card); tolerated only up to 2 levels per
# channel and 0.5% of that visual's area, and reported, never "explained".
DESIGN_EDGE_MARGIN_PX=2
DESIGN_UNEDITED_TOLERANCE={"max_level":2,"max_fraction":0.005}
# A reload is proven only by this many pixels changing by more than the
# tolerated level inside the edited visuals (one 3x3 glyph-sized patch).
WITNESS_MIN_PIXELS=9


def _timed(name, fn, *args, **kwargs):
    with stage(name):
        return fn(*args, **kwargs)
RELOAD_SETTLE_SECONDS=90
RELOAD_SETTLE_READS=3
RELOAD_SETTLE_POLL=1.0


class WorkspaceDrift(RuntimeError):
    """The persistent render workspace cannot prove it shows the requested revision."""

    def __init__(self, reason, detail=""):
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason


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
        self.baseline_surface=None
        self.scale=2
        self.manifest_sha=None
        self.bundle_sha=None
        self.attempts=[]
        self.port=None
        self.observation_pages=None
        self.snapshot_observation=None
        self.snapshot_context=None
        # One disposable Desktop window reused across candidates. A render
        # surface only: evidence binds to the immutable candidate directory.
        self.ws={"state":"unopened","report":None,"pid":None,"loaded_sha":None,"loaded_report":None,
                 "unsaved":None,"clean_seen":False,"version":None,"pages":{},"fps":{},
                 "launches":0,"launch_seconds":[],"reloads":0,"reload_seconds":[],"reloads_over_unsaved":0}

    def workspace_summary(self):
        ws=self.ws
        return {"state":ws["state"],"pid":ws["pid"],"desktop_launches":ws["launches"],
                "launch_seconds":ws["launch_seconds"],
                "reloads":ws["reloads"],"reload_seconds":ws["reload_seconds"],
                "reloads_over_unsaved":ws["reloads_over_unsaved"],
                "save_state":None if ws["unsaved"] is None else
                ("run_owned_unsaved_stable" if ws["unsaved"] else "clean"),
                "lifecycle":"owner_close_or_keep","baseline":self.baseline_surface}

    def _ws_instance(self,*,expected_sha):
        """Fresh status for the workspace PID; drift stops before any screenshot."""
        from .capture import _desktop_version, select_instance
        ws=self.ws
        try:
            payload=self.port.status()
        except OSError as exc:
            raise WorkspaceDrift("workspace_lost",str(exc)) from exc
        instances=payload.get("instances") if isinstance(payload,dict) else None
        if not isinstance(instances,list):
            raise WorkspaceDrift("workspace_identity_changed","Bridge status has no instances list")
        if not any(isinstance(i,dict) and str(i.get("pid"))==str(ws["pid"]) for i in instances):
            raise WorkspaceDrift("workspace_lost",f"Desktop PID {ws['pid']} is gone")
        try:
            instance=select_instance(ws["report"],ws["pid"],60,status_payload=payload,owned_candidate=True)
        except (LookupError,TypeError,OSError) as exc:
            raise WorkspaceDrift("workspace_identity_changed",str(exc)) from exc
        if not isinstance(instance.get("hasUnsavedChanges"),bool):
            raise WorkspaceDrift("workspace_identity_changed","save state is not a boolean")
        version=_desktop_version(instance)[0]
        if ws["version"] is not None and version!=ws["version"]:
            raise WorkspaceDrift("workspace_identity_changed","Desktop version changed")
        if source_digest(ws["report"])!=expected_sha:
            raise WorkspaceDrift("workspace_source_drift","workspace bytes differ from the expected revision")
        return instance,version

    def _ws_settled(self,*,expected_sha):
        """Bridge acknowledges reload before Desktop applies it: the PID briefly
        reports no report. Require consecutive matching reads; lost PID or
        drifted bytes still stop at once."""
        deadline=time.monotonic()+RELOAD_SETTLE_SECONDS
        streak=0
        while True:
            try:
                found=self._ws_instance(expected_sha=expected_sha)
                streak+=1
                if streak>=RELOAD_SETTLE_READS:
                    return found
            except WorkspaceDrift as exc:
                if exc.reason!="workspace_identity_changed" or time.monotonic()>=deadline:
                    raise
                streak=0
            time.sleep(RELOAD_SETTLE_POLL)

    def _ws_reload(self,instance):
        ws=self.ws
        ws["reloads_over_unsaved"]+=instance.get("hasUnsavedChanges") is True
        started=time.monotonic()
        reloaded=reload_instance(self.port,instance)
        ws["reload_seconds"].append(round(time.monotonic()-started,3))
        ws["reloads"]+=1
        return reloaded.get("_reload")

    def _ws_record_unsaved(self,instance):
        """Monotonic save state: once clean after a reload, it must stay clean."""
        ws=self.ws
        unsaved=instance["hasUnsavedChanges"]
        if ws["clean_seen"] and unsaved:
            raise WorkspaceDrift("workspace_unsaved_drift","clean workspace became unsaved after reload")
        ws["clean_seen"]=ws["clean_seen"] or not unsaved
        ws["unsaved"]=unsaved

    def _render_workspace(self,candidate,sha,number,attempt):
        """Show ``candidate`` in the workspace window; return (PID, pixel refs).

        First use opens once. Later candidates sync report files, reload in
        place and re-prove identity, save state and bytes before capture.
        """
        from .capture_plan import compute_page_fingerprints
        ws=self.ws
        if ws["state"]=="lost":
            raise WorkspaceDrift("workspace_lost","render workspace is no longer bound; no silent relaunch")
        if self.port is None:
            self.port=LocalBridgePort()
        fps=compute_page_fingerprints(candidate)["pages"]
        refs=None
        if ws["state"]!="unopened":
            changed=[p for p in fps if fps[p]!=ws["fps"].get(p)]
            refs={p:ws["pages"][p] for p in changed if p in ws["pages"]}
            if not refs:
                # No same-window pixels of a changed page: a reload could not
                # be witnessed, so pay one recorded fresh open instead.
                attempt["desktop_fallback"]="no_pixel_reference"
                ws["state"]="unopened"
        if ws["state"]=="unopened":
            ws["state"]="lost"  # only a fully bound open makes it reusable
            name="render-workspace" if not ws["launches"] else f"render-workspace-{ws['launches']+1}"
            ws.update(report=stage_render_workspace(str(candidate),str(self.out/name),sha),
                      pid=None,unsaved=None,clean_seen=False,version=None,pages={},fps={})
            opened_at=time.monotonic()
            proof=open_candidate_instance(self.port,str(self.original),ws["report"],
                                          source_digest=sha,run_lease=f"design-{number}")
            # Record ownership before reload: a failed reload still leaves
            # an opened disposable window. The pinned authoring skill
            # prohibits closing/killing it automatically.
            ws["pid"]=proof["instance"]["pid"]
            ws["launches"]+=1
            ws["launch_seconds"].append(round(time.monotonic()-opened_at,3))
            attempt["opened_pid"]=ws["pid"]
            attempt["desktop_lifecycle"]="owner_close_or_keep"
            result=self._ws_reload(proof["instance"])
            refs=None
            kept={}
        else:
            if ws["state"]=="ready":
                instance,_=self._ws_instance(expected_sha=ws["loaded_sha"])
                if instance["hasUnsavedChanges"]!=ws["unsaved"]:
                    raise WorkspaceDrift("workspace_unsaved_drift","save state changed without a VQS action")
            ws["state"]="unknown"
            try:
                apply_report_revision(ws["report"],str(candidate),sha)
            except OSError as exc:
                raise WorkspaceDrift("revision_apply_failed",str(exc)) from exc
            instance,_=self._ws_instance(expected_sha=sha)
            # From here Desktop may show an unproven revision: old pixels are
            # references for this witness only, never for a later one.
            kept={p:png for p,png in ws["pages"].items() if fps.get(p)==ws["fps"].get(p)}
            ws["pages"]={}
            result=self._ws_reload(instance)
        instance,version=self._ws_settled(expected_sha=sha)
        self._ws_record_unsaved(instance)
        ws["version"]=version
        ws["state"]="unknown"  # bound; "ready" only after a witnessed capture
        attempt["desktop"]={"pid":ws["pid"],"launched":refs is None,
                            "reload":{"seconds":ws["reload_seconds"][-1],"result":result}}
        return ws["pid"],(refs,kept,fps)

    def _witness(self,manifest,sha,refs,kept,fps,*,report,renders):
        """Prove the reload shows the edit; same PID alone proves nothing.

        ``refs`` holds this window's last proven frames (image, sha256,
        calibration) of pages whose source changed. A page proves the reload
        only if, against that frame, at least WITNESS_MIN_PIXELS pixels inside
        the visuals edited since the loaded revision change by more than the
        tolerated rasterization level. Every changed page must prove itself;
        changed bytes alone could be a stale frame plus tolerated noise; an
        unmeasurable canvas or a changed page left uncaptured is unproven.
        """
        from .visual.compare import ComparisonBlocked, _page_inventory, edit_attributed_pixels
        new={page:(str(Path(renders)/manifest["page_images"][page]),
                   manifest["files"][manifest["page_images"][page]],manifest.get("calibration"))
             for page,entry in manifest["page_provenance"].items()
             if entry.get("origin")=="fresh_capture"}
        witness=None
        if refs is not None:
            compared=[p for p in refs if p in new]
            if len(compared)!=len(refs):
                raise WorkspaceDrift("revision_load_unproven",
                                     "a page changed since the loaded revision was not recaptured")
            differing=[p for p in compared if new[p][1]!=refs[p][1]]
            if not differing:
                raise WorkspaceDrift("revision_load_unproven",
                                     "no changed page shows new pixels in the reused window")
            canvas=_page_inventory(Path(report),"reloaded")
            attributed={}
            for page in differing:
                try:
                    attributed[page]=edit_attributed_pixels(
                        refs[page],new[page],canvas[page],self.ws["loaded_report"],report,page,
                        level=DESIGN_UNEDITED_TOLERANCE["max_level"],margin=DESIGN_EDGE_MARGIN_PX,
                        enough=WITNESS_MIN_PIXELS)
                except (ComparisonBlocked,KeyError) as exc:
                    raise WorkspaceDrift("revision_load_unproven",
                                         f"witness frame not measurable: {exc}"[:300]) from exc
            # Every changed page proves itself: one page's new pixels never
            # vouch for another page that may still show the old revision.
            proven=[p for p,n in attributed.items() if n>=WITNESS_MIN_PIXELS]
            witness={"basis":"same_pid_edit_attributed_change_per_page",
                     "changed_pages_with_reference":len(compared),
                     "differing_pages":len(differing),"attributed_pages":len(proven),
                     "min_pixels":WITNESS_MIN_PIXELS,"level_above":DESIGN_UNEDITED_TOLERANCE["max_level"],
                     "proven":len(proven)==len(compared)}
            if not witness["proven"]:
                raise WorkspaceDrift("revision_effect_unattributed",
                                     "changed pixels are not attributable to the edited visuals: "
                                     "a stale reload, or an edit with no measurable rendered effect")
        self.ws.update(state="ready",loaded_sha=sha,loaded_report=str(report),fps=fps,pages={**kept,**new})
        return witness

    def _checked_bundle(self, bundle, report, parents):
        info=verify(str(bundle),report=str(report),
                    parent_bundle_dirs=[str(p) for p in parents] or None)
        if info["lineage_status"]=="parent_bundle_unverified":
            raise ValueError("baseline lineage is not verified")
        manifest=json.loads((bundle/"capture-manifest.json").read_text(encoding="utf-8-sig"))
        return info,manifest,digest(bundle/"capture-manifest.json")

    def _checked_observation(self,root,report,pages,*,owned=False):
        """Verify a private affected-page receipt, never a full review bundle."""
        from .capture_plan import is_link_or_junction
        from .visual.compare import _capture_files, _manifest_geometry, _page_inventory

        path=root/"design-observation.json"
        if any(is_link_or_junction(p) for p in (root,*root.parents,path)):
            raise ValueError("private observation path is linked")
        if (root/"capture-manifest.json").exists() or (root/"bundle.json").exists():
            raise ValueError("ambiguous full and partial observation evidence")
        before=digest(path)
        manifest=json.loads(path.read_text(encoding="utf-8-sig"))
        if (self._scoped_evidence(manifest,report,owned=owned,observed_pages=pages) is None
                and self._snapshot_observation(manifest,report,owned=owned,observed_pages=pages) is None):
            raise ValueError("invalid source-bound affected-page observation")
        inventory=_page_inventory(report,"design observation")
        selected={page:size for page,size in inventory.items() if page in set(pages)}
        _capture_files(root,manifest,set(selected),"design observation")
        _manifest_geometry(manifest,selected,"design observation")
        if digest(path)!=before:
            raise ValueError("private observation changed during verification")
        return {"source_sha256":manifest["source_sha256"],"pages":list(selected),
                "observation_sha256":before},manifest,before

    @staticmethod
    def _scoped_evidence(manifest,report,*,owned=False,observed_pages=None):
        """Review-only evidence. Never grants data-bound selection or reuse."""
        from .capture_plan import _normalize_readiness, _validate_fingerprint_chain, compute_page_fingerprints
        from .powerbi.design_probes import METHOD as PROBE_METHOD
        from .powerbi.design_probes import compile_questions
        from .powerbi.snapshot import _source_model
        try:
            readiness=manifest["data_readiness"]
            fp=manifest["page_fingerprints"]
            pages=list(fp["page_order"])
            problems,_,snap,attested,_=_validate_fingerprint_chain(
                fp,expected_pages=pages,manifest_source_sha256=manifest["source_sha256"])
            selected=pages if observed_pages is None else [p for p in pages if p in set(observed_pages)]
            if (not selected or (observed_pages is not None and set(selected)!=set(observed_pages))
                    or set(manifest["page_images"])!=set(selected)
                    or set(manifest["page_provenance"])!=set(selected)):
                return None
            if observed_pages is not None:
                marker=manifest.get("design_observation")
                if marker!={"schema":"vqs.design-page-observation/1",
                           "observation_basis":"scoped_dax_probes_affected_pages",
                           "observed_pages":selected,
                           "unobserved_pages":[p for p in pages if p not in selected],
                           "full_report_equivalence":"unproven"}:
                    return None
            elif "design_observation" in manifest:
                return None
            if (problems or snap is not None or attested
                    or readiness["method"]!=PROBE_METHOD or readiness["populated"] is not True
                    or any(manifest["page_provenance"][page] != {
                        "origin":"fresh_capture","page_fingerprint":fp["pages"][page],
                        "sha256":manifest["files"][manifest["page_images"][page]]}
                           for page in selected)):
                return None
            desktop=manifest["desktop"]
            ctx=fp["runtime_context"]
            save=desktop["save_state"]
            if (save["reported_unsaved"] is not False and not
                    (owned and save.get("policy")=="run-owned-candidate" and save["reported_unsaved"] is True)):
                return None
            if (not isinstance(ctx["desktop_version"],str) or not ctx["desktop_version"]
                    or not isinstance(ctx["bridge_version"],list) or not ctx["bridge_version"]
                    or ctx["desktop_version"]!=desktop["desktop_version"]
                    or ctx["bridge_version"]!=desktop["bridge_version"]
                    or ctx["scale"]!=desktop["scale"]
                    or ctx["state"]!="default" or ctx["interactions"]!=[]):
                return None
            if (manifest["state"]!="default" or manifest["interactions_applied"]!=[]
                    or readiness["scope"]["model"]!="source-model:"+_source_model(report)[1]
                    or readiness["scope"].get("source_sha256")!=manifest["source_sha256"]
                    or readiness["scope"].get("roles")
                    or readiness["scope"].get("filters")
                    or readiness["scope"].get("period") is not None):
                return None
            actual=compute_page_fingerprints(report)
            if (actual["source_sha256"]!=manifest["source_sha256"]
                    or actual["global_source_sha256"]!=fp["global_source_sha256"]
                    or actual["page_local_sha256"]!=fp["page_local_sha256"]):
                return None
            if _normalize_readiness({**readiness,"scope_echo":readiness["scope"]})!=fp["runtime_context"]["readiness"]:
                return None
            _,expected=compile_questions(report)
            coverage=readiness["design_answer_coverage"]
            if (not isinstance(coverage,dict) or set(coverage)!=set(expected)|{"observed_questions","unknown_questions"}
                    or any(type(n) is not int or n<0 for n in coverage.values())
                    or any(coverage[k]!=v for k,v in expected.items())
                    or coverage["observed_questions"]<1
                    or coverage["observed_questions"]+coverage["unknown_questions"]!=coverage["unique_questions"]):
                return None
            return coverage
        except (OSError,ValueError,TypeError,KeyError,AttributeError):
            return None

    @staticmethod
    def _snapshot_observation(manifest,report,*,owned=False,observed_pages=None):
        """Verify an exact-row-snapshot affected-page observation, never a full bundle."""
        from .capture_plan import _validate_fingerprint_chain, compute_page_fingerprints
        from .powerbi.snapshot import METHOD as SNAPSHOT_METHOD
        from .powerbi.snapshot import _source_model
        try:
            if not observed_pages:
                return None
            fp=manifest["page_fingerprints"]
            pages=list(fp["page_order"])
            problems,_,snap,attested,_=_validate_fingerprint_chain(
                fp,expected_pages=pages,manifest_source_sha256=manifest["source_sha256"])
            selected=[p for p in pages if p in set(observed_pages)]
            if (not selected or set(selected)!=set(observed_pages)
                    or len(selected)==len(pages)
                    or set(manifest["page_images"])!=set(selected)
                    or set(manifest["page_provenance"])!=set(selected)):
                return None
            marker=manifest.get("design_observation")
            if marker!={"schema":"vqs.design-page-observation/1",
                        "observation_basis":"exact_row_snapshot_affected_pages",
                        "observed_pages":selected,
                        "unobserved_pages":[p for p in pages if p not in selected],
                        "full_report_equivalence":"unproven"}:
                return None
            att=fp.get("data_snapshot_attestation")
            desktop=manifest["desktop"]
            if (problems or not attested or not isinstance(att,dict)
                    or not isinstance(snap,str) or att.get("snapshot_sha256")!=snap
                    or att.get("method")!=SNAPSHOT_METHOD
                    or att.get("model")!="source-model:"+_source_model(report)[1]
                    or att.get("desktop_pid")!=desktop.get("pid")
                    or att.get("source_sha256")!=manifest["source_sha256"]):
                return None
            if any(manifest["page_provenance"][page] != {
                    "origin":"fresh_capture","page_fingerprint":fp["pages"][page],
                    "sha256":manifest["files"][manifest["page_images"][page]]}
                   for page in selected):
                return None
            ctx=fp["runtime_context"]
            save=desktop["save_state"]
            if (save["reported_unsaved"] is not False and not
                    (owned and save.get("policy")=="run-owned-candidate" and save["reported_unsaved"] is True)):
                return None
            if (not isinstance(ctx["desktop_version"],str) or not ctx["desktop_version"]
                    or not isinstance(ctx["bridge_version"],list) or not ctx["bridge_version"]
                    or ctx["desktop_version"]!=desktop["desktop_version"]
                    or ctx["bridge_version"]!=desktop["bridge_version"]
                    or ctx["scale"]!=desktop["scale"]
                    or ctx["state"]!="default" or ctx["interactions"]!=[]
                    or manifest["state"]!="default" or manifest["interactions_applied"]!=[]):
                return None
            actual=compute_page_fingerprints(report)
            if (actual["source_sha256"]!=manifest["source_sha256"]
                    or actual["global_source_sha256"]!=fp["global_source_sha256"]
                    or actual["page_local_sha256"]!=fp["page_local_sha256"]):
                return None
            return {"snapshot_sha256":snap,"model":att["model"],"method":att["method"]}
        except (OSError,ValueError,TypeError,KeyError,AttributeError):
            return None

    def prepare(self,*,candidate=None,candidate_sha=None):
        """Use a supplied verified baseline or capture an already-open original."""
        if source_digest(self.original)!=self.original_sha:
            raise ValueError("baseline source changed")
        selected=None
        if candidate is not None:
            scope=source_scope(self.original,candidate,self.original_sha,candidate_sha)
            if scope["status"]!="presentation_only":
                raise ValueError("candidate outside permitted presentation scope")
            selected=tuple(scope["pages"])
        if self.bundle is None:
            renders=self.out/"baseline-renders"
            # Capture only the exact existing clean original instance.
            # Do not open/reload/save the original.
            try:
                captured=_timed("capture",capture,str(self.original),str(renders),scale=self.scale,
                        live_data=True,_snapshot_model=True,_design_pages=selected)
                self.baseline_surface={"surface":"user_owned_original"}
            except LookupError as exc:
                # Owner decision (#216): when the original is not open or not
                # clean, render a disposable copy in the run-owned window.
                captured,renders=self._workspace_baseline(selected,str(exc))
            if "design_observation" in captured:
                self.observation_pages=selected
                self.bundle=renders
            else:
                self.bundle=self.out/"baseline-bundle"
                pack(str(self.original),str(renders),str(self.bundle),"vqs-design")
        if self.observation_pages is not None:
            info,manifest,self.manifest_sha=self._checked_observation(
                self.bundle,self.original,self.observation_pages,owned=self.owned)
        else:
            info,manifest,self.manifest_sha=self._checked_bundle(self.bundle,self.original,[])
        if info["source_sha256"]!=self.original_sha:
            raise ValueError("baseline bundle stale")
        # No pointless candidate screenshots when the baseline lacks even
        # controlled table-data/default-state evidence. Raw receipt
        # consistency is not independent answer or interaction parity.
        pages=info["pages"]
        self.scoped_coverage=self._scoped_evidence(
            manifest,self.original,owned=self.owned,observed_pages=self.observation_pages)
        self.scoped_context=manifest["page_fingerprints"]["runtime_context"] if self.scoped_coverage else None
        self.snapshot_observation=(
            self._snapshot_observation(manifest,self.original,owned=self.owned,
                                       observed_pages=self.observation_pages)
            if self.scoped_coverage is None and self.observation_pages is not None else None
        )
        self.snapshot_context=(
            {k:v for k,v in manifest["page_fingerprints"]["runtime_context"].items() if k!="readiness"}
            if self.snapshot_observation is not None else None
        )
        if self.scoped_coverage is None and self.snapshot_observation is None:
            if not controlled_context(manifest,manifest,pages,set(pages),
                                      reports=(self.original,self.original),
                                      allow_fresh_measured_canvas=True,
                                      owned_candidate=self.owned,owned_baseline=self.owned):
                raise ValueError("baseline lacks controlled snapshot/default-state evidence")
            from .powerbi.snapshot import METHOD, _source_model
            att=manifest["page_fingerprints"]["data_snapshot_attestation"]
            if att["method"]!=METHOD or att["model"]!="source-model:"+_source_model(self.original)[1]:
                raise ValueError("baseline snapshot method/identity incompatible with local design; capture a new baseline")
        self.scale=manifest["desktop"]["scale"]
        self.bundle_sha=info.get("bundle_sha256",info.get("observation_sha256"))
        return self.bundle

    def _workspace_baseline(self,selected,reason):
        """Capture a disposable copy of the original in the run-owned window.

        The same window then reloads candidates, so the baseline pixels are
        the first witness reference and the whole run opens Desktop once.
        """
        from .repair.runtime import stage_baseline_project

        copy=stage_baseline_project(str(self.original),str(self.out/"baseline-project"),self.original_sha)
        record={}
        with stage("desktop_reload"):
            pid,refs=self._render_workspace(Path(copy),self.original_sha,0,record)
        renders=self.out/"baseline-renders-workspace"
        manifest=_timed("capture",capture,self.ws["report"],str(renders),pid=pid,scale=self.scale,
                         owned_candidate=True,live_data=True,_snapshot_model=True,
                         _design_pages=selected)
        if manifest["desktop"]["save_state"]["reported_unsaved"]!=self.ws["unsaved"]:
            raise WorkspaceDrift("workspace_unsaved_drift","save state changed during baseline capture")
        with stage("reload_witness"):
            self._witness(manifest,self.original_sha,*refs,report=copy,renders=renders)
        self.owned=True
        self.baseline_surface={"surface":"run_owned_workspace","reason":reason[:200],
                               "desktop":record.get("desktop")}
        return manifest,renders

    def compare(self, candidate: Path, sha: str, *, source_improved=False, targets=None):
        """One isolated capture and comparison; no unbounded retries.

        ``targets`` (render-guided trials) bind preference: every trial must
        measurably improve its own declared defect, whatever else improved.
        """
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
            if self.observation_pages is not None:
                # A continuation may touch a verified subset: source_scope
                # proves every other page byte-identical. A page the
                # selected baseline never observed has no evidence: hold.
                if not set(scope["pages"])<=set(self.observation_pages):
                    attempt["decision"]={"action":"hold_candidate",
                                         "reason":"affected page outside the selected baseline observation"}
                    return attempt
                info,_,manifest_sha=self._checked_observation(
                    self.bundle,self.report,self.observation_pages,owned=self.owned)
            else:
                info,_,manifest_sha=self._checked_bundle(self.bundle,self.report,self.parents)
            if info.get("bundle_sha256",info.get("observation_sha256"))!=self.bundle_sha or manifest_sha!=self.manifest_sha:
                raise ValueError("selected baseline evidence changed")
            number=attempt["number"]
            scoped=self.scoped_coverage is not None
            snapshot_subset=self.snapshot_observation is not None
            if scoped and number!=1:
                raise ValueError("scoped design permits only one observed candidate")
            with stage("desktop_reload"):
                pid,refs=self._render_workspace(candidate,sha,number,attempt)
            renders=self.out/f"render-{number}"
            bundle=self.out/f"render-bundle-{number}"
            selected=tuple(scope["pages"]) if (scoped or snapshot_subset) else None
            # Capture binds the window by its workspace path; everything
            # after it verifies against the immutable candidate (same digest).
            manifest=_timed("capture",capture,self.ws["report"],str(renders),pid=pid,scale=self.scale,
                             owned_candidate=True,live_data=True,_snapshot_model=True,
                             baseline_bundle=None if (scoped or snapshot_subset) else str(self.bundle),
                             parent_bundle_dirs=[str(p) for p in self.parents] or None,
                             _design_pages=selected,
                             _design_expected_query_hash=self.scoped_context["readiness"]["query_hash"] if scoped else None,
                             **({"_design_expected_snapshot_hash":self.snapshot_observation["snapshot_sha256"]}
                                if snapshot_subset else {}))
            if manifest["desktop"]["save_state"]["reported_unsaved"]!=self.ws["unsaved"]:
                raise WorkspaceDrift("workspace_unsaved_drift","save state changed during capture")
            with stage("reload_witness"):
                witness=self._witness(manifest,sha,*refs,report=candidate,renders=renders)
            if witness is not None:
                attempt["desktop"]["witness"]=witness
            attempt["capture"]={"strategy":manifest.get("capture_strategy"),
                                "fresh_pages":sum(p.get("origin")=="fresh_capture"
                                                  for p in manifest["page_provenance"].values()),
                                "carried_pages":sum(p.get("origin")=="carried_verified"
                                                    for p in manifest["page_provenance"].values())}
            partial="design_observation" in manifest
            ancestors=[self.bundle,*self.parents]
            if partial:
                bundle=renders
                info,_,manifest_sha=self._checked_observation(bundle,candidate,selected,owned=True)
            else:
                pack(str(candidate),str(renders),str(bundle),"vqs-design")
                info,_,manifest_sha=self._checked_bundle(bundle,candidate,[] if scoped else ancestors)
            result,details=_timed("comparison",_compare_renders,self.bundle,bundle,baseline_report=self.report,
                                            candidate_report=candidate,owned_candidate=True,
                                            owned_baseline=self.owned,
                                            source_improved=source_improved,
                                            parent_bundle_dirs=ancestors,
                                            margin=DESIGN_EDGE_MARGIN_PX,
                                            tolerance=DESIGN_UNEDITED_TOLERANCE,
                                            _observed_pages=selected)
            if (source_digest(self.original)!=self.original_sha
                    or source_digest(self.report)!=self.sha or source_digest(candidate)!=sha):
                raise ValueError("source changed during rendered comparison")
            if partial:
                check,_,check_sha=self._checked_observation(bundle,candidate,selected,owned=True)
            else:
                check,_,check_sha=self._checked_bundle(bundle,candidate,[] if scoped else ancestors)
            if check!=info or check_sha!=manifest_sha:
                raise ValueError("candidate capture changed during comparison")
            if self.observation_pages is not None:
                baseline_check,_,baseline_manifest=self._checked_observation(
                    self.bundle,self.report,self.observation_pages,owned=self.owned)
            else:
                baseline_check,_,baseline_manifest=self._checked_bundle(self.bundle,self.report,self.parents)
            if baseline_check.get("bundle_sha256",baseline_check.get("observation_sha256"))!=self.bundle_sha or baseline_manifest!=self.manifest_sha:
                raise ValueError("baseline capture changed during comparison")
            if self.scoped_coverage is not None:
                coverage=self._scoped_evidence(manifest,candidate,owned=True,
                                               observed_pages=selected if partial else None)
                if (coverage!=self.scoped_coverage
                        or manifest["page_fingerprints"]["runtime_context"]!=self.scoped_context
                        or details["controlled_context"]
                        or details["scope"]["status"]!="presentation_only"):
                    raise ValueError("candidate scoped answer context differs")
                # _compare_renders already requires matching query_hash;
                # those digests include the complete observed independent
                # answers and count vectors, not merely row counts.
                observations=details["observations"]
                measured=sum(o.get("status")=="measured" for o in observations)
                unknown=sum(o.get("status")=="unmeasured" for o in observations)
                preserved=sum(o.get("status")=="unchanged_within_tolerance" for o in observations)
                signals={k:sum(o.get(k,0) for o in observations)
                         for k in ("cleared","reduced","new","worsened")}
                attempt["scoped_review"]={
                    **coverage,"measured_visuals":measured,"unmeasured_visuals":unknown,
                    "preserved_within_tolerance_visuals":preserved,
                    "unexplained_pages":len(result["pages_failed"]),
                    "observed_pages":result["pages_compared"],
                    "unobserved_pages":len(manifest["page_fingerprints"]["page_order"])-result["pages_compared"],
                    **signals,
                    "authority":"independent unfiltered answers and observed pixels only",
                }
                # Scoped pixel guidance does not establish analytical parity.
                observed = select_observed_candidate(
                    details["scope"], result["pages"], observations,
                    source_improved=source_improved)
                attempt["scoped_review"]["pixel_recommendation"] = observed
                action = {
                    "retain_baseline": "retain_baseline",
                    "stop_no_visible_effect": "stop_no_visible_effect",
                    "hold_candidate": "review_scoped_candidate",
                    "prefer_candidate_for_review": "review_scoped_candidate",
                }[observed["action"]]
                details["decision"]={"action":action,
                                     "reason":observed["reason"] + "; visual query and interaction parity unproven"}
                result["note"]=(
                    "Independent unfiltered answer probes match within observed scope. "
                    "Actual visual queries, live model equivalence and interaction parity remain unproven. "
                    "Page results describe observed pixel differences, not data-bound regression. "
                    f"Design next action: {action}; {observed['reason']}. No acceptance or promotion.")
            elif snapshot_subset:
                cand_snap=self._snapshot_observation(manifest,candidate,owned=True,observed_pages=selected)
                cand_ctx={k:v for k,v in manifest["page_fingerprints"]["runtime_context"].items() if k!="readiness"}
                if (cand_snap!=self.snapshot_observation or cand_ctx!=self.snapshot_context
                        or details["scope"]["status"]!="presentation_only"):
                    raise ValueError("candidate exact-snapshot context differs")
                observed=select_observed_candidate(
                    details["scope"],result["pages"],details["observations"],
                    source_improved=source_improved)
                details["decision"]={
                    "action":observed["action"],
                    "reason":observed["reason"]+"; unobserved pages not rendered (full-report equivalence unproven)",
                }
                attempt["affected_page_observation"]={
                    "observation_basis":"exact_row_snapshot_affected_pages",
                    "observed_pages":list(selected or ()),
                    "unobserved_pages":[p for p in manifest["page_fingerprints"]["page_order"]
                                        if p not in set(selected or ())],
                    "full_report_equivalence":"unproven",
                    "snapshot_sha256":cand_snap["snapshot_sha256"],
                }
                result["note"]=(
                    "Exact table-row snapshot matches on affected pages only. "
                    "Unobserved pages were not rendered; full-report equivalence, visual queries and "
                    "interaction parity remain unproven. "
                    f"Design next action: {observed['action']}; {observed['reason']}. No acceptance or promotion.")
            if targets is not None:
                from .visual.candidate import trial_target_outcomes
                outcomes=trial_target_outcomes(list(targets),details["observations"])
                attempt["target_outcomes"]=outcomes
                if details["decision"]["action"]=="prefer_candidate_for_review" and (
                        not outcomes or not all(o["improved"] for o in outcomes)):
                    details["decision"]={"action":"hold_candidate",
                                         "reason":"render-guided trial did not measurably improve its target"}
            if partial:
                attempt.update(observation=bundle.relative_to(self.out).as_posix(),
                               observation_sha256=info["observation_sha256"])
            else:
                attempt.update(bundle=bundle.relative_to(self.out).as_posix(),
                               bundle_sha256=info["bundle_sha256"])
            attempt.update(comparison=result,
                           decision=details["decision"],comparison_details=details)
            if details["decision"]["action"]=="prefer_candidate_for_review":
                if partial:
                    # Rebase atomically: the selected receipt covers exactly
                    # its own pages, re-verified before any field changes.
                    again,_,again_sha=self._checked_observation(bundle,candidate,selected,owned=True)
                    if again!=info or again_sha!=manifest_sha:
                        raise ValueError("selected observation changed before rebase")
                    self.observation_pages=selected
                    self.bundle=bundle
                    self.bundle_sha=info["observation_sha256"]
                else:
                    self.parents=ancestors
                    self.bundle=bundle
                    self.bundle_sha=info["bundle_sha256"]
                self.manifest_sha=manifest_sha
                self.report=candidate
                self.sha=sha
                self.owned=True
            return attempt
        except (OSError,ValueError,TypeError,KeyError,LookupError,RuntimeError) as exc:
            if isinstance(exc,WorkspaceDrift):
                attempt["decision"]={"action":"hold_candidate","reason":exc.reason}
                if exc.reason in ("workspace_lost","workspace_identity_changed"):
                    self.ws["state"]="lost"
            else:
                attempt["decision"]={"action":"hold_candidate","reason":"local render or evidence unavailable"}
            attempt["error"]={"type":type(exc).__name__,"detail":str(exc)}
            return attempt
