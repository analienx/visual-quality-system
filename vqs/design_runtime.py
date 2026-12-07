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
from .visual.candidate import controlled_context, select_observed_candidate, source_scope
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
        self.observation_pages=None
        self.snapshot_observation=None
        self.snapshot_context=None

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
            captured=capture(str(self.original),str(renders),scale=self.scale,
                    live_data=True,_snapshot_model=True,_design_pages=selected)
            if "design_observation" in captured:
                self.observation_pages=selected
                self.bundle=renders
            else:
                self.bundle=self.out/"baseline-bundle"
                pack(str(self.original),str(renders),str(self.bundle),"vqs-design")
        if self.observation_pages is not None:
            info,manifest,self.manifest_sha=self._checked_observation(
                self.bundle,self.original,self.observation_pages)
        else:
            info,manifest,self.manifest_sha=self._checked_bundle(self.bundle,self.original,[])
        if info["source_sha256"]!=self.original_sha:
            raise ValueError("baseline bundle stale")
        # No pointless candidate screenshots when the baseline lacks even
        # controlled table-data/default-state evidence. Raw receipt
        # consistency is not independent answer or interaction parity.
        pages=info["pages"]
        self.scoped_coverage=self._scoped_evidence(
            manifest,self.original,observed_pages=self.observation_pages)
        self.scoped_context=manifest["page_fingerprints"]["runtime_context"] if self.scoped_coverage else None
        self.snapshot_observation=(
            self._snapshot_observation(manifest,self.original,observed_pages=self.observation_pages)
            if self.scoped_coverage is None and self.observation_pages is not None else None
        )
        self.snapshot_context=(
            {k:v for k,v in manifest["page_fingerprints"]["runtime_context"].items() if k!="readiness"}
            if self.snapshot_observation is not None else None
        )
        if self.scoped_coverage is None and self.snapshot_observation is None:
            if not controlled_context(manifest,manifest,pages,set(pages),
                                      reports=(self.original,self.original),
                                      allow_fresh_measured_canvas=True):
                raise ValueError("baseline lacks controlled snapshot/default-state evidence")
            from .powerbi.snapshot import METHOD, _source_model
            att=manifest["page_fingerprints"]["data_snapshot_attestation"]
            if att["method"]!=METHOD or att["model"]!="source-model:"+_source_model(self.original)[1]:
                raise ValueError("baseline snapshot method/identity incompatible with local design; capture a new baseline")
        self.scale=manifest["desktop"]["scale"]
        self.bundle_sha=info.get("bundle_sha256",info.get("observation_sha256"))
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
            if self.observation_pages is not None:
                if set(self.observation_pages)!=set(scope["pages"]):
                    raise ValueError("affected pages differ from private baseline observation")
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
            selected=tuple(scope["pages"]) if (scoped or snapshot_subset) else None
            manifest=capture(str(candidate),str(renders),pid=pid,scale=self.scale,
                             owned_candidate=True,live_data=True,_snapshot_model=True,
                             baseline_bundle=None if (scoped or snapshot_subset) else str(self.bundle),
                             parent_bundle_dirs=[str(p) for p in self.parents] or None,
                             _design_pages=selected,
                             _design_expected_query_hash=self.scoped_context["readiness"]["query_hash"] if scoped else None,
                             **({"_design_expected_snapshot_hash":self.snapshot_observation["snapshot_sha256"]}
                                if snapshot_subset else {}))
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
            result,details=_compare_renders(self.bundle,bundle,baseline_report=self.report,
                                            candidate_report=candidate,owned_candidate=True,
                                            owned_baseline=self.owned,
                                            source_improved=source_improved,
                                            parent_bundle_dirs=ancestors,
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
                signals={k:sum(o.get(k,0) for o in observations)
                         for k in ("cleared","reduced","new","worsened")}
                attempt["scoped_review"]={
                    **coverage,"measured_visuals":measured,"unmeasured_visuals":unknown,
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
            attempt["decision"]={"action":"hold_candidate","reason":"local render or evidence unavailable"}
            attempt["error"]={"type":type(exc).__name__,"detail":str(exc)}
            return attempt
