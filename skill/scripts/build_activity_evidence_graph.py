#!/usr/bin/env python
"""Build a provenance-preserving compound-MS-activity evidence graph."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable


SAMPLE_LEVEL_OBJECTS = {"extract", "fraction", "material", "combination"}
DEFAULT_POLICY = Path(__file__).resolve().parents[1] / "resources" / "literature_model_routing_policy_v1.json"


def read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return [{str(key): str(value or "").strip() for key, value in row.items()} for row in csv.DictReader(handle)]


def write_csv(path: Path, rows: Iterable[dict[str, str]], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def stable_id(prefix: str, *parts: str) -> str:
    payload = "\x1f".join(str(part or "").strip() for part in parts)
    return f"{prefix}_{hashlib.sha256(payload.encode('utf-8')).hexdigest()[:16]}"


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def normalize_doi(value: str) -> str:
    text = str(value or "").strip().lower()
    text = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", text)
    return text.rstrip(".,;)")


def normalize_compound_name(value: str) -> tuple[str, str]:
    display = unicodedata.normalize("NFKC", str(value or "")).strip()
    display = re.sub(r"\s+", " ", display)
    display = re.sub(r"\s+[a-z](?:\s*,\s*[a-z])*$", "", display)
    display = re.sub(r"\s*\((?:tentative|putative)\)\s*$", "", display, flags=re.I)
    key = display.casefold().replace("β", "beta").replace("α", "alpha")
    key = re.sub(r"\s*-\s*", "-", key)
    key = re.sub(r"[^a-z0-9+()\[\]-]+", " ", key)
    key = re.sub(r"\s+", " ", key).strip()
    return display, key


def formula_counts(value: str) -> dict[str, int]:
    text = unicodedata.normalize("NFKC", str(value or ""))
    text = re.sub(r"[\s+\-−–—]+$", "", text.strip())
    text = re.sub(r"\s+", "", text)
    matches = re.findall(r"([A-Z][a-z]?)(\d*)", text)
    if not matches:
        return {}
    return {element: int(count or "1") for element, count in matches}


def formula_variants_conflict(value: str) -> bool:
    parsed = [formula_counts(item) for item in str(value or "").split(";") if item.strip()]
    parsed = [item for item in parsed if item]
    if len(parsed) < 2:
        return False
    non_hydrogen = [{key: count for key, count in item.items() if key != "H"} for item in parsed]
    if any(item != non_hydrogen[0] for item in non_hydrogen[1:]):
        return True
    hydrogen = [item.get("H", 0) for item in parsed]
    # Positive and negative ion formula annotations can differ by two hydrogens
    # when both [M+H]+ and [M-H]- are reported for the same neutral compound.
    return max(hydrogen) - min(hydrogen) > 2


def load_policy(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload.get("routes"), dict):
        raise ValueError("invalid_model_routing_policy")
    return payload


def route_task(policy: dict[str, Any], task_type: str) -> dict[str, str]:
    route = dict(policy["routes"].get(task_type) or {})
    if not route:
        raise ValueError(f"unknown_model_task_type:{task_type}")
    return {
        "task_type": task_type,
        "primary_model": str(route.get("primary_model") or ""),
        "fallback_model": str(route.get("fallback_model") or ""),
        "automatic_fallback": str(bool(route.get("automatic_fallback"))).lower(),
        "ai_may_admit_evidence": str(bool(route.get("may_admit_evidence"))).lower(),
    }


def source_compound(row: dict[str, str], source_type: str) -> str:
    if source_type == "activity":
        return row.get("activity_subject", "") if row.get("activity_object") == "compound" else ""
    if source_type == "content":
        return row.get("analyte_name", "") if row.get("content_metric") == "compound_content" else ""
    return row.get("conservative_name") or row.get("compound_name", "")


def relation(
    relation_type: str,
    source_type: str,
    source_id: str,
    target_type: str,
    target_id: str,
    doi: str,
    basis: str,
    *,
    causal: bool = False,
    strength: str = "supporting",
    model_eligible: bool = False,
    block_reason: str = "",
) -> dict[str, str]:
    return {
        "relation_id": stable_id("relation", relation_type, source_id, target_id, doi),
        "doi": doi,
        "source_entity_type": source_type,
        "source_entity_id": source_id,
        "target_entity_type": target_type,
        "target_entity_id": target_id,
        "relation_type": relation_type,
        "link_basis": basis,
        "evidence_strength": strength,
        "causal_claim_allowed": str(causal).lower(),
        "model_eligible": str(model_eligible).lower(),
        "block_reason": block_reason,
    }


def build_graph(
    activity_rows: list[dict[str, str]],
    content_rows: list[dict[str, str]],
    ms_rows: list[dict[str, str]],
    policy: dict[str, Any],
) -> dict[str, list[dict[str, str]]]:
    papers: dict[str, dict[str, str]] = {}
    compounds: dict[str, dict[str, str]] = {}
    assays: list[dict[str, str]] = []
    contents: list[dict[str, str]] = []
    spectra: list[dict[str, str]] = []
    relations: list[dict[str, str]] = []
    admission: list[dict[str, str]] = []
    model_tasks: list[dict[str, str]] = []
    deterministic_tasks: list[dict[str, str]] = []
    activity_by_doi: dict[str, list[dict[str, str]]] = defaultdict(list)
    content_by_doi: dict[str, list[dict[str, str]]] = defaultdict(list)
    spectra_by_doi_key: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    ms_by_doi: dict[str, list[dict[str, str]]] = defaultdict(list)

    def register_paper(row: dict[str, str]) -> tuple[str, str]:
        doi = normalize_doi(row.get("doi") or row.get("source_doi", ""))
        paper_id = stable_id("paper", doi or row.get("pmcid", ""))
        papers.setdefault(paper_id, {
            "paper_id": paper_id,
            "doi": doi,
            "pmcid": row.get("pmcid", ""),
            "title": row.get("title") or row.get("article_title") or row.get("paper_title", ""),
            "journal": row.get("journal", ""),
            "year": row.get("year", ""),
            "split_group": doi or paper_id,
        })
        return paper_id, doi

    def register_compound(name: str, row: dict[str, str], source_type: str) -> tuple[str, str]:
        display, key = normalize_compound_name(name)
        if not key:
            return "", ""
        compound_id = stable_id("compound", key)
        existing = compounds.setdefault(compound_id, {
            "compound_id": compound_id,
            "canonical_name": display,
            "normalized_name_key": key,
            "formula": row.get("formula", ""),
            "inchikey": row.get("inchikey", ""),
            "pubchem_cid": row.get("pubchem_cid", ""),
            "identity_status": "resolved_external_identifier" if row.get("inchikey") or row.get("pubchem_cid") else "name_normalized_only",
            "source_types": source_type,
            "formula_variants": row.get("formula", ""),
        })
        source_types = set(filter(None, existing["source_types"].split(";"))) | {source_type}
        existing["source_types"] = ";".join(sorted(source_types))
        if not existing["formula"] and row.get("formula"):
            existing["formula"] = row["formula"]
        formulas = set(filter(None, existing["formula_variants"].split(";")))
        if row.get("formula"):
            formulas.add(row["formula"])
        existing["formula_variants"] = ";".join(sorted(formulas))
        return compound_id, key

    for row in activity_rows:
        paper_id, doi = register_paper(row)
        assay_id = row.get("assay_id") or stable_id("assay", doi, row.get("table_id", ""), row.get("table_row_index", ""))
        compound_id, compound_key = register_compound(source_compound(row, "activity"), row, "activity")
        assay = {
            **row,
            "paper_id": paper_id,
            "doi": doi,
            "assay_id": assay_id,
            "canonical_compound_id": compound_id,
            "compound_name_key": compound_key,
            "split_group": doi or paper_id,
        }
        assays.append(assay)
        activity_by_doi[doi].append(assay)
        if compound_id:
            relations.append(relation(
                "direct_compound_tested_in_assay", "compound", compound_id, "assay", assay_id, doi,
                "explicit_pure_compound_activity_row", causal=True, strength="direct_assay",
                block_reason="unit_method_and_identity_normalization_pending",
            ))
        if row.get("activity_object") == "unknown":
            task = route_task(policy, "complex_table_review")
            model_tasks.append({**task, "task_id": stable_id("task", "activity_object", assay_id), "entity_id": assay_id,
                                "reason": "unresolved_activity_object", "status": "staged_not_admitted"})
        elif not row.get("activity_unit_raw"):
            task = route_task(policy, "bulk_field_extraction")
            model_tasks.append({**task, "task_id": stable_id("task", "activity_unit", assay_id), "entity_id": assay_id,
                                "reason": "missing_activity_unit_context", "status": "staged_not_admitted"})

    for row in content_rows:
        paper_id, doi = register_paper(row)
        content_id = row.get("content_id") or stable_id("content", doi, row.get("table_id", ""), row.get("table_row_index", ""))
        compound_id, compound_key = register_compound(source_compound(row, "content"), row, "content")
        item = {
            **row,
            "paper_id": paper_id,
            "doi": doi,
            "content_id": content_id,
            "canonical_compound_id": compound_id,
            "compound_name_key": compound_key,
            "split_group": doi or paper_id,
        }
        contents.append(item)
        content_by_doi[doi].append(item)
        if compound_id:
            relations.append(relation(
                "compound_measured_in_sample", "compound", compound_id, "content", content_id, doi,
                "explicit_compound_content_row", block_reason="sample_and_unit_normalization_pending",
            ))
        if not row.get("quantification_method"):
            task = route_task(policy, "bulk_field_extraction")
            model_tasks.append({**task, "task_id": stable_id("task", "content_method", content_id), "entity_id": content_id,
                                "reason": "missing_quantification_method_context", "status": "staged_not_admitted"})

    for row in ms_rows:
        paper_id, doi = register_paper(row)
        compound_id, compound_key = register_compound(source_compound(row, "ms"), row, "ms")
        spectrum_id = row.get("spectrum_id") or stable_id(
            "spectrum", row.get("source_id", ""), doi, row.get("table_id", ""),
            row.get("table_row_index", ""), row.get("precursor_mz", ""), row.get("diagnostic_ms2", ""),
        )
        spectrum = {
            "spectrum_id": spectrum_id,
            "paper_id": paper_id,
            "doi": doi,
            "compound_id": compound_id,
            "compound_name": source_compound(row, "ms"),
            "compound_name_key": compound_key,
            "precursor_mz": row.get("precursor_mz", ""),
            "diagnostic_ms2": row.get("diagnostic_ms2") or row.get("fragments", ""),
            "ion_mode": row.get("ion_mode") or row.get("polarity", ""),
            "adduct": row.get("adduct", ""),
            "formula": row.get("formula", ""),
            "table_id": row.get("table_id", ""),
            "table_row_index": row.get("table_row_index", ""),
            "source_location": row.get("source_location", ""),
            "identity_use": row.get("identity_use", ""),
            "split_group": doi or paper_id,
        }
        spectra.append(spectrum)
        ms_by_doi[doi].append(spectrum)
        if compound_id:
            spectra_by_doi_key[(doi, compound_key)].append(spectrum)
            relations.append(relation(
                "spectrum_supports_compound_identity", "spectrum", spectrum_id, "compound", compound_id, doi,
                "explicit_literature_precursor_and_ms2", strength="tentative_spectral_support",
                block_reason="literature_spectrum_not_standard_confirmation",
            ))

    for assay in assays:
        compound_id = assay.get("canonical_compound_id", "")
        key = assay.get("compound_name_key", "")
        if not compound_id or not key:
            continue
        for spectrum in spectra_by_doi_key.get((assay["doi"], key), []):
            relations.append(relation(
                "compound_activity_ms_same_paper", "assay", assay["assay_id"], "spectrum", spectrum["spectrum_id"],
                assay["doi"], "same_doi_and_exact_normalized_compound_name", causal=True,
                strength="direct_assay_plus_literature_ms", block_reason="external_identity_and_method_normalization_pending",
            ))

    for item in contents:
        compound_id = item.get("canonical_compound_id", "")
        key = item.get("compound_name_key", "")
        if not compound_id or not key:
            continue
        for spectrum in spectra_by_doi_key.get((item["doi"], key), []):
            relations.append(relation(
                "compound_content_ms_same_paper", "content", item["content_id"], "spectrum", spectrum["spectrum_id"],
                item["doi"], "same_doi_and_exact_normalized_compound_name",
                strength="content_plus_literature_ms", block_reason="sample_alignment_pending",
            ))

    for doi in sorted(set(activity_by_doi) & set(ms_by_doi)):
        sample_assays = [row for row in activity_by_doi[doi] if row.get("activity_object") in SAMPLE_LEVEL_OBJECTS]
        if not sample_assays:
            continue
        paper_id = sample_assays[0]["paper_id"]
        relations.append(relation(
            "paper_reports_composition_and_activity", "paper", paper_id, "paper", paper_id, doi,
            "same_paper_only_without_explicit_sample_compound_causality", strength="paper_level_cooccurrence",
            block_reason="cannot_assign_extract_or_fraction_activity_to_individual_compounds",
        ))

    for compound in compounds.values():
        has_formula_conflict = formula_variants_conflict(compound.get("formula_variants", ""))
        status = (
            "pending_identity_conflict_review" if has_formula_conflict else
            "pending_deterministic_identity_resolution" if compound["identity_status"] == "name_normalized_only" else
            "pending_semantic_review"
        )
        admission.append({
            "entity_type": "compound",
            "entity_id": compound["compound_id"],
            "admission_status": status,
            "admission_allowed": "false",
            "block_reason": (
                "conflicting_formula_candidates" if has_formula_conflict else
                "missing_inchikey_or_pubchem_cid" if status == "pending_deterministic_identity_resolution" else
                "human_semantic_review_pending"
            ),
        })
        if compound["identity_status"] == "name_normalized_only":
            deterministic_tasks.append({
                "task_id": stable_id("det_task", "compound_identity", compound["compound_id"]),
                "task_type": "pubchem_and_local_dictionary_identity_resolution",
                "entity_id": compound["compound_id"],
                "query_name": compound["canonical_name"],
                "query_formula": compound["formula"],
                "status": "pending_deterministic_resolution",
                "ai_allowed": "false",
            })
        if has_formula_conflict:
            task = route_task(policy, "identity_conflict_review")
            model_tasks.append({**task, "task_id": stable_id("task", "compound_identity", compound["compound_id"]),
                                "entity_id": compound["compound_id"], "reason": "conflicting_formula_candidates",
                                "status": "blocked_until_deterministic_resolution_fails"})

    relations = list({row["relation_id"]: row for row in relations}.values())
    model_tasks = list({row["task_id"]: row for row in model_tasks}.values())
    deterministic_tasks = list({row["task_id"]: row for row in deterministic_tasks}.values())
    return {
        "papers": list(papers.values()),
        "compounds": list(compounds.values()),
        "assays": assays,
        "contents": contents,
        "spectra": spectra,
        "relations": relations,
        "admission": admission,
        "model_tasks": model_tasks,
        "deterministic_tasks": deterministic_tasks,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--activity", required=True, type=Path)
    parser.add_argument("--content", required=True, type=Path)
    parser.add_argument("--ms-evidence", required=True, type=Path)
    parser.add_argument("--policy", type=Path, default=DEFAULT_POLICY)
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()

    policy = load_policy(args.policy)
    graph = build_graph(read_csv(args.activity), read_csv(args.content), read_csv(args.ms_evidence), policy)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    schemas = {
        "papers": ["paper_id", "doi", "pmcid", "title", "journal", "year", "split_group"],
        "compounds": ["compound_id", "canonical_name", "normalized_name_key", "formula", "formula_variants", "inchikey", "pubchem_cid", "identity_status", "source_types"],
        "relations": ["relation_id", "doi", "source_entity_type", "source_entity_id", "target_entity_type", "target_entity_id", "relation_type", "link_basis", "evidence_strength", "causal_claim_allowed", "model_eligible", "block_reason"],
        "admission": ["entity_type", "entity_id", "admission_status", "admission_allowed", "block_reason"],
        "model_tasks": ["task_id", "task_type", "entity_id", "reason", "primary_model", "fallback_model", "automatic_fallback", "ai_may_admit_evidence", "status"],
        "deterministic_tasks": ["task_id", "task_type", "entity_id", "query_name", "query_formula", "status", "ai_allowed"],
    }
    for name in ("papers", "compounds", "assays", "contents", "spectra", "relations", "admission", "model_tasks", "deterministic_tasks"):
        rows = graph[name]
        fields = schemas.get(name) or list(dict.fromkeys(key for row in rows for key in row))
        write_csv(args.out_dir / f"{name}.csv", rows, fields)

    relation_counts = Counter(row["relation_type"] for row in graph["relations"])
    task_counts = Counter(row["task_type"] for row in graph["model_tasks"])
    summary = {
        "schema_version": 1,
        "status": "complete_activity_evidence_graph",
        "papers": len(graph["papers"]),
        "compounds": len(graph["compounds"]),
        "assays": len(graph["assays"]),
        "contents": len(graph["contents"]),
        "spectra": len(graph["spectra"]),
        "relations": len(graph["relations"]),
        "relation_type_counts": dict(relation_counts),
        "admitted_entities": sum(row["admission_allowed"] == "true" for row in graph["admission"]),
        "staged_model_tasks": len(graph["model_tasks"]),
        "model_task_counts": dict(task_counts),
        "deterministic_identity_tasks": len(graph["deterministic_tasks"]),
        "inputs": {
            "activity": {"path": str(args.activity.resolve()), "sha256": file_sha256(args.activity)},
            "content": {"path": str(args.content.resolve()), "sha256": file_sha256(args.content)},
            "ms_evidence": {"path": str(args.ms_evidence.resolve()), "sha256": file_sha256(args.ms_evidence)},
            "model_policy": {"path": str(args.policy.resolve()), "sha256": file_sha256(args.policy)},
        },
        "causal_guard": "Sample-level activity is never assigned to individual compounds without explicit compound-level assay evidence.",
        "model_guard": "AI outputs are staged proposals and cannot admit evidence.",
    }
    (args.out_dir / "graph_manifest.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
