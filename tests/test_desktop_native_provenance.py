"""Adversarial tests: only exact, schema-equivalent native Save is attestable."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import time
from pathlib import Path

import pytest

from vqs.pbir import source_digest
from vqs.powerbi.desktop_native_provenance import (
    SCHEMA,
    metadata_source,
    snapshot,
    verify,
)
from vqs.powerbi.desktop_source import assess


@pytest.fixture
def native_witness(tmp_path):
    project = tmp_path / "scratch-copy"
    report = project / "Example.Report"
    model = project / "Example.SemanticModel"
    report.mkdir(parents=True)
    model.mkdir()
    wrapper = project / "Example.pbip"
    wrapper.write_text('{"$schema":"canonical","version":"1.0"}', encoding="utf8")
    ref = report / "definition.pbir"
    ref.write_text(json.dumps({
        "$schema": "canonical", "datasetReference": {
            "byPath": {"path": "../Example.SemanticModel"}
        }
    }), encoding="utf8")
    (report / "report.json").write_text('{"visuals":[]}', encoding="utf8")
    (model / "model.tmdl").write_text("model", encoding="utf8")
    pid = 5412
    created = time.time() - 20
    started = created + 4
    for path in (wrapper, ref, report / "report.json", model / "model.tmdl"):
        os.utime(path, (created - 5, created - 5))
    before = snapshot(project)
    metadata_pre = metadata_source(project)
    for path in (wrapper, ref):
        data = json.loads(path.read_text())
        data.pop("$schema")
        path.write_text(json.dumps(data), encoding="utf8")
    os.utime(wrapper, (started + .1, started + .1))
    os.utime(ref, (started + .1, started + .1))
    after = snapshot(project)
    metadata_post = metadata_source(project)
    witness = {
        "schema": SCHEMA, "desktop_pid": pid,
        "pbip": str(wrapper.resolve()), "report": str(report.resolve()),
        "model": str(model.resolve()), "process_created": created,
        "native_save_control": {
            "method": "InvokePattern", "automation_id": "save",
            "button": "Save", "pid": pid, "window": "Example",
        }, "save_start_epoch": started, "saved_observed_epoch": started + 3,
        "unsaved_before": True, "unsaved_after": False,
        "manifest_before": before, "manifest_after": after,
        "metadata_before": metadata_pre, "metadata_after": metadata_post,
        "independent_g2_g4_g6": "blocked",
    }
    process = {
        "pid": pid, "name": "PBIDesktop.exe",
        "cmdline": ["PBIDesktop.exe", str(wrapper)], "create_time": created,
    }
    preview = {"data": {
        "state": "ready", "reports": [{
            "folder": str(report), "hostInstanceId": str(pid),
        }], "details": {"hasUnsavedChanges": False},
    }}
    return project, pid, created, witness, process, preview


@pytest.mark.parametrize("relative", [False, True])
def test_native_source_save_has_positive_and_default_negative(native_witness, monkeypatch, relative):
    project, pid, created, witness, process, preview = native_witness
    if relative:
        monkeypatch.chdir(project.parent)
        project = Path(project.name)
    assert snapshot(project) == witness["manifest_after"]
    assert metadata_source(project) == witness["metadata_after"]
    passed, reason, detail = verify(project, pid, created, witness)
    assert passed and detail["native_save_witness_verified"] is True, reason
    assert len(detail["saved_metadata_only_byte_changes"]) == 2
    default = assess(project, pid, process, preview)
    assert default["status"] == "blocked"
    assert "modified after" in default["reason"]
    native = assess(
        project, pid, process, preview, native_save_witness=witness,
    )
    assert native["status"] == "pass"
    assert native["source_provenance_method"] == "native_uia_saved_source"
    assert native["local_model_reference"] == "byPath_source_checked"


@pytest.mark.parametrize("change", [
    lambda w: w.update(desktop_pid=10),
    lambda w: w.update(model="different.SemanticModel"),
    lambda w: w.update(unsaved_before=False),
    lambda w: w.update(unsaved_after=True),
    lambda w: w.update(save_start_epoch=0),
    lambda w: w["native_save_control"].update(method="synthetic-click"),
    lambda w: w["native_save_control"].update(automation_id="other"),
    lambda w: w["manifest_before"].clear(),
    lambda w: w["manifest_after"].clear(),
    lambda w: w["metadata_before"].update({"Example.pbip": "{}"}),
])
def test_forged_native_receipt_never_attests(native_witness, change):
    project, pid, created, witness, process, preview = native_witness
    tampered = copy.deepcopy(witness)
    change(tampered)
    assert verify(project, pid, created, tampered)[0] is False
    assert assess(project, pid, process, preview,
                  native_save_witness=tampered)["status"] == "blocked"


def test_dirty_bridge_blocks_even_valid_native_save(native_witness):
    project, pid, _, witness, process, preview = native_witness
    preview["data"]["details"]["hasUnsavedChanges"] = True
    attestation = assess(project, pid, process, preview, native_save_witness=witness)
    assert attestation["status"] == "blocked"
    assert "unsaved" in attestation["reason"]


def test_source_mutation_after_saved_snapshot_is_rejected(native_witness):
    project, pid, created, witness, *_ = native_witness
    (project / "Example.SemanticModel" / "model.tmdl").write_text("tampered")
    assert not verify(project, pid, created, witness)[0]


def test_witness_must_not_hide_substantive_save_change(native_witness):
    project, pid, created, witness, *_ = native_witness
    file = project / "Example.Report" / "report.json"
    file.write_text('{"visuals":[{"modified":true}]}', encoding="utf8")
    witness["manifest_after"] = snapshot(project)
    assert not verify(project, pid, created, witness)[0]


def test_changed_metadata_semantics_rejected_even_with_updated_fingerprint(native_witness):
    project, pid, created, witness, *_ = native_witness
    wrapper = project / "Example.pbip"
    wrapper.write_text('{"version":"9000"}', encoding="utf8")
    witness["manifest_after"] = snapshot(project)
    witness["metadata_after"] = metadata_source(project)
    assert not verify(project, pid, created, witness)[0]


def test_duplicate_bridge_registry_blocks(native_witness):
    project, pid, _, witness, process, preview = native_witness
    preview["data"]["reports"].append(dict(preview["data"]["reports"][0]))
    assert assess(project, pid, process, preview,
                  native_save_witness=witness)["status"] == "blocked"


def _witness_with_visual_reserialization(native_witness):
    project, pid, created, witness, _process, _preview = native_witness
    page_visual = (project / "Example.Report" / "definition" / "pages" /
                   "p1" / "visuals" / "a1" / "visual.json")
    page_visual.parent.mkdir(parents=True)
    original = '{"visual":{"visualType":"clusteredBarChart","objects":{"dataPoint":[{"properties":{"fill":{"solid":{"color":{"expr":{"ThemeDataColor":{"ColorId":2,"Percent":0}}}}}}}]}}}'
    page_visual.write_text(original, encoding="utf8")
    os.utime(page_visual, (created - 1, created - 1))
    rel = page_visual.relative_to(project).as_posix()
    witness["manifest_before"][rel] = snapshot(project)[rel]
    page_visual.write_text(json.dumps(json.loads(original), indent=2), encoding="utf8")
    os.utime(page_visual, (created + 4.5, created + 4.5))
    witness["manifest_after"] = snapshot(project)
    witness["visual_json_before"] = {rel: original}
    return project, pid, created, witness, page_visual, rel


def test_strict_byte_hash_matched_pbir_visual_reserialization_is_valid(native_witness):
    project, pid, created, witness, _file, rel = (
        _witness_with_visual_reserialization(native_witness))
    ok, reason, detail = verify(project, pid, created, witness)
    assert ok, reason
    assert detail["saved_semantically_equivalent_visual_changes"] == [rel]
    assert len(detail["saved_metadata_only_byte_changes"]) == 2


@pytest.mark.parametrize("mutation", ["wrong_before", "changed_value", "missing_before",
                                      "duplicate_json", "nonfinite_json"])
def test_visual_semantic_changes_and_forged_presave_bytes_fail_closed(
    native_witness, mutation,
):
    project, pid, created, witness, file, rel = (
        _witness_with_visual_reserialization(native_witness))
    if mutation == "wrong_before":
        witness["visual_json_before"][rel] = '{"visual":{"visualType":"other"}}'
    elif mutation == "missing_before":
        del witness["visual_json_before"][rel]
    else:
        if mutation == "changed_value":
            doc = json.loads(file.read_text())
            doc["visual"]["objects"]["dataPoint"][0]["properties"]["fill"][
                "solid"]["color"]["expr"]["ThemeDataColor"]["ColorId"] = 7
            file.write_text(json.dumps(doc, indent=2), encoding="utf8")
        elif mutation == "duplicate_json":
            file.write_text('{"visual":{"visualType":"x"},"visual":{"visualType":"x"}}')
        else:
            file.write_text('{"visual":{"visualType":"x","bad":NaN}}')
        os.utime(file, (created + 4.5, created + 4.5))
        witness["manifest_after"] = snapshot(project)
    ok, _reason, _detail = verify(project, pid, created, witness)
    assert ok is False


def test_report_json_mutation_cannot_claim_visual_reserialization(native_witness):
    project, pid, created, witness, *_ = native_witness
    target = project / "Example.Report" / "report.json"
    original = target.read_text(encoding="utf8")
    target.write_text('{"visuals":[] }', encoding="utf8")
    os.utime(target, (created + 4.5, created + 4.5))
    witness["manifest_after"] = snapshot(project)
    witness["visual_json_before"] = {
        "Example.Report/report.json": original}
    assert verify(project, pid, created, witness)[0] is False


def test_pbism_schema_strip_is_allowed_but_semantic_change_blocks(native_witness):
    project, pid, created, witness, *_ = native_witness
    pbism = project / "Example.SemanticModel" / "definition.pbism"
    original = json.dumps({
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/semanticModel/definitionProperties/1.0.0/schema.json",
        "version": "4.2",
        "settings": {"qnaEnabled": True},
    }, indent=2) + "\n"
    pbism.write_text(original, encoding="utf8", newline="\n")
    os.utime(pbism, (created - 1, created - 1))
    rel = pbism.relative_to(project).as_posix()
    witness["manifest_before"][rel] = snapshot(project)[rel]
    witness["metadata_before"][rel] = original

    stripped = json.dumps({
        "version": "4.2",
        "settings": {"qnaEnabled": True},
    }, indent=2)
    pbism.write_text(stripped, encoding="utf8", newline="\n")
    os.utime(pbism, (created + 4.5, created + 4.5))
    witness["manifest_after"] = snapshot(project)
    witness["metadata_after"] = metadata_source(project)

    ok, reason, detail = verify(project, pid, created, witness)
    assert ok, reason
    assert rel in detail["saved_metadata_only_byte_changes"]

    # Negative control: substantive setting change in definition.pbism must fail closed.
    mutated = json.dumps({"version": "4.2", "settings": {"qnaEnabled": False}}, indent=2)
    pbism.write_text(mutated, encoding="utf8", newline="\n")
    os.utime(pbism, (created + 4.5, created + 4.5))
    witness["manifest_after"] = snapshot(project)
    witness["metadata_after"] = metadata_source(project)
    assert verify(project, pid, created, witness)[0] is False

    # Negative control (P1): boolean true -> integer 1 must fail closed.
    int_mutated = json.dumps({"version": "4.2", "settings": {"qnaEnabled": 1}}, indent=2)
    pbism.write_text(int_mutated, encoding="utf8", newline="\n")
    os.utime(pbism, (created + 4.5, created + 4.5))
    witness["manifest_after"] = snapshot(project)
    witness["metadata_after"] = metadata_source(project)
    assert verify(project, pid, created, witness)[0] is False

    # Negative control (P1): duplicate keys in definition.pbism must fail closed.
    dup_mutated = '{"version": "4.2", "settings": {"qnaEnabled": false, "qnaEnabled": true}}'
    pbism.write_text(dup_mutated, encoding="utf8", newline="\n")
    os.utime(pbism, (created + 4.5, created + 4.5))
    witness["manifest_after"] = snapshot(project)
    witness["metadata_after"] = metadata_source(project)
    assert verify(project, pid, created, witness)[0] is False


def test_legacy_v1_receipt_passes_when_pbism_is_unchanged_and_blocks_if_changed(native_witness):
    project, pid, created, witness, *_ = native_witness
    pbism = project / "Example.SemanticModel" / "definition.pbism"
    pbism_text = json.dumps({
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/semanticModel/definitionProperties/1.0.0/schema.json",
        "version": "4.2",
        "settings": {"qnaEnabled": True},
    }, indent=2) + "\n"
    pbism.write_text(pbism_text, encoding="utf8", newline="\n")
    os.utime(pbism, (created - 1, created - 1))
    rel = pbism.relative_to(project).as_posix()
    # Legacy v1 receipt includes definition.pbism in manifests but NOT in metadata_before/after.
    snap = snapshot(project)
    witness["manifest_before"][rel] = snap[rel]
    witness["manifest_after"][rel] = snap[rel]
    assert rel not in witness["metadata_before"]
    assert rel not in witness["metadata_after"]

    ok, reason, _detail = verify(project, pid, created, witness)
    assert ok, reason

    # If definition.pbism changes without being recorded in metadata_before/after, fail closed.
    pbism.write_text('{"version": "4.2", "settings": {"qnaEnabled": true}}', encoding="utf8", newline="\n")
    os.utime(pbism, (created + 4.5, created + 4.5))
    witness["manifest_after"] = snapshot(project)
    assert verify(project, pid, created, witness)[0] is False


def test_registered_resource_json_reserialization_and_negative_controls(native_witness):
    project, pid, created, witness, *_ = native_witness
    theme = (project / "Example.Report" / "StaticResources"
             / "RegisteredResources" / "Theme.json")
    theme.parent.mkdir(parents=True)
    original = '{\n  "name": "Contoso",\n  "dataColors": ["#112233"]\n}\n'
    theme.write_text(original, encoding="utf8", newline="\n")
    os.utime(theme, (created - 1, created - 1))
    rel = theme.relative_to(project).as_posix()
    witness["manifest_before"][rel] = snapshot(project)[rel]
    witness["registered_resource_json_before"] = {rel: original}

    theme.write_text(original.rstrip("\n"), encoding="utf8", newline="\n")
    os.utime(theme, (created + 4.5, created + 4.5))
    witness["manifest_after"] = snapshot(project)
    ok, reason, detail = verify(project, pid, created, witness)
    assert ok, reason
    assert detail["saved_semantically_equivalent_resource_changes"] == [rel]

    # Negative control 1: missing pre-Save bytes must fail closed.
    no_before = copy.deepcopy(witness)
    del no_before["registered_resource_json_before"]
    assert verify(project, pid, created, no_before)[0] is False

    # Negative control 2: changing a color value must fail closed.
    theme.write_text('{"name":"Contoso","dataColors":["#999999"]}', encoding="utf8", newline="\n")
    os.utime(theme, (created + 4.5, created + 4.5))
    witness["manifest_after"] = snapshot(project)
    assert verify(project, pid, created, witness)[0] is False

    # Negative control 3 (P2): changed resource keeping pre-launch mtime must fail closed.
    theme.write_text(original.rstrip("\n"), encoding="utf8", newline="\n")
    os.utime(theme, (created - 1, created - 1))
    witness["manifest_after"] = snapshot(project)
    assert verify(project, pid, created, witness)[0] is False


def test_registered_resource_out_of_range_decimal_returns_blocked(native_witness):
    project, pid, created, witness, *_ = native_witness
    rel = "Example.Report/StaticResources/RegisteredResources/Theme.json"
    theme = project / rel
    theme.parent.mkdir(parents=True)
    original = '{"number":1e9999999999999999999}\n'
    theme.write_bytes(original.encode("utf-8"))
    os.utime(theme, (created - 1, created - 1))
    witness["manifest_before"][rel] = snapshot(project)[rel]
    witness["registered_resource_json_before"] = {rel: original}

    theme.write_bytes(original.rstrip("\n").encode("utf-8"))
    saved_at = witness["save_start_epoch"] + 0.5
    os.utime(theme, (saved_at, saved_at))
    witness["manifest_after"] = snapshot(project)
    ok, reason, _ = verify(project, pid, created, witness)
    assert not ok
    assert "supported decimal range" in reason


def _witness_with_qna_visual_column_rename(native_witness):
    project, pid, created, witness, _process, _preview = native_witness
    visual = (project / "Example.Report" / "definition" / "pages"
              / "Stores_customers" / "visuals" / "customer-health" / "visual.json")
    visual.parent.mkdir(parents=True)
    visual_text = json.dumps({
        "name": "customer-health",
        "visual": {
            "visualType": "pivotTable",
            "query": {
                "queryState": {
                    "Rows": {"projections": [{
                        "field": {"Column": {
                            "Expression": {"SourceRef": {"Entity": "Dim Customer"}},
                            "Property": "Segment",
                        }},
                        "displayName": "Segment",
                    }]},
                    "Values": {"projections": [{
                        "field": {"Measure": {
                            "Expression": {"SourceRef": {"Entity": "Fact Sales"}},
                            "Property": "Reporting Year Sales",
                        }},
                        "displayName": "Sales",
                    }]},
                },
            },
        },
    }, indent=2) + "\n"
    visual.write_text(visual_text, encoding="utf8", newline="\n")
    os.utime(visual, (created - 1, created - 1))

    model_tmdl = project / "Example.SemanticModel" / "definition" / "model.tmdl"
    model_tmdl.parent.mkdir(parents=True)
    model_before_text = "model Model\n\tculture: en-US\n\nref table 'Fact Sales'\n\n"
    model_tmdl.write_text(model_before_text, encoding="utf8", newline="\n")
    os.utime(model_tmdl, (created - 1, created - 1))

    pbism = project / "Example.SemanticModel" / "definition.pbism"
    pbism_before_text = json.dumps({
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/semanticModel/definitionProperties/1.0.0/schema.json",
        "version": "4.2",
        "settings": {"qnaEnabled": True},
    }, indent=2) + "\n"
    pbism.write_text(pbism_before_text, encoding="utf8", newline="\n")
    os.utime(pbism, (created - 1, created - 1))

    vis_rel = visual.relative_to(project).as_posix()
    model_rel = model_tmdl.relative_to(project).as_posix()
    pbism_rel = pbism.relative_to(project).as_posix()
    snap_pre = snapshot(project)
    witness["manifest_before"][vis_rel] = snap_pre[vis_rel]
    witness["manifest_before"][model_rel] = snap_pre[model_rel]
    witness["manifest_before"][pbism_rel] = snap_pre[pbism_rel]
    witness["metadata_before"][pbism_rel] = pbism_before_text
    witness["visual_json_before"] = {vis_rel: visual_text}
    witness["model_tmdl_before"] = {model_rel: model_before_text}

    pbism.write_text(json.dumps({
        "version": "4.2",
        "settings": {"qnaEnabled": True},
    }, indent=2), encoding="utf8", newline="\n")
    os.utime(pbism, (created + 4.5, created + 4.5))
    witness["metadata_after"] = metadata_source(project)

    culture_path = (project / "Example.SemanticModel" / "definition"
                    / "cultures" / "en-US.tmdl")
    culture_path.parent.mkdir(parents=True)
    ling_json = json.dumps({
        "Version": "2.0.0",
        "Language": "en-US",
        "Entities": {
            "dim_customer.segment": {
                "Definition": {"Binding": {
                    "ConceptualEntity": "Dim Customer",
                    "ConceptualProperty": "Segment",
                }},
                "State": "Generated",
                "Terms": [{"Segment": {
                    "State": "Suggested",
                    "Source": {"Type": "External", "Agent": "PowerBI.VisualColumnRename"},
                    "Weight": 0.9,
                }}],
            },
            "fact_sales.reporting_year_sales": {
                "Definition": {"Binding": {
                    "ConceptualEntity": "Fact Sales",
                    "ConceptualProperty": "Reporting Year Sales",
                }},
                "State": "Generated",
                "Terms": [{"Sales": {
                    "State": "Suggested",
                    "Source": {"Type": "External", "Agent": "PowerBI.VisualColumnRename"},
                    "Weight": 0.9,
                }}],
            },
        },
    }, indent=2)
    indented = "\n".join("\t\t\t" + line for line in ling_json.splitlines())
    culture_text = f"cultureInfo en-US\n\n\tlinguisticMetadata =\n{indented}\n\t\tcontentType: json\n\n"
    culture_path.write_text(culture_text, encoding="utf8", newline="\n")
    os.utime(culture_path, (created + 4.5, created + 4.5))

    model_tmdl.write_text(model_before_text + "ref cultureInfo en-US\n\n", encoding="utf8", newline="\n")
    os.utime(model_tmdl, (created + 4.5, created + 4.5))
    witness["manifest_after"] = snapshot(project)
    return project, pid, created, witness, culture_path, model_tmdl


def test_qna_visual_column_rename_culture_addition_is_verified(native_witness):
    project, pid, created, witness, culture_path, model_tmdl = (
        _witness_with_qna_visual_column_rename(native_witness)
    )
    ok, reason, detail = verify(project, pid, created, witness)
    assert ok, reason
    assert detail["verified_report_source_sha256"] == source_digest(project / "Example.Report")
    assert detail["saved_qna_visual_column_rename_cultures"] == [
        culture_path.relative_to(project).as_posix()
    ]
    assert detail["saved_qna_model_culture_ref_updates"] == [
        model_tmdl.relative_to(project).as_posix()
    ]


@pytest.mark.parametrize("tamper", [
    "unmatched_display_name",
    "wrong_agent",
    "non_generated_state",
    "extra_model_line",
    "altered_existing_model_line",
    "extra_non_culture_file",
    "missing_model_before",
    "stale_culture_mtime",
    "qna_disabled",
    "qna_int_one",
    "zero_model_ref_update",
])
def test_qna_culture_negative_controls_fail_closed(native_witness, tamper):
    project, pid, created, witness, culture_path, model_tmdl = (
        _witness_with_qna_visual_column_rename(native_witness)
    )
    if tamper == "unmatched_display_name":
        culture_path.write_text(
            culture_path.read_text(encoding="utf8").replace('"Sales":', '"Revenue":'),
            encoding="utf8",
            newline="\n",
        )
        os.utime(culture_path, (created + 4.5, created + 4.5))
    elif tamper == "wrong_agent":
        culture_path.write_text(
            culture_path.read_text(encoding="utf8").replace(
                "PowerBI.VisualColumnRename", "ManualEdit",
            ),
            encoding="utf8",
            newline="\n",
        )
        os.utime(culture_path, (created + 4.5, created + 4.5))
    elif tamper == "non_generated_state":
        culture_path.write_text(
            culture_path.read_text(encoding="utf8").replace('"Generated"', '"Approved"'),
            encoding="utf8",
            newline="\n",
        )
        os.utime(culture_path, (created + 4.5, created + 4.5))
    elif tamper == "extra_model_line":
        model_tmdl.write_text(
            model_tmdl.read_text(encoding="utf8") + "ref table 'Injected'\n",
            encoding="utf8",
            newline="\n",
        )
        os.utime(model_tmdl, (created + 4.5, created + 4.5))
    elif tamper == "altered_existing_model_line":
        model_tmdl.write_text(
            model_tmdl.read_text(encoding="utf8").replace("Fact Sales", "Fact Other"),
            encoding="utf8",
            newline="\n",
        )
        os.utime(model_tmdl, (created + 4.5, created + 4.5))
    elif tamper == "extra_non_culture_file":
        evil = project / "Example.SemanticModel" / "definition" / "tables" / "Evil.tmdl"
        evil.parent.mkdir(parents=True)
        evil.write_text("table Evil\n", encoding="utf8", newline="\n")
        os.utime(evil, (created + 4.5, created + 4.5))
    elif tamper == "missing_model_before":
        witness["model_tmdl_before"] = {}
    elif tamper == "stale_culture_mtime":
        os.utime(culture_path, (created - 50, created - 50))
    elif tamper in ("qna_disabled", "qna_int_one"):
        pbism = project / "Example.SemanticModel" / "definition.pbism"
        pbism_rel = pbism.relative_to(project).as_posix()
        val = False if tamper == "qna_disabled" else 1
        pbism_before = json.dumps({"$schema": "canonical", "version": "4.2", "settings": {"qnaEnabled": val}})
        pbism_after = json.dumps({"version": "4.2", "settings": {"qnaEnabled": val}})
        pbism.write_text(pbism_before, encoding="utf8", newline="\n")
        os.utime(pbism, (created - 1, created - 1))
        witness["manifest_before"][pbism_rel] = snapshot(project)[pbism_rel]
        witness["metadata_before"][pbism_rel] = pbism_before
        pbism.write_text(pbism_after, encoding="utf8", newline="\n")
        os.utime(pbism, (created + 4.5, created + 4.5))
        witness["metadata_after"] = metadata_source(project)
    elif tamper == "zero_model_ref_update":
        model_rel = model_tmdl.relative_to(project).as_posix()
        model_tmdl.write_text(witness["model_tmdl_before"][model_rel], encoding="utf8", newline="\n")
        os.utime(model_tmdl, (created - 1, created - 1))
    witness["manifest_after"] = snapshot(project)
    assert verify(project, pid, created, witness)[0] is False


@pytest.mark.parametrize("malformed_visual", [
    '{"visual": null}',
    '{"visual": {"query": null}}',
    '{"visual": {"query": {"queryState": []}}}',
])
def test_malformed_presave_visual_blocks_without_crashing(native_witness, malformed_visual):
    project, pid, created, witness, _culture_path, _model_tmdl = (
        _witness_with_qna_visual_column_rename(native_witness)
    )
    bad = (project / "Example.Report" / "definition" / "pages"
           / "Stores_customers" / "visuals" / "bad-vis" / "visual.json")
    bad.parent.mkdir(parents=True)
    bad.write_text(malformed_visual, encoding="utf8", newline="\n")
    os.utime(bad, (created - 1, created - 1))
    rel = bad.relative_to(project).as_posix()
    snap = snapshot(project)
    witness["manifest_before"][rel] = snap[rel]
    witness["manifest_after"][rel] = snap[rel]
    witness["visual_json_before"][rel] = malformed_visual
    ok, reason, detail = verify(project, pid, created, witness)
    assert ok is False
    assert detail == {}
    assert reason


def test_windows_save_uia_script_resolves_unique_pid_window_by_title():
    from pathlib import Path
    script = (
        Path(__file__).resolve().parents[1]
        / "scripts" / "windows" / "desktop_native_save_uia.ps1"
    ).read_text(encoding="utf8")
    assert "ProcessIdProperty" in script
    assert "RootElement.FindAll" in script
    assert "$titled.Count -ne 1" in script
    assert "MainWindowHandle" not in script


def test_verify_validates_exact_fingerprinted_bytes_without_second_disk_read(
    native_witness, monkeypatch,
):
    from vqs.powerbi import desktop_native_provenance as mod

    project, pid, created, witness, *_ = native_witness
    theme = (project / "Example.Report" / "StaticResources"
             / "RegisteredResources" / "Theme.json")
    theme.parent.mkdir(parents=True)
    original = '{\n  "name": "Contoso",\n  "dataColors": ["#112233"]\n}\n'
    theme.write_text(original, encoding="utf8", newline="\n")
    os.utime(theme, (created - 1, created - 1))
    rel = theme.relative_to(project).as_posix()
    witness["manifest_before"][rel] = snapshot(project)[rel]
    witness["registered_resource_json_before"] = {rel: original}

    # Write a SUBSTANTIVELY DIFFERENT theme whose hash is recorded in manifest_after.
    tampered = '{"name":"Contoso","dataColors":["#999999"]}'
    theme.write_text(tampered, encoding="utf8", newline="\n")
    os.utime(theme, (created + 4.5, created + 4.5))
    witness["manifest_after"] = snapshot(project)

    # Simulate a TOCTOU race: right after _snapshot_project reads the tampered
    # bytes, swap the file on disk back to semantically identical bytes. Under
    # single-read verification, verify() MUST still inspect the hashed tampered
    # bytes and block (not re-read the swapped file on disk).
    real_snap = mod._snapshot_project

    def racing_snapshot(proj, **kwargs):
        result = real_snap(proj, **kwargs)
        theme.write_text(original.rstrip("\n"), encoding="utf8", newline="\n")
        os.utime(theme, (created + 4.5, created + 4.5))
        return result

    monkeypatch.setattr(mod, "_snapshot_project", racing_snapshot)
    ok, _reason, _detail = verify(project, pid, created, witness)
    assert ok is False


def test_definition_pbir_is_read_once_binding_model_and_manifest(
    native_witness, monkeypatch,
):
    """P1: switching definition.pbir byPath after the first read cannot split model vs manifest."""
    from pathlib import Path

    from vqs.powerbi import desktop_native_provenance as mod

    project, pid, created, witness, *_ = native_witness
    other_model = project / "Other.SemanticModel"
    other_model.mkdir()
    (other_model / "model.tmdl").write_text("other model", encoding="utf8", newline="\n")
    os.utime(other_model / "model.tmdl", (created - 5, created - 5))

    pbir = project / "Example.Report" / "definition.pbir"
    real_open = Path.open
    pbir_reads = 0

    def tracking_open(self, *args, **kwargs):
        nonlocal pbir_reads
        if self.resolve() == pbir.resolve():
            pbir_reads += 1
        return real_open(self, *args, **kwargs)

    # local_semantic_model must not be called during verify() (would be a second read).
    def forbid_second_lookup(*_args, **_kwargs):
        raise AssertionError("verify() must resolve model from the fingerprinted PBIR bytes")

    monkeypatch.setattr(mod, "local_semantic_model", forbid_second_lookup)
    monkeypatch.setattr(Path, "open", tracking_open)
    ok, reason, _detail = verify(project, pid, created, witness)
    assert ok, reason
    # 1 initial read to resolve model + 1 end-of-scan drift check (zero local_semantic_model calls).
    assert pbir_reads == 2


@pytest.mark.parametrize("field,bad_value", [
    ("saved_observed_epoch", float("inf")),
    ("saved_observed_epoch", json.loads("1e309")),
    ("saved_observed_epoch", 1e100),
    ("saved_observed_epoch", "future_60s"),
    ("saved_observed_epoch", float("nan")),
    ("saved_observed_epoch", 10**400),
    ("save_start_epoch", float("-inf")),
    ("save_start_epoch", 10**400),
    ("process_created", float("inf")),
    ("process_created", 10**400),
])
def test_nonfinite_or_overflowing_timestamps_block_without_crashing(
    native_witness, field, bad_value,
):
    project, pid, created, witness, *_ = native_witness
    tampered = copy.deepcopy(witness)
    tampered[field] = time.time() + 60 if bad_value == "future_60s" else bad_value
    ok, reason, detail = verify(project, pid, created, tampered)
    assert ok is False
    assert detail == {}
    assert reason


def test_finite_future_saved_observed_epoch_cannot_admit_post_save_rewrite(native_witness):
    project, pid, created, witness, *_ = native_witness
    theme = (project / "Example.Report" / "StaticResources"
             / "RegisteredResources" / "Theme.json")
    theme.parent.mkdir(parents=True)
    original = '{\n  "name": "Contoso"\n}\n'
    theme.write_text(original, encoding="utf8", newline="\n")
    os.utime(theme, (created - 5, created - 5))
    rel = theme.relative_to(project).as_posix()
    witness["manifest_before"][rel] = snapshot(project)[rel]
    witness["registered_resource_json_before"] = {rel: original}

    # Rewrite well after the witnessed Save ended; try stretching saved_observed_epoch to 1e100.
    theme.write_text(original.rstrip("\n"), encoding="utf8", newline="\n")
    os.utime(theme, (witness["saved_observed_epoch"] + 20, witness["saved_observed_epoch"] + 20))
    witness["manifest_after"] = snapshot(project)
    assert verify(project, pid, created, witness)[0] is False
    witness["saved_observed_epoch"] = 1e100
    assert verify(project, pid, created, witness)[0] is False


def test_overflowing_created_argument_blocks_without_crashing(native_witness):
    project, pid, _created, witness, *_ = native_witness
    ok, reason, detail = verify(project, pid, 10**400, witness)
    assert ok is False
    assert detail == {}
    assert reason


def test_valid_pbir_visual_group_is_accepted_in_qna_fixture_and_malformed_group_blocks(
    native_witness,
):
    project, pid, created, witness, _culture_path, _model_tmdl = (
        _witness_with_qna_visual_column_rename(native_witness)
    )
    group_path = (project / "Example.Report" / "definition" / "pages"
                  / "Stores_customers" / "visuals" / "group-header" / "visual.json")
    group_path.parent.mkdir(parents=True)
    rel = group_path.relative_to(project).as_posix()

    for valid_mode in ("ScaleMode", "ScrollMode"):
        group_text = json.dumps({
            "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/visualContainer/2.9.0/schema.json",
            "name": "group-header",
            "position": {"x": 16, "y": 16, "width": 600, "height": 80, "z": 0, "tabOrder": 0},
            "visualGroup": {"displayName": "KPI header", "groupMode": valid_mode},
        }, indent=2) + "\n"
        group_path.write_text(group_text, encoding="utf8", newline="\n")
        os.utime(group_path, (created - 5, created - 5))
        snap = snapshot(project)
        witness["manifest_before"][rel] = snap[rel]
        witness["manifest_after"][rel] = snap[rel]
        witness["visual_json_before"][rel] = group_text
        ok, reason, _detail = verify(project, pid, created, witness)
        assert ok, f"valid groupMode={valid_mode} should pass: {reason}"

    # Malformed visualGroup (null, missing displayName, missing groupMode, Unknown groupMode,
    # or coexisting with visual) must block.
    for bad_group in (
        '{"name": "group-header", "visualGroup": null}',
        '{"name": "group-header", "visualGroup": {}}',
        '{"name": "group-header", "visualGroup": {"displayName": "KPI header"}}',
        '{"name": "group-header", "visualGroup": {"displayName": "KPI header", "groupMode": "Unknown"}}',
        '{"name": "group-header", "visual": {}, "visualGroup": {"displayName": "G", "groupMode": "ScaleMode"}}',
    ):
        group_path.write_text(bad_group, encoding="utf8", newline="\n")
        os.utime(group_path, (created - 5, created - 5))
        snap = snapshot(project)
        witness["manifest_before"][rel] = snap[rel]
        witness["manifest_after"][rel] = snap[rel]
        witness["visual_json_before"][rel] = bad_group
        assert verify(project, pid, created, witness)[0] is False


def test_snapshot_and_verify_keep_memory_bounded_with_large_unchanged_resources(native_witness):
    """P2: eight 4 MiB unchanged resources must not retain 32 MiB in memory."""
    import tracemalloc

    project, pid, created, witness, *_ = native_witness
    res_dir = project / "Example.Report" / "StaticResources" / "RegisteredResources"
    res_dir.mkdir(parents=True)
    payload = b'{"name":"Big","pad":"' + (b"x" * (4 * 1024 * 1024 - 24)) + b'"}\n'
    for idx in range(8):
        asset = res_dir / f"asset_{idx}.json"
        asset.write_bytes(payload)
        os.utime(asset, (created - 5, created - 5))

    tracemalloc.start()
    try:
        tracemalloc.reset_peak()
        snap = snapshot(project)
        _, snap_peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert snap_peak < 2 * 1024 * 1024, f"snapshot() retained too much memory: {snap_peak}"

    for idx in range(8):
        rel = f"Example.Report/StaticResources/RegisteredResources/asset_{idx}.json"
        witness["manifest_before"][rel] = snap[rel]
        witness["manifest_after"][rel] = snap[rel]

    tracemalloc.start()
    try:
        tracemalloc.reset_peak()
        ok, reason, _detail = verify(project, pid, created, witness)
        _, verify_peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert ok, reason
    # Unchanged 4 MiB resources must be discarded after hashing, not accumulated across all 8 files.
    assert verify_peak < 10 * 1024 * 1024, f"verify() retained too much memory: {verify_peak}"


def test_changed_large_resources_verify_inline_without_accumulating_memory(native_witness):
    """P3: eight 4 MiB formatting-changed JSON resources must not accumulate 32+ MiB in verify()."""
    import tracemalloc

    project, pid, created, witness, *_ = native_witness
    res_dir = project / "Example.Report" / "StaticResources" / "RegisteredResources"
    res_dir.mkdir(parents=True)
    base_payload = '{"name":"Big","pad":"' + ("x" * (4 * 1024 * 1024 - 26)) + '"}\n'
    changed_payload = base_payload.rstrip("\n")
    witness["registered_resource_json_before"] = {}
    for idx in range(8):
        asset = res_dir / f"changed_{idx}.json"
        asset.write_text(base_payload, encoding="utf8", newline="\n")
        os.utime(asset, (created - 5, created - 5))
    snap_before = snapshot(project)
    for idx in range(8):
        rel = f"Example.Report/StaticResources/RegisteredResources/changed_{idx}.json"
        witness["manifest_before"][rel] = snap_before[rel]
        witness["registered_resource_json_before"][rel] = base_payload
        asset = res_dir / f"changed_{idx}.json"
        asset.write_text(changed_payload, encoding="utf8", newline="\n")
        os.utime(asset, (created + 4.5, created + 4.5))
    witness["manifest_after"] = snapshot(project)

    tracemalloc.start()
    try:
        tracemalloc.reset_peak()
        ok, reason, detail = verify(project, pid, created, witness)
        _, verify_peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert ok, reason
    assert len(detail["saved_semantically_equivalent_resource_changes"]) == 8
    # Inline verification releases each payload before reading the next file.
    assert verify_peak < 24 * 1024 * 1024, f"verify() accumulated changed payloads: {verify_peak}"


def test_save_producer_blocks_ntfs_junction_or_reparse_escape(tmp_path, monkeypatch):
    """P1: a Windows NTFS junction from scratch .Report outside disposable_root must block Save."""
    import subprocess

    from vqs.powerbi import desktop_native_save as save_mod

    disposable = tmp_path / "disposable"
    outside = tmp_path / "outside-target"
    project = disposable / "copy"
    model = project / "Example.SemanticModel"
    outside.mkdir(parents=True)
    model.mkdir(parents=True)
    (project / "Example.pbip").write_text('{"version":"1.0"}', encoding="utf8")
    (outside / "definition.pbir").write_text(json.dumps({
        "datasetReference": {"byPath": {"path": "../Example.SemanticModel"}},
    }), encoding="utf8")
    (model / "model.tmdl").write_text("model\n", encoding="utf8")

    report = project / "Example.Report"
    if os.name == "nt":
        proc = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(report), str(outside)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
        )
        assert proc.returncode == 0, proc.stderr
    else:
        report.symlink_to(outside, target_is_directory=True)

    invoked = False

    def forbid_invoke(*_args):
        nonlocal invoked
        invoked = True
        raise AssertionError("Save must never be invoked when .Report is a junction/symlink")

    monkeypatch.setattr(save_mod, "_os_process", lambda *_args: time.time() - 20)
    with pytest.raises(ValueError, match="symlink|junction|escapes|outside"):
        save_mod.save_and_witness(
            project, 5412, disposable_root=disposable,
            invoke=forbid_invoke, bridge=lambda *_args: True,
        )
    assert invoked is False


def test_mid_scan_pbir_switch_and_attestation_cli_bind_verified_model(
    native_witness, tmp_path, monkeypatch,
):
    """P1: mid-scan definition.pbir switch blocks, and attestation CLI emits verified digests."""
    from scripts import desktop_source_attestation as cli_mod
    from vqs.powerbi import desktop_native_provenance as prov_mod

    project, pid, created, witness, process, preview = native_witness
    second_model = project / "Second.SemanticModel"
    second_model.mkdir()
    (second_model / "model.tmdl").write_text("SECOND MODEL CONTENT", encoding="utf8", newline="\n")
    os.utime(second_model / "model.tmdl", (created - 5, created - 5))

    # 1. Mid-scan definition.pbir switch during inventory scan must fail closed.
    pbir = project / "Example.Report" / "definition.pbir"
    original_pbir = pbir.read_bytes()
    original_stat = pbir.stat()
    real_walk = prov_mod._walk_safe_files
    switched = False

    def switch_during_walk(root, *args, **kwargs):
        nonlocal switched
        result = real_walk(root, *args, **kwargs)
        if not switched and root.name.endswith(".SemanticModel"):
            switched = True
            pbir.write_text(json.dumps({
                "datasetReference": {"byPath": {"path": "../Second.SemanticModel"}},
            }), encoding="utf8", newline="\n")
            os.utime(pbir, (created + 5, created + 5))
        return result

    monkeypatch.setattr(prov_mod, "_walk_safe_files", switch_during_walk)
    ok, reason, _detail = verify(project, pid, created, witness)
    assert ok is False
    assert "drifted" in reason

    # Restore exact definition.pbir and verify attestation CLI uses verified digests from collect(),
    # never re-hashing a switched second model from disk after collect() returns.
    monkeypatch.undo()
    pbir.write_bytes(original_pbir)
    os.utime(pbir, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))

    witness_file = tmp_path / "witness.json"
    witness_file.write_text(json.dumps(witness), encoding="utf8")
    out_file = tmp_path / "attest.json"

    def collect_then_switch(proj, dpid, *, native_save_witness=None):
        res = assess(proj, dpid, process, preview, native_save_witness=native_save_witness)
        pbir.write_text(json.dumps({
            "datasetReference": {"byPath": {"path": "../Second.SemanticModel"}},
        }), encoding="utf8", newline="\n")
        return res

    monkeypatch.setattr(cli_mod, "collect", collect_then_switch)
    rc = cli_mod.main([
        str(project), "--desktop-pid", str(pid),
        "--native-save-witness", str(witness_file),
        "--output", str(out_file),
    ])
    assert rc == 0
    emitted = json.loads(out_file.read_text(encoding="utf8"))
    # Compute expected digest of Example.SemanticModel ("model") — NOT Second.SemanticModel!
    h = hashlib.sha256()
    rel_b = b"model.tmdl"
    data_b = b"model"
    h.update(len(rel_b).to_bytes(4, "big"))
    h.update(rel_b)
    h.update(len(data_b).to_bytes(8, "big"))
    h.update(data_b)
    assert emitted["model_source_sha256"] == h.hexdigest()


def test_malformed_receipt_rows_and_array_witness_fail_closed_without_crashing(native_witness):
    """P2: wrong pre-Save size, float post-Save size, and JSON array witness must block cleanly."""
    project, pid, created, witness, process, preview = native_witness

    # 1. JSON array witness through assess() and verify() must block, never AttributeError.
    assert verify(project, pid, created, [])[0] is False  # type: ignore[arg-type]
    res = assess(project, pid, process, preview, native_save_witness=[])  # type: ignore[arg-type]
    assert res["status"] == "blocked"

    # 2. Incorrect pre-Save size on an unchanged file must block.
    bad_before = copy.deepcopy(witness)
    bad_before["manifest_before"]["Example.SemanticModel/model.tmdl"]["size"] = 999
    assert verify(project, pid, created, bad_before)[0] is False

    # 3. Float-valued post-Save size (e.g. 5.0 == 5 in Python) must block.
    bad_after = copy.deepcopy(witness)
    bad_after["manifest_after"]["Example.SemanticModel/model.tmdl"]["size"] = 5.0
    assert verify(project, pid, created, bad_after)[0] is False


def test_nested_registered_resource_path_matches_producer_and_verifier(native_witness):
    """P2: nested RegisteredResources JSON passes both producer predicate and verifier."""
    from vqs.powerbi.desktop_native_provenance import is_registered_resource_json

    project, pid, created, witness, *_ = native_witness
    nested = (project / "Example.Report" / "StaticResources"
              / "RegisteredResources" / "sub" / "nested.json")
    nested.parent.mkdir(parents=True)
    text = '{"name":"Nested"}\n'
    nested.write_text(text, encoding="utf8", newline="\n")
    os.utime(nested, (created - 5, created - 5))
    rel = nested.relative_to(project).as_posix()
    assert is_registered_resource_json(rel) is True
    snap = snapshot(project)
    witness["manifest_before"][rel] = snap[rel]
    witness["manifest_after"][rel] = snap[rel]
    witness["registered_resource_json_before"] = {rel: text}
    ok, reason, _detail = verify(project, pid, created, witness)
    assert ok, reason


def test_save_producer_enforces_shared_save_duration_deadline(tmp_path, monkeypatch):
    """P2: slow Bridge polls exceeding MAX_SAVE_DURATION_SECONDS must fail in save_and_witness."""
    from vqs.powerbi import desktop_native_provenance as prov_mod
    from vqs.powerbi import desktop_native_save as save_mod

    disposable = tmp_path / "disposable"
    project = disposable / "copy"
    report = project / "Example.Report"
    model = project / "Example.SemanticModel"
    report.mkdir(parents=True)
    model.mkdir()
    wrapper = project / "Example.pbip"
    wrapper.write_text('{"$schema":"canonical","version":"1.0"}', encoding="utf8")
    (report / "definition.pbir").write_text(json.dumps({
        "$schema": "canonical",
        "datasetReference": {"byPath": {"path": "../Example.SemanticModel"}},
    }), encoding="utf8")
    (model / "model.tmdl").write_text("model\n", encoding="utf8")

    fake_now = 1_700_000_000.0
    for p in (wrapper, report / "definition.pbir", model / "model.tmdl"):
        os.utime(p, (fake_now - 30, fake_now - 30))

    monkeypatch.setattr(save_mod, "_os_process", lambda *_args: fake_now - 10)
    monkeypatch.setattr(save_mod.time, "sleep", lambda _s: None)
    monkeypatch.setattr(save_mod.time, "time", lambda: fake_now)

    calls = 0

    def slow_bridge(_proj, _pid):
        nonlocal calls, fake_now
        calls += 1
        if calls == 1:
            return True  # Initial dirty check before Save.
        fake_now += prov_mod.MAX_SAVE_DURATION_SECONDS + 44.0
        return False

    def fake_invoke(pid, _w, _d):
        return {
            "schema": "vqs.native-desktop-save-ui-control/1",
            "method": "InvokePattern", "automation_id": "save",
            "button": "Save", "pid": pid, "window": "Example",
            "action_epoch": fake_now,
        }

    with pytest.raises(ValueError, match="maximum bounded duration"):
        save_mod.save_and_witness(
            project, 5412, disposable_root=disposable,
            invoke=fake_invoke, bridge=slow_bridge,
        )


def test_visual_group_rejects_unknown_property_and_array_objects_but_accepts_valid_objects(
    native_witness,
):
    """P2: VisualGroupConfig enforces additionalProperties: false and object-valued objects."""
    project, pid, created, witness, _culture_path, _model_tmdl = (
        _witness_with_qna_visual_column_rename(native_witness)
    )
    group_path = (project / "Example.Report" / "definition" / "pages"
                  / "Stores_customers" / "visuals" / "group-strict" / "visual.json")
    group_path.parent.mkdir(parents=True)
    rel = group_path.relative_to(project).as_posix()

    valid_with_objects = json.dumps({
        "name": "group-strict",
        "visualGroup": {
            "displayName": "KPI header",
            "groupMode": "ScaleMode",
            "objects": {"background": [{"properties": {}}]},
        },
    }, indent=2) + "\n"
    group_path.write_text(valid_with_objects, encoding="utf8", newline="\n")
    os.utime(group_path, (created - 5, created - 5))
    snap = snapshot(project)
    witness["manifest_before"][rel] = snap[rel]
    witness["manifest_after"][rel] = snap[rel]
    witness["visual_json_before"][rel] = valid_with_objects
    ok, reason, _detail = verify(project, pid, created, witness)
    assert ok, reason

    for bad_group in (
        json.dumps({"name": "group-strict", "visualGroup": {
            "displayName": "G", "groupMode": "ScaleMode", "unexpectedProp": True,
        }}),
        json.dumps({"name": "group-strict", "visualGroup": {
            "displayName": "G", "groupMode": "ScaleMode", "objects": [],
        }}),
    ):
        group_path.write_text(bad_group, encoding="utf8", newline="\n")
        os.utime(group_path, (created - 5, created - 5))
        snap = snapshot(project)
        witness["manifest_before"][rel] = snap[rel]
        witness["manifest_after"][rel] = snap[rel]
        witness["visual_json_before"][rel] = bad_group
        assert verify(project, pid, created, witness)[0] is False


def test_tmdl_append_rejects_vertical_tab_and_duplicate_culture_ref(native_witness):
    """P2: replacing newline with vertical tab or appending an already-declared culture fails."""
    project, pid, created, witness, _culture_path, model_tmdl = (
        _witness_with_qna_visual_column_rename(native_witness)
    )
    model_rel = model_tmdl.relative_to(project).as_posix()
    orig_model = witness["model_tmdl_before"][model_rel]

    # 1. Replace an existing newline with a vertical tab (\x0b).
    vtab_after = orig_model.replace("\n", "\x0b", 1) + "ref cultureInfo en-US\n"
    model_tmdl.write_text(vtab_after, encoding="utf8", newline="\n")
    os.utime(model_tmdl, (created + 4.5, created + 4.5))
    witness["manifest_after"] = snapshot(project)
    assert verify(project, pid, created, witness)[0] is False

    # 2. Appending ref cultureInfo en-US twice fails.
    dup_append = orig_model + "ref cultureInfo en-US\nref cultureInfo en-US\n"
    model_tmdl.write_text(dup_append, encoding="utf8", newline="\n")
    os.utime(model_tmdl, (created + 4.5, created + 4.5))
    witness["manifest_after"] = snapshot(project)
    assert verify(project, pid, created, witness)[0] is False

    # 3. Pre-existing ref cultureInfo en-US in before model.tmdl + appended duplicate fails.
    pre_with_ref = orig_model + "ref cultureInfo en-US\n"
    model_tmdl.write_text(pre_with_ref, encoding="utf8", newline="\n")
    os.utime(model_tmdl, (created - 5, created - 5))
    witness["manifest_before"][model_rel] = snapshot(project)[model_rel]
    witness["model_tmdl_before"][model_rel] = pre_with_ref
    model_tmdl.write_text(pre_with_ref + "ref cultureInfo en-US\n", encoding="utf8", newline="\n")
    os.utime(model_tmdl, (created + 4.5, created + 4.5))
    witness["manifest_after"] = snapshot(project)
    assert verify(project, pid, created, witness)[0] is False


def test_schema_replacement_and_decimal_precision_changes_fail_closed(native_witness):
    """P2: replacing $schema URL and distinct decimals colliding in float64 must block."""
    project, pid, created, witness, *_ = native_witness

    # 1. Replacing $schema value in definition.pbism must fail closed.
    pbism = project / "Example.SemanticModel" / "definition.pbism"
    pbism_before = json.dumps({
        "$schema": "https://developer.microsoft.com/original/schema.json",
        "version": "4.2", "settings": {"qnaEnabled": True},
    })
    pbism.write_text(pbism_before, encoding="utf8", newline="\n")
    os.utime(pbism, (created - 5, created - 5))
    pbism_rel = pbism.relative_to(project).as_posix()
    witness["manifest_before"][pbism_rel] = snapshot(project)[pbism_rel]
    witness["metadata_before"][pbism_rel] = pbism_before

    pbism_replaced = json.dumps({
        "$schema": "https://attacker.example/other/schema.json",
        "version": "4.2", "settings": {"qnaEnabled": True},
    })
    pbism.write_text(pbism_replaced, encoding="utf8", newline="\n")
    os.utime(pbism, (created + 4.5, created + 4.5))
    witness["manifest_after"] = snapshot(project)
    witness["metadata_after"] = metadata_source(project)
    assert verify(project, pid, created, witness)[0] is False

    # Restore valid stripped definition.pbism, then test float64-colliding decimals in resource.
    pbism.write_text(json.dumps({"version": "4.2", "settings": {"qnaEnabled": True}}),
                     encoding="utf8", newline="\n")
    os.utime(pbism, (created + 4.5, created + 4.5))
    witness["metadata_after"] = metadata_source(project)

    theme = (project / "Example.Report" / "StaticResources"
             / "RegisteredResources" / "Precision.json")
    theme.parent.mkdir(parents=True)
    before_text = '{"ratio": 0.1}\n'
    assert float("0.1") == float("0.10000000000000000555")
    theme.write_text(before_text, encoding="utf8", newline="\n")
    os.utime(theme, (created - 5, created - 5))
    rel = theme.relative_to(project).as_posix()
    witness["manifest_before"][rel] = snapshot(project)[rel]
    witness["registered_resource_json_before"] = {rel: before_text}

    for distinct_after in (
        '{"ratio": 0.10000000000000000555}\n',
        '{"ratio": 0.10000000000000000000000000000000001}\n',
    ):
        theme.write_text(distinct_after, encoding="utf8", newline="\n")
        os.utime(theme, (created + 4.5, created + 4.5))
        witness["manifest_after"] = snapshot(project)
        assert verify(project, pid, created, witness)[0] is False

    # Trailing-zero formatting difference for the exact same decimal value still passes.
    theme.write_text('{"ratio": 0.10}\n', encoding="utf8", newline="\n")
    os.utime(theme, (created + 4.5, created + 4.5))
    witness["manifest_after"] = snapshot(project)
    ok, reason, _detail = verify(project, pid, created, witness)
    assert ok, reason


@pytest.mark.parametrize("old_frag,new_frag", [
    ('"Version": "2.0.0"', '"Version": [2, 0]'),
    ('"Version": "2.0.0"', '"Version": 2'),
    ('"Weight": 0.9', '"Weight": {"bad": 1}'),
    ('"Weight": 0.9', '"Weight": true'),
    ('"Weight": 0.9', '"Weight": 2.5'),
])
def test_malformed_qna_version_or_weight_types_fail_closed(
    native_witness, old_frag, new_frag,
):
    project, pid, created, witness, culture_path, _model_tmdl = (
        _witness_with_qna_visual_column_rename(native_witness)
    )
    text = culture_path.read_text(encoding="utf8")
    assert old_frag in text
    culture_path.write_text(text.replace(old_frag, new_frag, 1), encoding="utf8", newline="\n")
    os.utime(culture_path, (created + 4.5, created + 4.5))
    witness["manifest_after"] = snapshot(project)
    assert verify(project, pid, created, witness)[0] is False
