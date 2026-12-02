"""Adversarial tests: only exact, schema-equivalent native Save is attestable."""
from __future__ import annotations

import copy
import json
import os
import time

import pytest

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


def test_native_source_save_has_positive_and_default_negative(native_witness):
    project, pid, created, witness, process, preview = native_witness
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
    assert pbir_reads == 1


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
