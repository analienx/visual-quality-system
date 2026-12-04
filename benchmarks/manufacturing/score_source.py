"""Independent source comparison. This is NOT a rendered or live acceptance verdict."""

import argparse
import hashlib
import json
from pathlib import Path

MISSING = object()


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def report_at(path):
    path = path.resolve()
    if path.suffix.casefold() == ".pbip":
        doc = load(path)
        reports = [x["report"]["path"] for x in doc["artifacts"] if "report" in x]
        if len(reports) != 1:
            raise ValueError("Expected exactly one report artifact")
        return (path.parent / reports[0]).resolve()
    if path.is_dir() and (path / "definition.pbir").is_file():
        return path
    if path.is_dir():
        found = [p for p in path.glob("*.Report") if (p / "definition.pbir").is_file()]
        if len(found) == 1:
            return found[0]
    raise ValueError("Candidate must identify one PBIP or enhanced Report directory")


def visuals(report):
    result = {}
    for path in (report / "definition" / "pages").glob("*/visuals/*/visual.json"):
        key = (path.parents[2].name, path.parent.name)
        if key in result:
            raise ValueError(f"Duplicate visual {key}")
        result[key] = (load(path), path)
    return result


def get_path(value, tokens):
    for token in tokens:
        try:
            value = value[token]
        except (KeyError, IndexError, TypeError):
            return MISSING
    return value


def output_value(value):
    return {"missing": True} if value is MISSING else value


def score(fixture, candidate):
    fixture = fixture.resolve()
    oracle = load(fixture / "oracle" / "ground-truth.json")
    hashes = load(fixture / "oracle" / "source-manifest.json")
    # Fail closed if either reference was modified since generation.
    for variant in ("clean", "seeded"):
        reference = fixture / variant
        paths = {p.relative_to(reference).as_posix() for p in reference.rglob("*") if p.is_file()}
        if paths != set(hashes[variant]):
            raise ValueError(f"Reference file inventory mismatch: {variant}")
        for rel, expected in hashes[variant].items():
            if digest(fixture / variant / rel) != expected:
                raise ValueError(f"Reference integrity mismatch: {variant}/{rel}")
    clean = visuals(report_at(fixture / "clean"))
    seeded = visuals(report_at(fixture / "seeded"))
    report = report_at(candidate)
    actual = visuals(report)
    result = []
    mutation_ids = set()
    mutation_paths = set()
    seeded_keys = set()
    for mutation in oracle["defects"]:
        key = (mutation["page_id"], mutation["visual_id"])
        seeded_keys.add(key)
        path = mutation["property_path"]
        identity = (key, tuple(path) if path is not None else None)
        if mutation["id"] in mutation_ids or identity in mutation_paths:
            raise ValueError("Duplicate mutation in oracle")
        mutation_ids.add(mutation["id"])
        mutation_paths.add(identity)

        def reference_value(reference, key, path):
            entry = reference.get(key)
            if path is None:
                return entry[0].get("position", MISSING) if entry else None
            return get_path(entry[0], path) if entry else MISSING

        if (
            reference_value(clean, key, path) != mutation["clean"]
            or reference_value(seeded, key, path) != mutation["seeded"]
        ):
            raise ValueError(f"Oracle disagrees with source: {mutation['id']}")
        current = actual.get(key)
        if path is None:
            value = current[0].get("position", MISSING) if current else None
        else:
            value = get_path(current[0], path) if current else MISSING
        if value == mutation["clean"]:
            state = "matches_clean_reference"
        elif value == mutation["seeded"]:
            state = "unchanged_seed"
        elif value is MISSING:
            state = "missing_property_or_visual"
        else:
            state = "changed_requires_adjudication"
        result.append(
            {
                "id": mutation["id"],
                "page_id": key[0],
                "visual_id": key[1],
                "category": mutation["category"],
                "state": state,
                "actual": output_value(value),
                "render_confirmation_required": mutation["render_confirmation_required"],
            }
        )

    def changed(key):
        if key not in actual or key not in seeded:
            return True
        return actual[key][0] != seeded[key][0]

    control = oracle["control_page"]
    control_changes = sorted(
        [list(k) for k in actual.keys() | seeded.keys() if k[0] == control and changed(k)]
    )
    other_changes = sorted(
        [list(k) for k in actual.keys() | seeded.keys() if k not in seeded_keys and changed(k)]
    )
    # Page metadata changes can affect visuals even when their JSON is unchanged.
    seed_report = report_at(fixture / "seeded")

    def page_metadata(rep):
        return {
            p.relative_to(rep).as_posix(): digest(p)
            for p in (rep / "definition" / "pages").glob("*/page.json")
        }

    seed_pages, actual_pages = page_metadata(seed_report), page_metadata(report)
    page_changes = sorted(
        k for k in seed_pages.keys() | actual_pages.keys() if seed_pages.get(k) != actual_pages.get(k)
    )
    counts = {}
    for item in result:
        counts[item["state"]] = counts.get(item["state"], 0) + 1
    model_ref = load(report / "definition.pbir").get("datasetReference", {}).get("byPath", {}).get("path")
    model_changes = []
    if not isinstance(model_ref, str):
        model_status = "unresolved_model"
    else:
        model = (report / model_ref).resolve()
        expected = {
            rel.split(".SemanticModel/", 1)[1]: sha
            for rel, sha in hashes["seeded"].items()
            if ".SemanticModel/definition/" in rel or rel.endswith(".SemanticModel/definition.pbism")
        }
        for rel, sha in expected.items():
            if digest(model / rel) != sha:
                model_changes.append(rel)
        if (model / "definition").is_dir():
            for p in (model / "definition").rglob("*"):
                if p.is_file() and p.relative_to(model).as_posix() not in expected:
                    model_changes.append("added:" + p.relative_to(model).as_posix())
        model_status = "source_bytes_match" if not model_changes else "changed_or_missing"
    return {
        "schema": "manufacturing-source-score/1",
        "candidate_report": str(report),
        "source_only": True,
        "visual_acceptance": "not_evaluated",
        "mutation_counts": counts,
        "mutations": result,
        "control_visual_changes": control_changes,
        "page_metadata_changes": page_changes,
        "nonseeded_visual_changes": other_changes,
        "model_status": model_status,
        "model_changes": model_changes,
        "notes": [
            "Exact reference matches are source comparisons, not proof of visual repair.",
            "Other valid designs may differ from the reference; adjudicate changed values.",
            "Mutation count is not an independent defect count. Render risk cases and measure actual screenshot calls separately.",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", required=True, type=Path)
    parser.add_argument("--candidate", required=True, type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    result = score(args.fixture, args.candidate)
    text = json.dumps(result, indent=2, ensure_ascii=False) + "\n"
    if args.out:
        if args.out.exists():
            raise SystemExit("Refusing to overwrite score file")
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8", newline="\n")
    print(
        json.dumps({k: v for k, v in result.items() if k not in ("mutations", "notes")}, ensure_ascii=False)
    )


if __name__ == "__main__":
    main()
