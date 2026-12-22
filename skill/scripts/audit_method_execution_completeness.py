#!/usr/bin/env python
"""Audit whether each LC-MS/MS workflow method is actually executed and evidenced."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any


def find_files(root: Path, patterns: list[str], max_hits: int = 100) -> list[Path]:
    hits: list[Path] = []
    if not root.exists():
        return hits
    for pattern in patterns:
        for path in root.rglob(pattern):
            if path.is_file():
                hits.append(path)
                if len(hits) >= max_hits:
                    return sorted(set(hits))
    return sorted(set(hits))


def exists_any(root: Path, patterns: list[str]) -> bool:
    return bool(find_files(root, patterns, max_hits=1))


def read_json(path: Path | None) -> dict[str, Any]:
    if not path or not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def read_text_guess_encoding(path: Path) -> str:
    data = path.read_bytes()
    if not data:
        return ""
    sample = data[:4096]
    if sample.count(b"\x00") > max(10, len(sample) // 10):
        for encoding in ("utf-16", "utf-16-le", "utf-16-be"):
            try:
                return data.decode(encoding, errors="replace")
            except Exception:
                pass
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(encoding, errors="replace")
        except Exception:
            pass
    return data.decode("utf-8", errors="replace")


def first_json(root: Path, patterns: list[str]) -> dict[str, Any]:
    files = find_files(root, patterns, max_hits=1)
    return read_json(files[0]) if files else {}


def csv_row_count(path: Path | None) -> int:
    if not path or not path.exists():
        return 0
    try:
        with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
            reader = csv.reader(handle)
            next(reader, None)
            return sum(1 for _ in reader)
    except Exception:
        return 0


def best_preflight_json(paths: list[Path]) -> dict[str, Any]:
    best: dict[str, Any] = {}
    newest_path: Path | None = None
    for path in paths:
        data = read_json(path)
        if newest_path is None or path.stat().st_mtime > newest_path.stat().st_mtime:
            newest_path = path
            best = data
    return best


def best_ml_preflight_json(paths: list[Path]) -> dict[str, Any]:
    best: dict[str, Any] = {}
    newest_path: Path | None = None
    for path in paths:
        data = read_json(path)
        if data.get("status") == "ml_scores_written":
            return data
        if newest_path is None or path.stat().st_mtime > newest_path.stat().st_mtime:
            newest_path = path
            best = data
    return best


def qc_support_state(feature_qc_summary: dict[str, Any]) -> tuple[bool, bool, bool]:
    sample_columns = feature_qc_summary.get("sample_columns") or []
    blank_columns = feature_qc_summary.get("blank_columns") or []
    qc_columns = feature_qc_summary.get("qc_columns") or []
    return bool(sample_columns), bool(blank_columns), bool(qc_columns)


def mzmine_official_batch_complete(analysis_dir: Path, mzmine_outputs: list[Path]) -> tuple[bool, list[Path], list[str]]:
    official_tables = [
        path
        for path in mzmine_outputs
        if "mzmine4_official_batch" in str(path).lower()
        and "full_feature_table" in path.name.lower()
        and csv_row_count(path) > 0
    ]
    logs = find_files(analysis_dir, ["*mzmine*official*batch*.log", "*mzmine4*official*.log"], max_hits=20)
    required_markers = [
        "Finished a batch of",
        "Export to CSV file",
        "status FINISHED",
    ]
    complete_logs: list[Path] = []
    weak: list[str] = []
    for log in logs:
        try:
            text = read_text_guess_encoding(log)
        except Exception:
            continue
        normalized = " ".join(text.split())
        has_resolver = "Local minimum feature resolver" in normalized or "Feature recognition" in normalized
        has_ms2_pairing = "MS/MS scan pairing: true" in normalized or "GroupedMs2RefinementProcessor" in normalized
        if all(marker in normalized for marker in required_markers) and has_resolver and has_ms2_pairing:
            complete_logs.append(log)
    if official_tables and complete_logs:
        return True, official_tables[:3] + complete_logs[:2], []
    if official_tables:
        weak.append("official MZmine feature table exists, but batch log completion markers were not all found")
    if complete_logs:
        weak.append("official MZmine batch log completed, but exported full feature table was not found")
    return False, official_tables[:3] + complete_logs[:2], weak


def status(score: int, required: bool = True) -> str:
    if score >= 90:
        return "complete"
    if score >= 60:
        return "usable_partial"
    if score >= 30:
        return "incomplete"
    return "missing_required" if required else "not_used_optional"


def add_method(
    rows: list[dict[str, Any]],
    method: str,
    official_requirement: str,
    score: int,
    artifacts: list[Path],
    missing: list[str],
    next_action: str,
    required: bool = True,
) -> None:
    rows.append(
        {
            "method": method,
            "status": status(score, required),
            "completeness_score": score,
            "official_requirement": official_requirement,
            "evidence_artifacts": "; ".join(str(path) for path in artifacts),
            "missing_or_weak": "; ".join(missing),
            "next_action": next_action,
        }
    )


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "method",
        "status",
        "completeness_score",
        "official_requirement",
        "evidence_artifacts",
        "missing_or_weak",
        "next_action",
    ]
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def build_report(analysis_dir: Path, tools_dir: Path | None) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []

    route = find_files(analysis_dir, ["analysis_route.json"])
    conversion = find_files(analysis_dir, ["dual_conversion_audit.json"])
    mzml = find_files(analysis_dir, ["*.mzML", "*.mzml"])
    mgf = find_files(analysis_dir, ["*.mgf"])
    msdial_outputs = find_files(analysis_dir, ["*.mzTab", "*.mdpeak", "*.mdmsp", "*.mdalign"])
    msdial_feature_csv = find_files(analysis_dir, ["*msdial_features_standard.csv"])
    mzmine_outputs = find_files(analysis_dir, ["*.mzmine", "*mzmine*features*.csv", "*mzmine*feature*.csv"])
    mzmine_official_complete, mzmine_official_artifacts, mzmine_official_missing = mzmine_official_batch_complete(
        analysis_dir, mzmine_outputs
    )
    mzmine_internal_chrombuilder = [
        path
        for path in mzmine_outputs
        if "internal_feature_export" in str(path).lower() or "chrombuilder" in path.name.lower()
    ]
    mzmine_internal_manifest = find_files(analysis_dir, ["mzmine_internal_feature_export_manifest.json"])
    mzmine_package = find_files(analysis_dir, ["mzmine_crosscheck_manifest.json", "run_mzmine_crosscheck.ps1", "mzmine_batch_requirements.md"])
    mzmine_attempt_manifest = find_files(
        analysis_dir,
        ["*mzmine*official*attempt*.json", "*mzmine*batch*attempt*.json", "*mzmine*login*blocked*.json"],
    )
    feature_cross_validation = find_files(
        analysis_dir,
        ["feature_cross_validation_matrix.csv", "feature_cross_validation_summary.json"],
    )
    openms_outputs = find_files(analysis_dir, ["*.featureXML", "*openms*features*.csv"])
    ms2_link = find_files(analysis_dir, ["feature_mgf_ms2_link_audit.csv", "feature_mgf_ms2_link_summary.json"])
    eic = find_files(analysis_dir, ["eic_peak_image_audit.csv", "eic_peak_image_summary.json"])
    peak_evidence = find_files(analysis_dir, ["feature_peak_evidence_audit.csv", "feature_peak_evidence_summary.json"])
    hardened_eic = [path for path in eic if "hardened" in str(path).lower()]
    hardened_peak_evidence = [path for path in peak_evidence if "hardened" in str(path).lower()]
    isotope_adduct = find_files(
        analysis_dir,
        ["isotope_adduct_relation_audit.csv", "isotope_adduct_feature_groups.csv", "isotope_adduct_group_summary.json"],
    )
    gnps_fbmN = find_files(
        analysis_dir,
        ["feature_quantification_table.csv", "spectra_ms2.mgf", "metadata.tsv", "gnps_fbmN_export_manifest.json"],
    )
    feature_qc = find_files(analysis_dir, ["feature_table_qc_audit.csv", "feature_table_qc_summary.json"])
    peakview = find_files(analysis_dir, ["*peakview*review*.csv", "*manual_review*.csv"])
    peakview_vendor_reviews = [
        path
        for path in peakview
        if "surrogate" not in str(path).lower() and "automated" not in str(path).lower()
    ]
    peakview_vendor_review_rows = sum(csv_row_count(path) for path in peakview_vendor_reviews)
    peakview_vendor_manifest = find_files(analysis_dir, ["peakview_vendor_export_manifest.json"])
    peakview_vendor_index = find_files(analysis_dir, ["peakview_vendor_export_index.csv"])
    peakview_vendor_json = first_json(analysis_dir, ["peakview_vendor_export_manifest.json"])
    peakview_vendor_complete = peakview_vendor_json.get("status") == "complete_vendor_exports_present"
    automated_peakview = find_files(analysis_dir, ["automated_peakview_surrogate_review.csv", "automated_peakview_surrogate_summary.json"])
    peakview_surrogate_manifest = find_files(analysis_dir, ["peakview_surrogate_export_manifest.json"])
    peakview_surrogate_json = first_json(analysis_dir, ["peakview_surrogate_export_manifest.json"])
    peakview_surrogate_complete = (
        peakview_surrogate_json.get("status") == "usable_partial_peakview_surrogate_export"
        and bool(automated_peakview)
    )
    peakview_escalation_plan = find_files(analysis_dir, ["peakview_escalation_plan.json"])
    peakview_escalation_json = first_json(analysis_dir, ["peakview_escalation_plan.json"])
    peakview_escalation_complete = peakview_escalation_json.get("status") == "complete_review_plan"
    human_like_review = find_files(
        analysis_dir,
        [
            "human_like_reviewed_master.csv",
            "human_like_candidate_decisions.csv",
            "human_like_candidate_review_summary.json",
            "candidate_card_index.csv",
        ],
    )
    human_like_summary = first_json(analysis_dir, ["human_like_candidate_review_summary.json"])
    main_candidate_files = find_files(
        analysis_dir,
        ["msdial_manuscript_main_tentative_limited.csv", "*manuscript_main_tentative*.csv"],
    )
    main_candidate_rows = max((csv_row_count(path) for path in main_candidate_files), default=0)
    if peakview_escalation_complete:
        main_candidate_rows = int(peakview_escalation_json.get("current_manuscript_main_rows") or main_candidate_rows)
    peakview_vendor_review_covers_main = (
        peakview_vendor_complete
        and peakview_vendor_review_rows > 0
        and main_candidate_rows > 0
        and peakview_vendor_review_rows >= main_candidate_rows
    )
    public_library = find_files(analysis_dir, ["public_library_feature_matches.csv"])
    sirius_formula = [path for path in find_files(analysis_dir, ["formula_identifications.csv"]) if csv_row_count(path) > 0]
    sirius_structure = [path for path in find_files(analysis_dir, ["structure_identifications.csv"]) if csv_row_count(path) > 0]
    sirius_canopus = [path for path in find_files(analysis_dir, ["canopus*summary*.csv"]) if csv_row_count(path) > 0]
    sirius = sirius_formula + sirius_structure + sirius_canopus
    sirius_full = bool(sirius_formula and (sirius_structure or sirius_canopus))
    sirius_preflight = find_files(analysis_dir, ["sirius_preflight*.json", "*sirius*preflight*.json"])
    sirius_preflight_json = best_preflight_json(sirius_preflight) if sirius_preflight else {}
    toolchain_preflight = find_files(analysis_dir, ["analysis_toolchain_preflight.json"])
    toolchain_preflight_json = read_json(toolchain_preflight[0]) if toolchain_preflight else {}
    pubchem = find_files(analysis_dir, ["*pubchem*.csv"])
    network = find_files(analysis_dir, ["ms2_network_nodes.csv", "ms2_network_edges.csv", "*.graphml"])
    ml = find_files(analysis_dir, ["ml_similarity_edges.csv", "ml_similarity_preflight.json"])
    ml_preflight_files = find_files(analysis_dir, ["ml_similarity_preflight.json"])
    ml_preflight = best_ml_preflight_json(ml_preflight_files)
    ml_edges = find_files(analysis_dir, ["ml_similarity_edges.csv"])
    ml_edge_rows = max([csv_row_count(path) for path in ml_edges], default=0)
    literature = find_files(analysis_dir, ["selected_plant_literature_targets.csv", "high_recall_targets.csv"])
    target_backsearch = find_files(analysis_dir, ["target_backsearch_audit.csv"])
    plant_plausibility = find_files(analysis_dir, ["plant_tissue_plausibility_gate.csv", "plant_tissue_plausibility_summary.json"])
    peak_coelution_isomer = find_files(analysis_dir, ["peak_coelution_isomer_gate.csv", "peak_coelution_isomer_summary.json"])
    workflow_manifest = find_files(analysis_dir, ["workflow_gate_manifest.csv", "workflow_gate_manifest_summary.json"])
    final_tables = find_files(analysis_dir, ["*manuscript_main*.csv", "*supplementary*.csv", "*count_summary.json"])
    standards = find_files(
        analysis_dir,
        [
            "filled_standard_runs.csv",
            "standard_runs.csv",
            "standards_evidence.csv",
            "authentic_standard*.csv",
            "rt_anchor_standard*.csv",
        ],
    )
    dad_pda = find_files(analysis_dir, ["filled_dad_pda_evidence.csv", "dad_pda_evidence.csv", "pda_dad_evidence.csv"])
    pda_dad_availability = find_files(analysis_dir, ["pda_dad_availability_audit.csv", "pda_dad_availability_summary.json"])
    feature_qc_summary = first_json(analysis_dir, ["feature_table_qc_summary.json"])
    has_sample_cols, has_blank_cols, has_qc_cols = qc_support_state(feature_qc_summary)

    add_method(
        rows,
        "sample_route_and_metadata",
        "Clear plant/sample, part, flower-state, polarity, raw pairing, and support-material status before annotation.",
        90 if route else 20,
        route[:5],
        [] if route else ["analysis_route.json missing"],
        "Generate analysis_route.json before annotation.",
    )
    add_method(
        rows,
        "raw_conversion_and_qa",
        "Use mzML for chromatographic/MS1 context, MGF for MS2 spectra, and audit conversion integrity.",
        90 if conversion and mzml and mgf else (60 if mzml or mgf else 10),
        conversion[:2] + mzml[:2] + mgf[:2],
        [] if conversion and mzml and mgf else ["dual conversion or audit incomplete"],
        "Run convert_raw_dual_route.py and audit_dual_conversion.py.",
    )
    add_method(
        rows,
        "msdial_feature_detection",
        "Run MS-DIAL peak picking/deconvolution/alignment and convert exported mzTab into standard feature CSV.",
        90 if msdial_outputs and msdial_feature_csv else (55 if msdial_outputs else 20),
        msdial_outputs[:8] + msdial_feature_csv[:2],
        [] if msdial_outputs and msdial_feature_csv else ["MS-DIAL outputs or converted feature CSV missing"],
        "Run MS-DIAL, then convert_msdial_mztab_to_feature_csv.py.",
    )
    add_method(
        rows,
        "mzmine_crosscheck",
        "Optional but strong independent feature-list cross-check with a validated MZmine batch and MS2 pairing.",
        92
        if mzmine_official_complete
        else (80 if mzmine_outputs and not mzmine_internal_chrombuilder else (65 if mzmine_internal_chrombuilder else (35 if mzmine_package else 15))),
        mzmine_official_artifacts + mzmine_outputs[:5] + mzmine_internal_manifest[:2] + mzmine_package[:5] + mzmine_attempt_manifest[:3],
        []
        if mzmine_official_complete
        else mzmine_official_missing
        if mzmine_official_missing
        else []
        if mzmine_outputs and not mzmine_internal_chrombuilder
        else (
                ["MZmine internal chromatogram-builder feature export exists; official batch attempt is blocked before resolver/export if login manifest is present"]
            if mzmine_internal_chrombuilder
            else (["MZmine package prepared but validated batch/output missing"] if mzmine_package else ["validated MZmine batch/output missing"])
        ),
        "If official batch is complete, merge or compare MZmine feature rows against the accepted evidence matrix; otherwise use internal fallback only as partial evidence.",
        required=False,
    )
    add_method(
        rows,
        "msdial_mzmine_feature_cross_validation",
        "Cross-validate independent feature tables by precursor m/z and RT before treating one feature detector as sufficient.",
        85 if len(feature_cross_validation) >= 2 else (45 if feature_cross_validation else 10),
        feature_cross_validation[:4],
        [] if len(feature_cross_validation) >= 2 else ["feature cross-validation matrix/summary missing"],
        "Run cross_validate_feature_tables.py on MS-DIAL and MZmine/vendor feature tables; promote cross_validated_mz_rt rows first and keep one-sided rows in review.",
        required=False,
    )
    add_method(
        rows,
        "openms_or_xcms_crosscheck",
        "Optional independent feature detection route using OpenMS FeatureFinderMetabo or XCMS/centWave outputs.",
        75 if openms_outputs else 10,
        openms_outputs[:5],
        [] if openms_outputs else ["OpenMS/XCMS feature output missing"],
        "Use only when a validated parameter workflow is available.",
        required=False,
    )
    add_method(
        rows,
        "feature_ms2_linkage",
        "Pair MS2 spectra to chromatographic features by precursor m/z and RT tolerance.",
        85 if ms2_link else 10,
        ms2_link[:4],
        [] if ms2_link else ["feature-to-MS2 link audit missing"],
        "Run link_feature_table_to_mgf.py on the accepted feature table.",
    )
    add_method(
        rows,
        "eic_peak_shape_review",
        "Extract EIC/XIC around each feature and score local peak presence, apex shift, width, and shape flags.",
        90 if hardened_eic and hardened_peak_evidence else (80 if eic and peak_evidence else (45 if eic else 10)),
        hardened_eic[:4] + hardened_peak_evidence[:4] + eic[:2] + peak_evidence[:2],
        []
        if hardened_eic and hardened_peak_evidence
        else (
            ["hardened EIC S/N/neighbor audit missing"] if eic and peak_evidence else ["EIC images or merged peak evidence audit missing"]
        ),
        "Run extract_eic_peak_images.py with explicit --max-features, then audit_feature_peak_evidence.py --eic-audit.",
    )
    add_method(
        rows,
        "isotope_adduct_duplicate_grouping",
        "Group isotopes, common adducts, and near-duplicate features before nonredundant compound counting.",
        85 if len(isotope_adduct) >= 3 else (45 if isotope_adduct else 10),
        isotope_adduct[:6],
        [] if len(isotope_adduct) >= 3 else ["isotope/adduct relation and group outputs missing or incomplete"],
        "Run group_isotopes_adducts.py and merge feature_group_id into final evidence tables.",
    )
    add_method(
        rows,
        "blank_qc_replicate_filtering",
        "Use blank, QC, and replicate metadata to filter background, CV, and missingness.",
        85 if feature_qc and has_blank_cols and has_qc_cols else (50 if feature_qc and has_sample_cols else 10),
        feature_qc[:4],
        [] if feature_qc and has_blank_cols and has_qc_cols else (["blank/QC/replicate files absent or incomplete"] if feature_qc else ["feature QC audit missing"]),
        "Provide blank/QC/replicate injections; rerun audit_feature_table_qc.py.",
    )
    add_method(
        rows,
        "peakview_or_vendor_manual_review",
        "Use vendor/manual review for borderline EIC, coelution, off-apex MS2, and main-table candidates.",
        92
        if peakview_vendor_review_covers_main or peakview_escalation_complete
        else (
            82
            if peakview_vendor_complete and peakview_vendor_review_rows > 0
            else (
                75
                if peakview_vendor_complete
                else (70 if peakview_surrogate_complete else (55 if automated_peakview else 20))
            )
        ),
        peakview_vendor_manifest[:2]
        + peakview_vendor_index[:2]
        + peakview_vendor_reviews[:5]
        + automated_peakview[:4]
        + peakview_surrogate_manifest[:2]
        + peakview_escalation_plan[:2],
        []
        if peakview_vendor_review_covers_main
        else []
        if peakview_escalation_complete
        else (
            [
                f"PeakView vendor export chain is validated, but vendor/manual review covers {peakview_vendor_review_rows} row(s) versus {main_candidate_rows} manuscript-main candidate row(s); treat as row-level support, not full PeakView completion."
            ]
            if peakview_vendor_complete and peakview_vendor_review_rows > 0
            else (
                ["PeakView vendor exports exist, but filled review CSV is missing; use exports as peak-reality evidence and merge review before final gating"]
                if peakview_vendor_complete
            else (
                ["PeakView surrogate export manifest and review table exist; this is conservative automated peak review, not vendor/manual confirmation"]
                if peakview_surrogate_complete
                else (
                ["automated surrogate exists but manifest is missing or incomplete; rerun export_peakview_surrogate_evidence.py"]
                if automated_peakview
                else ["PeakView/SCIEX OS/manual review table or validated vendor export manifest missing"]
                )
            )
            )
        ),
        "Use PeakView GUI export for vendor-escalated rows; use peakview_escalation_plan.json only when current main rows have surrogate peak coverage and unresolved escalations are zero.",
    )
    add_method(
        rows,
        "human_like_candidate_review_no_standard_blank_qc_mode",
        "When standards, blanks, and QC are unavailable, write row-level candidate cards and conservative decisions before final tables.",
        90 if human_like_summary.get("status") == "complete_human_like_candidate_review" and len(human_like_review) >= 3 else (45 if human_like_review else 10),
        human_like_review[:6],
        []
        if human_like_summary.get("status") == "complete_human_like_candidate_review" and len(human_like_review) >= 3
        else ["human-like candidate review cards/decisions missing; no-standard/no-blank-QC results cannot be treated as carefully adjudicated"],
        "Run build_human_like_candidate_review.py after blank/QC gate and before split_final_reporting_tables.py.",
    )
    add_method(
        rows,
        "public_library_matching",
        "Use experimental MS/MS library matches with score/cosine/shared fragments and source accession.",
        70 if public_library else 15,
        public_library[:5],
        [] if public_library else ["public library feature matches missing"],
        "Run/merge public library matching against feature-linked spectra.",
    )
    add_method(
        rows,
        "sirius_csi_canopus",
        "Use SIRIUS/CSI:FingerID/CANOPUS as formula, structure, and class support after raw evidence gates.",
        90 if sirius_full else (65 if sirius_formula else 20),
        sirius[:5] + sirius_preflight[:2] + toolchain_preflight[:2],
        []
        if sirius_full
        else ["SIRIUS formula-only summary exists, but CSI:FingerID/CANOPUS/structure summary rows are missing"]
        if sirius_formula
        else [
            "SIRIUS summary CSV missing or not merged for this analysis"
            + (
                "; preflight usable"
                if sirius_preflight_json.get("usable") is True
                else (
                f"; preflight note: {sirius_preflight_json.get('reason')}"
                if sirius_preflight_json.get("reason")
                else ""
                )
            )
        ],
        "Accept SIRIUS ToS/Privacy for CSI:FingerID/CANOPUS; use formula-only chunks only as partial formula evidence.",
    )
    add_method(
        rows,
        "pubchem_external_index",
        "Use PubChem CIDs and spectral-index metadata only as external support, not proof.",
        60 if pubchem else 15,
        pubchem[:5],
        [] if pubchem else ["PubChem support table missing"],
        "Query PubChem only after candidate names are evidence-gated.",
        required=False,
    )
    add_method(
        rows,
        "molecular_networking",
        "Use feature-based molecular networking or local MS2 network to group related spectra and prioritize review.",
        70 if network and gnps_fbmN else (60 if network else (45 if gnps_fbmN else 15)),
        network[:5] + gnps_fbmN[:6],
        [] if network and gnps_fbmN else (["GNPS/FBMN result files not merged"] if gnps_fbmN else ["MS2 network nodes/edges or FBMN export missing"]),
        "Build local network or export FBMN-compatible feature table and spectra; merge GNPS/local results before claiming network evidence.",
        required=False,
    )
    add_method(
        rows,
        "spec2vec_ms2deepscore",
        "Use trained ML similarity models only for review prioritization, not identity confirmation.",
        70 if ml_preflight.get("status") == "ml_scores_written" and ml_edge_rows > 0 else (55 if ml else 10),
        ml[:5],
        []
        if ml_preflight.get("status") == "ml_scores_written" and ml_edge_rows > 0
        else (["trained model files usually absent; preflight only is not identification"] if ml else ["ML similarity evidence missing"]),
        "Supply trained Spec2Vec/MS2DeepScore models or keep as documented limitation.",
        required=False,
    )
    add_method(
        rows,
        "literature_and_target_backsearch",
        "Use plant-specific literature/high-recall targets and back-search every expected/manual target against raw features.",
        85 if literature and target_backsearch else (55 if literature else 20),
        literature[:4] + target_backsearch[:4],
        [] if literature and target_backsearch else ["target back-search audit missing or incomplete"],
        "Run build_high_recall_target_set.py and target_backsearch_raw_features.py.",
    )
    add_method(
        rows,
        "plant_tissue_plausibility_gate",
        "Score whether candidate names/classes are plausible for the routed plant, tissue, polarity, and literature rule package.",
        90 if len(plant_plausibility) >= 2 else 25,
        plant_plausibility[:4],
        [] if len(plant_plausibility) >= 2 else ["plant/tissue plausibility gate output missing"],
        "Run build_plant_tissue_plausibility_gate.py after route, literature targets, and candidate evidence matrix exist.",
    )
    add_method(
        rows,
        "peak_coelution_isomer_gate",
        "Audit coelution, shoulder/neighbor dominance, MS1-MS2 linkage, same-m/z multi-RT isomers, and fragment support.",
        90 if len(peak_coelution_isomer) >= 2 else 25,
        peak_coelution_isomer[:4],
        [] if len(peak_coelution_isomer) >= 2 else ["peak coelution/isomer gate output missing"],
        "Run build_peak_coelution_isomer_gate.py before final promotion or human-table comparison.",
    )
    add_method(
        rows,
        "standards_and_dad_pda",
        "Use authentic standards for Level 1 confirmation and DAD/PDA lambda max as orthogonal support.",
        90 if standards and dad_pda else (35 if standards or dad_pda else (20 if pda_dad_availability else 5)),
        standards[:4] + dad_pda[:4] + pda_dad_availability[:4],
        ["no standards and/or no DAD/PDA evidence"] if not (standards and dad_pda) else [],
        "Provide standards for Level 1. If pda_dad_availability shows no UV channel, lambda max cannot be generated from MS-only data.",
    )
    add_method(
        rows,
        "final_evidence_matrix_and_reporting",
        "Build evidence matrix, count ladder, curation-gap audit, and main/review/do-not-report tables from the full candidate universe.",
        90 if workflow_manifest and final_tables and isotope_adduct else (80 if workflow_manifest and final_tables else (45 if workflow_manifest else 20)),
        workflow_manifest[:4] + final_tables[:6] + isotope_adduct[:3],
        []
        if workflow_manifest and final_tables and isotope_adduct
        else ["final tables, workflow manifest, or isotope/adduct grouping missing/outdated"],
        "Rebuild final tables from the MS-DIAL feature-linked universe with EIC and isotope/adduct group columns.",
    )

    required_rows = [row for row in rows if row["status"] != "not_used_optional"]
    average_score = round(sum(int(row["completeness_score"]) for row in rows) / len(rows), 1) if rows else 0
    required_average = round(sum(int(row["completeness_score"]) for row in required_rows) / len(required_rows), 1) if required_rows else 0
    complete_count = sum(1 for row in rows if row["status"] == "complete")
    usable_count = sum(1 for row in rows if row["status"] in {"complete", "usable_partial"})
    return {
        "analysis_dir": str(analysis_dir),
        "tools_dir": str(tools_dir or ""),
        "method_count": len(rows),
        "complete_count": complete_count,
        "usable_or_complete_count": usable_count,
        "average_score_all_methods": average_score,
        "average_score_required_methods": required_average,
        "rows": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit method execution completeness against official LC-MS/MS workflow expectations.")
    parser.add_argument("--analysis-dir", required=True, type=Path)
    parser.add_argument("--tools-dir", type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()

    report = build_report(args.analysis_dir, args.tools_dir)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "method_execution_completeness.json").write_text(
        json.dumps(report, ensure_ascii=True, indent=2),
        encoding="utf-8",
    )
    write_csv(args.out_dir / "method_execution_completeness.csv", report["rows"])
    print(json.dumps({key: report[key] for key in report if key != "rows"}, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
