"""Local MS1/MS2 screening with a source-count-adaptive fragment threshold.

This is a group screening rule, never an exact-identity or publication gate.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import sys
import threading
import uuid
from time import perf_counter
from bisect import bisect_left, bisect_right
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
from run_final_lcmsms_pipeline import require_file, run_step, validate_agent_state, validate_entry_gate_manifest
from progress_io import ProgressWriter
from literature_screening_policy import (literature_gate_reason, check_library_snapshot,
                                        required_fragment_matches, declared_fragment_count_reason)
from review_group_evidence import QUALITY_FIELDS, FEATURE_FIELDS, selective_eic_review, annotate_quality, feature_inventory, verify_feature_links
from reporting_contract import REPORT_FIELDS, POLICY_VERSION, annotate_reporting, is_retraceable
from optical_channel_review import FIELDS as OPTICAL_FIELDS

EXCLUDED_MODULES = ["target_backsearch", "target_eic_rescue", "mzmine_crosscheck", "sirius_structure_prediction", "fragmentation_rule_prediction", "pubchem_online", "literature_online", "dad_pda", "vendor_xic", "paper_identity_promotion", "manuscript_generation", "tool_retry_controller"]
FIELDS = ["candidate_id", "feature_id", "candidate_name", "match_source", "reference_id", "reference_file", "reference_sha256", "source_location", "doi", "rt_min", "precursor_mz", "reference_precursor_mz", "ms1_error_da", "ms1_error_ppm", "ms2_matched_count", "ms2_error_mean_abs_da", "ms2_error_max_abs_da", "ms2_pairs_json", "matched_fragments", "reference_fragments", "top_ms2_fragments", "polarity", "reference_polarity", "adduct", "reference_adduct", "formula", "inchikey", "review_flags", "screening_status", "mgf_link_status", "ms2_scan_id", "substance_literature_tentative_name", "substance_literature_candidate", "substance_literature_doi", "substance_literature_precursor_mz", "substance_literature_shared_fragment_count", "substance_literature_matched_fragments", "substance_literature_fragments", "substance_literature_source_location", "substance_literature_distribution_scope"]


REFERENCE_METADATA = ['article_title', 'journal', 'year', 'reference_url', 'pmcid', 'table_id', 'table_row_index', 'table_caption', 'library_version', 'evidence_review_status', 'precursor_mass_role', 'fragment_semantics', 'source_precursor_raw', 'source_fragments_raw', 'reference_formula_type', 'source_ionic_formula', 'xml_sha256', 'review_record_sha256', 'source_component_type', 'source_prose_quote', 'source_document_path', 'source_document_sha256', 'source_image_path', 'source_image_sha256', 'source_component_review_file', 'source_specimen_material']
FIELDS += REFERENCE_METADATA + ["all_ms2_fragments", "ms2_fragment_source"]
FIELDS += ["reference_fragment_count", "required_fragment_matches", "fragment_match_summary",
           "fragment_evidence_level", "fragment_evidence_label", "unmatched_reference_fragments"]
FIELDS += QUALITY_FIELDS
FIELDS += [f for f in REPORT_FIELDS if f not in FIELDS]
FIELDS += [f for f in OPTICAL_FIELDS if f not in FIELDS]


def numeric(value):
    try:
        result = float(str(value).strip().split()[0])
        return result if math.isfinite(result) else None
    except (ValueError, IndexError, TypeError):
        return None


def first(row, *keys):
    return next((str(row.get(k, "") or "").strip() for k in keys if str(row.get(k, "") or "").strip()), "")


def read_csv(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def write_csv(path, rows, fields=FIELDS):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def file_hash(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def masses(text):
    # Intensity after ':' is not another m/z. Duplicate m/z is one fragment.
    out = set()
    for token in re.split(r"[;,\s]+", str(text or "")):
        if ":" in token:
            intensity = numeric(token.split(":", 1)[1])
            if intensity is None or intensity <= 0:
                continue
        value = numeric(token.split(":", 1)[0])
        if value is not None and value > 0:
            out.add(round(value, 8))
    return sorted(out)


def polarity(value):
    raw = str(value or "").strip().upper()
    if raw in {"POS", "POSITIVE", "+"} or (raw.startswith("[M") and raw.endswith("+")):
        return "POS"
    if raw in {"NEG", "NEGATIVE", "-"} or (raw.startswith("[M") and raw.endswith("-")):
        return "NEG"
    return ""


def adduct(value):
    return re.sub(r"[^A-Z0-9+-]", "", str(value or "").upper())


def fragment_pairs(observed, reference, tolerance):
    """Maximum-cardinality monotone matching, then minimum total absolute error.

    Both arrays must contain unique sorted masses. No observed/reference peak
    can be counted twice. For one-dimensional interval matching an optimum
    exists without crossing pairs, so dynamic programming is exact.
    """
    observed, reference = sorted(set(observed)), sorted(set(reference))
    if not observed or not reference:
        return []
    if len(observed) * len(reference) <= 400:
        return _fragment_pairs_dp(observed, reference, tolerance)
    # Remove only vertices with no permissible edge. The common case has
    # isolated one-to-one pairs and needs no quadratic score/action matrices.
    limit = tolerance + 1e-10
    active_observed, active_reference, isolated = [], set(), []
    unique_targets, unambiguous = set(), True
    for obs in observed:
        left = bisect_left(reference, math.nextafter(obs - limit, -math.inf))
        right = bisect_right(reference, math.nextafter(obs + limit, math.inf))
        neighbors = [j for j in range(left, right) if abs(obs - reference[j]) <= limit]
        if not neighbors:
            continue
        active_observed.append(obs)
        active_reference.update(neighbors)
        if len(neighbors) != 1 or neighbors[0] in unique_targets:
            unambiguous = False
        else:
            unique_targets.add(neighbors[0])
            isolated.append((obs, reference[neighbors[0]]))
    if unambiguous:
        return [_fragment_pair(obs, ref) for obs, ref in isolated]
    observed = active_observed
    reference = [reference[j] for j in sorted(active_reference)]
    return _fragment_pairs_dp(observed, reference, tolerance)


def _fragment_pairs_dp(observed, reference, tolerance):
    n, m = len(observed), len(reference)
    scores = [[(0, 0.0)] * (m + 1) for _ in range(n + 1)]
    actions = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            best, action = scores[i - 1][j], 1
            if scores[i][j - 1] > best:
                best, action = scores[i][j - 1], 2
            error = abs(observed[i - 1] - reference[j - 1])
            if error <= tolerance + 1e-10:
                previous = scores[i - 1][j - 1]
                candidate = (previous[0] + 1, previous[1] - error)
                if candidate > best:
                    best, action = candidate, 3
            scores[i][j], actions[i][j] = best, action
    pairs, i, j = [], n, m
    while i and j:
        action = actions[i][j]
        if action == 3:
            obs, ref = observed[i - 1], reference[j - 1]
            pairs.append(_fragment_pair(obs, ref))
            i, j = i - 1, j - 1
        elif action == 1:
            i -= 1
        else:
            j -= 1
    return pairs[::-1]


def _fragment_pair(obs, ref):
    return {"observed_mz": obs, "reference_mz": ref, "error_da": round(obs - ref, 8), "error_ppm": round((obs - ref) / ref * 1e6, 4)}


def unmatched_rows(features, matches, skipped):
    """Same order/reasons as before, with one index construction per run."""
    matched_ids = {row["feature_id"] for row in matches}
    skipped_reason = {}
    for row in skipped:
        skipped_reason.setdefault(row["feature_id"], row["reason"])
    result = []
    for feature in features:
        feature_id = first(feature, "feature_id")
        if feature_id not in matched_ids:
            result.append({"feature_id": feature_id, "reason": skipped_reason.get(feature_id, "no_reference_passed_group_rule")})
    return result


def feature_progress_monitor(folder, correlation_id, progress, stopped):
    labels = {"load_ms1": "读取MS1", "noise_and_ms1_filter": "估计噪声", "standard_feature_detection": "标准找峰", "high_recall_feature_detection": "高召回找峰", "export_features_eic_deferred": "导出全部特征（峰形未核验）", "complete": "找峰完成"}
    last = None
    while not stopped.wait(.5):
        try:
            payload = json.loads((folder / "openms_progress.json").read_text(encoding="utf-8"))
            if payload.get("execution_id") != correlation_id:
                continue
            marker = (payload.get("stage"), payload.get("completed"), payload.get("features"))
            if marker == last:
                continue
            last = marker
            message = labels.get(payload.get("stage"), str(payload.get("stage", "找峰")))
            if payload.get("features") is not None:
                message += f"：{payload.get('completed', 0)}/{payload['features']}"
            progress("feature_detection", "running", message)
        except (OSError, ValueError, TypeError):
            continue


def load_mgf_references(path):
    # Do not inherit the legacy parser's >=3-peak or cosine gate.
    rows, meta, peaks = [], {}, []
    in_block, ordinal = False, 0
    with path.open(encoding="utf-8-sig", errors="replace") as handle:
        for raw in handle:
            line = raw.strip()
            if line.upper() == "BEGIN IONS":
                meta, peaks, in_block = {}, [], True
            elif line.upper() == "END IONS" and in_block:
                ordinal += 1
                rows.append({"precursor_mz": first(meta, "PEPMASS"), "fragments": ";".join(str(v) for v in peaks), "compound_name": first(meta, "NAME", "TITLE"), "polarity": first(meta, "IONMODE", "POLARITY"), "adduct": first(meta, "ADDUCT", "PRECURSORTYPE", "ION"), "formula": first(meta, "FORMULA", "MOLECULAR_FORMULA"), "inchikey": first(meta, "INCHIKEY"), "reference_id": first(meta, "SPECTRUMID", "ACCESSION", "TITLE") or f"block:{ordinal}", "source_location": f"MGF block {ordinal}"})
                in_block = False
            elif in_block and "=" in line:
                key, value = line.split("=", 1)
                meta[key.upper()] = value
            elif in_block:
                tokens = line.split()
                if len(tokens) >= 2 and numeric(tokens[0]) is not None and (numeric(tokens[1]) or 0) > 0:
                    peaks.append(numeric(tokens[0]))
    return rows


def load_references(public_files, literature_files, fragment_da=.06):
    refs, sources, seen_files = [], [], set()
    for kind, files in (("public", public_files), ("literature", literature_files)):
        for path in files:
            key = (kind, str(path.resolve()).casefold())
            if key in seen_files:
                continue
            seen_files.add(key)
            require_file(path, f"selected_{kind}_library")
            if kind == 'literature':
                check_library_snapshot(path, require_manifest=True)
            sha = file_hash(path)
            rows = load_mgf_references(path) if kind == "public" else read_csv(path)
            accepted = 0
            excluded = []
            for ordinal, row in enumerate(rows, 1):
                reason = literature_gate_reason(row) if kind == 'literature' else ''
                if reason:
                    excluded.append({'reference_id': first(row, 'source_id', 'evidence_id'), 'reason': reason})
                    continue
                mz = numeric(first(row, "precursor_mz", "target_mz"))
                fragments = masses(first(row, "fragments", "diagnostic_ms2", "ms2_fragments"))
                if mz is None or mz <= 0:
                    excluded.append({'reference_id': first(row, 'source_id', 'evidence_id'), 'reason': 'invalid_reference_precursor'})
                    continue
                fragments = [v for v in fragments if abs(v - mz) > fragment_da]
                count_reason = declared_fragment_count_reason(row, len(fragments))
                if not fragments or count_reason:
                    excluded.append({'reference_id': first(row, 'source_id', 'evidence_id'), 'reason': count_reason or 'no_unique_reference_product_ions'})
                    continue
                refs.append({**row, "precursor_mz": mz, "fragment_masses": fragments, "match_source": kind, "reference_file": str(path.resolve()), "reference_sha256": sha, "reference_id": first(row, "reference_id", "evidence_id", "source_id") or f"row:{ordinal}", "source_location": first(row, "source_location", "source_table", "table_id") or f"CSV row {ordinal + 1}"})
                accepted += 1
            sources.append({"kind": kind, "path": str(path.resolve()), "sha256": sha, "input_rows": len(rows), "usable_rows": accepted, 'excluded_rows': excluded, 'literature_policy': 'source_checked_only' if kind == 'literature' else 'public_spectrum'})
    refs.sort(key=lambda r: r["precursor_mz"])
    return refs, sources


def rank_key(row):
    return (-int(row["ms2_matched_count"]), abs(float(row["ms1_error_ppm"])), float(row["ms2_error_mean_abs_da"]), row["feature_id"], row["reference_file"], row["reference_id"])


def detailed_unmatched(features, matches, skipped, refs, ppm, fragment_da, sample_polarity):
    result = unmatched_rows(features, matches, skipped)
    by_id = {first(f,'feature_id','feature_id_audit'):f for f in features}
    masses_index = [r['precursor_mz'] for r in refs]
    for row in result:
        row['reason_detail'] = row['reason']
        if row['reason'] != 'no_reference_passed_group_rule':
            continue
        feature = by_id[row['feature_id']]
        mz = numeric(first(feature,'feature_mz','mz','precursor_mz','observed_mz'))
        if mz is None:
            row['reason_detail']='invalid_ms1_mz';continue
        e=ppm/1e6
        candidates=refs[bisect_left(masses_index,mz/(1+e)-1e-9):bisect_right(masses_index,mz/(1-e)+1e-9)]
        candidates=[r for r in candidates if abs((mz-r['precursor_mz'])/r['precursor_mz']*1e6)<=ppm+1e-7]
        row['reference_rows_in_ms1_window']=len(candidates)
        if not candidates:
            row['reason_detail']='no_enabled_reference_precursor_within_ppm';continue
        query_pol=polarity(first(feature,'polarity','ion_mode')) or sample_polarity
        candidates=[r for r in candidates if polarity(first(r,'polarity','ion_mode','adduct')) in {'',query_pol}]
        if not candidates:
            row['reason_detail']='reference_polarity_conflict';continue
        query_adduct=first(feature,'adduct')
        candidates=[r for r in candidates if not query_adduct or not first(r,'adduct') or adduct(query_adduct)==adduct(first(r,'adduct'))]
        if not candidates:
            row['reason_detail']='reference_adduct_conflict';continue
        row['reason_detail']='insufficient_unique_ms2_fragment_matches'
    return result


def match_rows(features, refs, ppm, fragment_da, sample_polarity):
    if not math.isfinite(ppm) or not 0 < ppm < 1e6 or not math.isfinite(fragment_da) or fragment_da <= 0:
        raise ValueError('matching_tolerances_must_be_finite_positive')
    refs = sorted(refs, key=lambda row: row['precursor_mz'])
    precursor_index = [row["precursor_mz"] for row in refs]
    output, skipped, evaluated = [], [], 0
    for feature in features:
        feature_id = first(feature, "feature_id", "feature_id_audit")
        if feature.get("mgf_link_status") != "linked_ms2":
            skipped.append({"feature_id": feature_id, "reason": first(feature, "mgf_link_status") or "missing_verified_ms2_link"})
            continue
        mz = numeric(first(feature, "feature_mz", "mz", "precursor_mz", "observed_mz"))
        if mz is None or mz <= 0:
            skipped.append({"feature_id": feature_id, "reason": "invalid_ms1_mz"})
            continue
        # An explicitly empty full spectrum must not fall back to a stale preview.
        fragment_source = "all_ms2_fragments" if "all_ms2_fragments" in feature else "top_ms2_fragments"
        observed = [v for v in masses(feature.get(fragment_source, "")) if abs(v - mz) > fragment_da]
        if not observed:
            skipped.append({"feature_id": feature_id, "reason": "no_usable_unique_ms2_fragments"})
            continue
        epsilon = ppm / 1e6
        lo = bisect_left(precursor_index, mz / (1 + epsilon) - 1e-9)
        hi = bisect_right(precursor_index, mz / (1 - epsilon) + 1e-9)
        for ref in refs[lo:hi]:
            evaluated += 1
            ref_mz = ref["precursor_mz"]
            error_ppm = (mz - ref_mz) / ref_mz * 1e6
            if abs(error_ppm) > ppm + 1e-7:
                continue  # No absolute-Da rescue in the group rule.
            query_polarity = polarity(first(feature, "polarity", "ion_mode")) or sample_polarity
            if query_polarity != sample_polarity:
                continue
            ref_polarity = polarity(first(ref, "polarity", "ion_mode", "adduct"))
            if ref_polarity and ref_polarity != query_polarity:
                continue
            query_adduct, ref_adduct = first(feature, "adduct"), first(ref, "adduct")
            if query_adduct and ref_adduct and adduct(query_adduct) != adduct(ref_adduct):
                continue
            reference = sorted({v for v in ref["fragment_masses"] if math.isfinite(v) and v > 0 and abs(v - ref_mz) > fragment_da})
            required = required_fragment_matches(len(reference))
            if required is None or declared_fragment_count_reason(ref, len(reference)):
                continue
            pairs = fragment_pairs(observed, reference, fragment_da)
            if len(pairs) < required:
                continue
            errors = [abs(pair["error_da"]) for pair in pairs]
            name = first(ref, "compound_name", "name", "candidate_name") or "unnamed_reference"
            doi = first(ref, "doi", "DOI", "source_doi")
            flags = [flag for flag, condition in (("reference_polarity_unreported", not ref_polarity), ("adduct_comparison_unavailable", not query_adduct or not ref_adduct), ("literature_doi_unreported", ref["match_source"] == "literature" and not doi)) if condition]
            if feature.get("mgf_link_flags"):
                flags.append("link_metadata:" + feature["mgf_link_flags"])
            if fragment_source == "top_ms2_fragments":
                flags.append("legacy_top_ms2_only_full_spectrum_unavailable")
            if first(feature, "peak_shape") in {"", "not_evaluated"}:
                flags.append("eic_peak_shape_not_verified")
            if ref["match_source"] == "literature":
                flags.append("literature_partial_ms_evidence_not_reference_spectrum")
                precision = first(ref, "precursor_precision_status")
                flags.append("reported_precursor_precision:" + (precision or "unreported"))
            single = len(reference) == 1
            if single:
                flags.append('single_fragment_support_not_unique_identity')
            if name.casefold() in {'unidentified','unknown','unnamed_reference','not identified','unidentified compound'}:
                flags.append('unnamed_reference_no_identity')
            candidate_id = hashlib.sha256(f"{feature_id}|{ref['reference_sha256']}|{ref['reference_id']}|{ref['source_location']}".encode()).hexdigest()[:24]
            matched = "; ".join(f"{p['observed_mz']:.6f} -> {p['reference_mz']:.6f} ({p['error_da']:+.6f} Da)" for p in pairs)
            row = {"candidate_id": candidate_id, "feature_id": feature_id, "candidate_name": name, "match_source": ref["match_source"], "reference_id": ref["reference_id"], "reference_file": ref["reference_file"], "reference_sha256": ref["reference_sha256"], "source_location": ref["source_location"], "doi": doi, "rt_min": first(feature, "feature_rt", "rt_min", "feature_rt_apex_min"), "precursor_mz": f"{mz:.8f}", "reference_precursor_mz": f"{ref_mz:.8f}", "ms1_error_da": f"{mz - ref_mz:+.8f}", "ms1_error_ppm": f"{error_ppm:+.4f}", "ms2_matched_count": len(pairs), "ms2_error_mean_abs_da": f"{sum(errors) / len(errors):.8f}", "ms2_error_max_abs_da": f"{max(errors):.8f}", "ms2_pairs_json": json.dumps(pairs, ensure_ascii=False), "matched_fragments": matched, "reference_fragments": "; ".join(f"{v:.6f}" for v in reference), "top_ms2_fragments": first(feature, "top_ms2_fragments"), "polarity": query_polarity, "reference_polarity": ref_polarity, "adduct": query_adduct, "reference_adduct": ref_adduct, "formula": first(ref, "formula", "molecular_formula"), "inchikey": first(ref, "inchikey"), "review_flags": ";".join(flags), "screening_status": "group_ms1_two_fragment_screening_only", "mgf_link_status": feature["mgf_link_status"], "ms2_scan_id": first(feature, "ms2_scan_id", "linked_mgf_scan"), "substance_literature_tentative_name": name, "substance_literature_candidate": name, "substance_literature_doi": doi, "substance_literature_precursor_mz": f"{ref_mz:.8f}", "substance_literature_shared_fragment_count": len(pairs), "substance_literature_matched_fragments": matched, "substance_literature_fragments": "; ".join(f"{v:.6f}" for v in reference), "substance_literature_source_location": ref["source_location"], "substance_literature_distribution_scope": first(ref, "distribution_scope")}
            row.update({key: first(ref, key) for key in REFERENCE_METADATA})
            row.update({"screening_status": "group_ms1_adaptive_fragment_screening_only",
                        "reference_fragment_count": len(reference), "required_fragment_matches": required,
                        "fragment_match_summary": f"{len(pairs)}/{len(reference)}",
                        "fragment_evidence_level": "single_fragment_support" if single else "multiple_fragment_support",
                        "fragment_evidence_label": "单碎片支持" if single else "多碎片支持",
                        "unmatched_reference_fragments": '; '.join(f'{v:.6f}' for v in reference if v not in {p['reference_mz'] for p in pairs})})
            row.update({"all_ms2_fragments": feature.get("all_ms2_fragments", ""),
                        "ms2_fragment_source": fragment_source})
            output.append(row)
    output.sort(key=rank_key)
    return output, skipped, evaluated


def prepare_optical_input(args, progress):
    """Export before large feature tables are loaded, keeping the native reader lightweight."""
    if not args.optical_from_wiff:return {'status':'not_supplied'},None
    progress('optical_review','running','通过原厂接口读取实际波长及完整光学点；不使用GUI')
    from run_analyst_com_dad_export import export_dad_traces,parse_wavelengths
    from ms_data_validation import source_fingerprints
    raw=args.optical_raw_file or args.raw_file
    try:
        before=source_fingerprints(raw)
        exported=export_dad_traces(raw,args.out_dir/'optical_channels',parse_wavelengths(args.dad_wavelengths),width_nm=1.,timeout_seconds=45)
        if source_fingerprints(raw)!=before:raise ValueError('optical_source_changed_during_read')
        if exported.get('status')=='complete_vendor_com_dad_export':
            args.dad_chromatogram=Path(exported['dad_chromatogram_csv'])
            return {'status':'available_for_review'},before
        return {'status':'unavailable','export_status':exported.get('status'),
                'reason':exported.get('bridge_block_reason') or exported.get('block_reason') or exported.get('error','')},None
    except Exception as exc:
        return {'status':'unavailable','reason':str(exc)},None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("analysis-dir", "out-dir", "agent-state", "entry-gate-manifest", "raw-file", "mgf"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--mzml", type=Path)
    parser.add_argument("--feature-table", type=Path)
    parser.add_argument("--feature-ms2-link-audit", type=Path)
    parser.add_argument("--polarity", choices=["POS", "NEG"], required=True)
    parser.add_argument("--match-sources", default="public,literature")
    parser.add_argument("--execution-id", default="standalone")
    parser.add_argument("--public-msms-libraries", nargs="*", type=Path, default=[])
    parser.add_argument("--literature-ms-evidence", type=Path, default=SCRIPTS.parent / "resources/literature_ms_evidence_v4/literature_ms_evidence.csv")
    parser.add_argument("--private-literature-ms-evidence", nargs="*", type=Path, default=[])
    parser.add_argument("--ppm", type=float, default=10)
    parser.add_argument("--fragment-tolerance-da", type=float, default=.06)
    parser.add_argument("--rt-tolerance-min", type=float, default=.20)
    parser.add_argument("--openms-noise-threshold-int", type=float)
    parser.add_argument('--conversion-manifest', type=Path)
    parser.add_argument('--target-classes', default='all')
    parser.add_argument('--dad-chromatogram', type=Path)
    parser.add_argument('--dad-wavelengths', default='280,520')
    parser.add_argument('--optical-time-offset-min', type=float)
    parser.add_argument('--optical-from-wiff',action='store_true')
    parser.add_argument('--optical-raw-file',type=Path)
    args = parser.parse_args()
    if args.optical_from_wiff and args.dad_chromatogram:
        parser.error('Select a single optical source: WIFF or CSV')
    body_started = perf_counter()
    progress_writer = ProgressWriter(args.out_dir / "group_progress.json")
    stage_seconds = {}
    selected = set(args.match_sources.split(","))
    if not selected or not selected <= {"public", "literature"}:
        parser.error("Select public and/or literature; no implicit fallback route")
    if not math.isfinite(args.ppm) or not 0 < args.ppm < 1e6 or not math.isfinite(args.fragment_tolerance_da) or args.fragment_tolerance_da <= 0 or not math.isfinite(args.rt_tolerance_min) or args.rt_tolerance_min <= 0:
        parser.error("Tolerances must be finite and positive")
    validate_agent_state(args.agent_state, args.entry_gate_manifest)
    validate_entry_gate_manifest(args.entry_gate_manifest, args.polarity, args.raw_file, allow_screening=True)
    from ms_data_validation import source_fingerprints
    raw_sources=source_fingerprints(args.raw_file) if args.raw_file else {}
    require_file(args.mgf, "current_sample_mgf")
    validation_started=perf_counter()
    input_integrity = {'status':'not_evaluated_no_mzml_supplied'}
    metadata_path=None
    if args.mzml:
        from ms_data_validation import validate_pair
        metadata_path=args.out_dir/'validated_ms2_metadata.json'
        input_integrity = validate_pair(args.mzml,args.mgf,args.polarity,metadata_path=metadata_path)
    stage_seconds['input_integrity']=perf_counter()-validation_started
    data_scope = None
    if args.conversion_manifest:
        from partial_ms_conversion import conversion_context
        data_scope = conversion_context(args.conversion_manifest, args.mzml, args.mgf)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    def progress(stage, status, message):
        progress_writer.publish({"execution_id": args.execution_id, "stage": stage, "status": status, "message": message})
    optical_started=perf_counter()
    optical_summary,optical_raw_hashes=prepare_optical_input(args,progress)
    stage_seconds['optical_input']=perf_counter()-optical_started
    progress("load_libraries", "running", "仅加载所选本地库")
    stage_started = perf_counter()
    if "public" in selected and not args.public_msms_libraries:
        raise SystemExit("blocked_selected_public_library_not_configured")
    refs, sources = load_references(args.public_msms_libraries if "public" in selected else [], [args.literature_ms_evidence, *args.private_literature_ms_evidence] if "literature" in selected else [], args.fragment_tolerance_da)
    stage_seconds["load_libraries"] = perf_counter() - stage_started
    for kind in selected:
        if not any(ref["match_source"] == kind for ref in refs):
            raise SystemExit(f"blocked_selected_{kind}_library_has_no_usable_ms_rows")
    args.out_dir.mkdir(parents=True, exist_ok=True)
    steps = []
    link_audit = args.feature_ms2_link_audit
    if link_audit is None:
        table = args.feature_table
        if table is None:
            if args.mzml is None:
                raise SystemExit("blocked_missing_mzml_for_feature_detection")
            require_file(args.mzml, "mzml")
            folder = args.out_dir / "01_openms_feature_detection"
            progress("feature_detection", "running", "从当前样品找色谱峰")
            stage_started = perf_counter()
            command = [sys.executable, str(SCRIPTS / "extract_openms_feature_table.py"), "--mzml", str(args.mzml), "--out-dir", str(folder), "--defer-eic-quality", "--skip-featurexml"]
            correlation_id = uuid.uuid4().hex
            command += ["--execution-id", correlation_id]
            if args.openms_noise_threshold_int is not None:
                command += ["--noise-threshold-int", str(args.openms_noise_threshold_int)]
            stopped = threading.Event()
            monitor = threading.Thread(target=feature_progress_monitor, args=(folder, correlation_id, progress, stopped), daemon=True)
            monitor.start()
            try:
                steps.append(run_step(command, folder, "feature_detection"))
            finally:
                stopped.set()
                monitor.join()
            stage_seconds["feature_detection"] = perf_counter() - stage_started
            table = folder / "openms_features_standard.csv"
        require_file(table, "feature_table")
        folder = args.out_dir / "01a_feature_mgf_ms2_link_audit"
        progress("feature_ms2_linkage", "running", "关联MS1特征与MS2谱，保留冲突标记")
        stage_started = perf_counter()
        link_command=[sys.executable, str(SCRIPTS / "link_feature_table_to_mgf.py"), "--feature-table", str(table), "--mgf", str(args.mgf), "--out-dir", str(folder), "--ppm-tolerance", str(args.ppm), "--mz-abs-tolerance", "0", "--rt-tolerance-min", str(args.rt_tolerance_min), "--min-fragments", "1", '--sample-polarity',args.polarity]
        if metadata_path:link_command+=['--mzml-metadata',str(metadata_path)]
        steps.append(run_step(link_command, folder, "feature_ms2_linkage"))
        link_audit = folder / "feature_mgf_ms2_link_audit.csv"
        stage_seconds["feature_ms2_linkage"] = perf_counter() - stage_started
    require_file(link_audit, "feature_ms2_link_audit")
    features = read_csv(link_audit)
    gap_excluded = []
    if data_scope and data_scope['partial_data']:
        from partial_ms_conversion import split_gap_features
        features, gap_excluded = split_gap_features(features, data_scope['gap_intervals'])
        write_csv(args.out_dir / 'features_excluded_at_data_gaps.csv', gap_excluded,
                  ['feature_id', 'feature_rt_start_min', 'feature_rt_end_min', 'exclusion_reason'])
    progress("local_ms_matching", "running", "按MS1误差和独立MS2碎片比对所选本地库")
    stage_started = perf_counter()
    matches, skipped, evaluated = match_rows(features, refs, args.ppm, args.fragment_tolerance_da, args.polarity)
    stage_seconds['local_ms_matching']=perf_counter()-stage_started
    quality_started=perf_counter()
    progress('quality_review','running','复核命中特征的实测EIC及碎片强度；不生成全量图片')
    matched_ids={r['feature_id'] for r in matches}
    selected_features={f['feature_id']:f for f in features if f['feature_id'] in matched_ids}
    if metadata_path:
        verified_metadata=json.loads(metadata_path.read_text(encoding='utf-8'))['ms2']
        verify_feature_links(selected_features,args.mgf,verified_metadata)
    eic=selective_eic_review(selected_features,args.mzml,args.ppm,
        lambda scans,count:progress('quality_review','running',f'EIC复核：已读{scans}个MS1扫描，{count}个特征'))
    annotate_quality(matches,selected_features,eic,args.target_classes)
    for row in matches:
        linked=selected_features[row['feature_id']]
        ids=dict(re.findall(r'(sample|period|cycle|experiment)=(\d+)',row['ms2_scan_id']))
        raw_path=str(args.raw_file.resolve()) if args.raw_file else ''
        row.update(reporting_policy_version=POLICY_VERSION,raw_file=raw_path,
            raw_file_sha256=raw_sources.get(raw_path,''),
            raw_scan_file_sha256=raw_sources.get(raw_path+'.scan',''),
            mzml_file=str(args.mzml.resolve()) if args.mzml else '',
            traceability_status='linked_to_validated_conversion' if metadata_path and raw_sources else 'unverified',
            raw_sample_index=ids.get('sample',''),raw_period=ids.get('period',''),
            raw_cycle=ids.get('cycle',''),raw_experiment=ids.get('experiment',''),
            ms2_precursor_mz=linked.get('ms2_precursor_mz') or linked.get('linked_mgf_precursor_mz',''))
    if optical_summary['status']=='unavailable':
        for row in matches:row['optical_review_status']='unavailable_no_optical_support_claimed'
    if args.dad_chromatogram:
        from optical_channel_review import review_optical
        try:
            optical_summary=review_optical(matches,args.dad_chromatogram,args.dad_wavelengths,args.optical_time_offset_min)
            optical_summary['source_mode']='vendor_wiff_dense_export' if args.optical_from_wiff else 'user_supplied_csv'
            if optical_raw_hashes:optical_summary['source_raw_hashes']=optical_raw_hashes
        except (OSError,ValueError) as exc:
            optical_summary={'status':'unavailable','reason':str(exc)}
            for row in matches:row['optical_review_status']='unavailable_no_optical_support_claimed'
    unmatched = detailed_unmatched(features,matches,skipped,refs,args.ppm,args.fragment_tolerance_da,args.polarity)
    stage_seconds['quality_review']=perf_counter()-quality_started
    result_fields = FIELDS
    if data_scope and data_scope['partial_data']:
        result_fields = FIELDS + ['analysis_data_scope', 'excluded_scan_count', 'excluded_cycle_count']
        for row in matches:
            row.update(analysis_data_scope='partial_data_screening',
                       excluded_scan_count=data_scope['excluded_spectra'],
                       excluded_cycle_count=data_scope['excluded_cycles'])
            row['review_flags'] = (row.get('review_flags', '') + ';partial_data_excluded_cycles').strip(';')
    stage_started = perf_counter()
    annotate_reporting(matches)
    retraceable=[r for r in matches if is_retraceable(r)]
    if args.raw_file and source_fingerprints(args.raw_file)!=raw_sources:
        raise ValueError('raw_source_changed_during_analysis')
    if args.mzml:
        from ms_data_validation import digest
        if digest(args.mzml)!=input_integrity['mzml_sha256'] or digest(args.mgf)!=input_integrity['mgf_sha256']:
            raise ValueError('input_changed_during_analysis')
    write_csv(args.out_dir / "group_ms_matches.csv", matches, result_fields)
    write_csv(args.out_dir / "final_master_evidence_table.csv", retraceable, result_fields)
    write_csv(args.out_dir / 'retraceable_candidates.csv',retraceable,result_fields)
    write_csv(args.out_dir / 'candidates_requiring_review.csv',[r for r in matches if not is_retraceable(r)],result_fields)
    write_csv(args.out_dir / "08b_review_priority_queue/review_priority_queue.csv", matches, result_fields)
    inventory=feature_inventory(features,matches,unmatched)
    for f in gap_excluded:
        inventory.append(dict(feature_id=f.get('feature_id',''),mz=first(f,'feature_mz','mz'),
            feature_rt_min=first(f,'feature_rt','rt_min'),reason='excluded_at_partial_data_gap',
            reason_detail=f.get('exclusion_reason','partial_data_gap'),quality_status='not_evaluated'))
    write_csv(args.out_dir / 'all_detected_features.csv',inventory,FEATURE_FIELDS)
    write_csv(args.out_dir / "unmatched_or_unusable_features.csv",[r for r in inventory if r['reason']!='matched'],FEATURE_FIELDS)
    write_csv(args.out_dir / 'quality_passed_candidates.csv',[r for r in matches if r['quality_status']=='pass'],result_fields)
    stage_seconds["write_result_tables"] = perf_counter() - stage_started
    manifest = {"status": "complete_group_ms_screening", "analysis_profile": "group_ms_match", "group_screening_complete": True, "final_reporting_allowed": False, "exact_identity_confirmed": False, "landing_blockers": [], "postflight_blockers": [], "steps": steps, "selected_sources": sorted(selected), "rule": {"ms1_ppm": args.ppm, "ms2_da": args.fragment_tolerance_da, "minimum_unique_fragments": 2, "precursor_peak_excluded": True, "sort": ["ms2_matched_count_desc", "absolute_ms1_ppm_asc", "mean_absolute_ms2_da_asc"]}, "feature_count": len(features), "matched_feature_count": len({r["feature_id"] for r in matches}), "match_rows": len(matches), "evaluated_reference_pairs": evaluated, "excluded_modules": EXCLUDED_MODULES, "sources": sources, "inputs": {"mgf": {"path": str(args.mgf.resolve()), "sha256": file_hash(args.mgf)}, "feature_ms2_link_audit": {"path": str(link_audit.resolve()), "sha256": file_hash(link_audit)}, "entry_gate": str(args.entry_gate_manifest)}, "statement": "Group screening candidates only; not exact chemical identity, standards validation, or publication clearance."}
    manifest["performance"] = {"stage_seconds": stage_seconds, "pipeline_body_seconds": perf_counter() - body_started, "includes_raw_conversion": False, "fragment_match_algorithm": "isolated_exact_pairs_or_pruned_exact_dynamic_programming"}
    manifest["peak_shape_quality_required_for_group_rule"] = False
    manifest['input_integrity']=input_integrity
    manifest['quality_review']={'policy':'measured_review_separate_from_numeric_matching',
        'eic_min_points':5,'eic_min_snr':3.,'fragment_relative_intensity_review_floor':.01,
        'status_counts':{s:sum(r['quality_status']==s for r in matches) for s in ('pass','review','fail','not_evaluated')},
        'vendor_quality_available':False}
    manifest['target_classes']=args.target_classes
    manifest['reporting_contract']={'version':POLICY_VERSION,'all_numeric_matches':len(matches),
        'retraceable_candidate_rows':len(retraceable),'retraceable_features':len({r['feature_id'] for r in retraceable}),
        'review_required_rows':len(matches)-len(retraceable),'exact_identity_confirmed':False,
        'local_apex_only':True,'unverified_apex_exported_as_blank':True,
        'source_fingerprints':raw_sources,'feature_link_revalidated_against_current_mgf':bool(metadata_path),
        'identity_policy':'tentative_or_competing_names_never_automatically_confirmed'}
    manifest['optical_review']=optical_summary
    if args.dad_chromatogram or args.optical_from_wiff:
        manifest['excluded_modules']=[name for name in EXCLUDED_MODULES if name!='dad_pda']
    manifest['all_detected_features_count']=len(inventory)
    manifest['unmatched_detailed_reasons']={reason:sum(r.get('reason_detail')==reason for r in unmatched) for reason in {r.get('reason_detail') for r in unmatched}}
    if data_scope:
        manifest['data_scope'] = {**data_scope, 'features_excluded_at_gaps': len(gap_excluded)}
        manifest['full_acquisition_complete'] = not data_scope['partial_data']
        import shutil
        for name in ('conversion_manifest.json', 'excluded_scans.csv', 'exclusion_plan.json'):
            source = args.conversion_manifest.parent / name
            shutil.copy2(source, args.out_dir / name)
    manifest['rule'].pop('minimum_unique_fragments')
    manifest['rule'].update({'policy_version': 'adaptive_source_fragment_count_v1',
                             'required_matched_fragments': 'min(2, reference_fragment_count)',
                             'minimum_reference_fragment_count': 1,
                             'single_fragment_is_candidate_only': True,
                             'reported_fragment_count_mismatch_blocks_matching': True})
    manifest['fragment_evidence_counts'] = {level: sum(row['fragment_evidence_level'] == level for row in matches)
        for level in ('single_fragment_support', 'multiple_fragment_support')}
    manifest["all_detected_features_preserved_before_ms2_conflict_check"] = True
    (args.out_dir / "final_pipeline_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    progress("group_results", "complete", f"筛查完成：{len(matches)} 条候选（非确证）")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
