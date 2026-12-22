"""Conservative result admission shared by analysis, UI and export.

This is a software reporting policy, not an experimentally validated identity
classifier. Numerical matches are retained irrespective of admission here.
"""
import math
from collections import defaultdict

POLICY_VERSION = 'bounded_peak_traceability_v1'
REPORT_FIELDS = ['reporting_policy_version', 'reporting_status', 'reporting_reasons',
                 'annotation_status', 'competing_candidate_count', 'exact_identity_confirmed',
                 'raw_file', 'raw_file_sha256', 'raw_scan_file_sha256', 'mzml_file',
                 'traceability_status', 'raw_sample_index', 'raw_period', 'raw_cycle',
                 'raw_experiment', 'ms2_precursor_mz']


def number(value):
    try:
        n = float(value)
        return n if math.isfinite(n) else None
    except (ValueError, TypeError):
        return None


def admission(row):
    """Recompute from evidence, never trust a persisted 'eligible' flag alone."""
    reasons = []
    if row.get('reporting_policy_version') != POLICY_VERSION:
        reasons.append('legacy_result_requires_recheck')
    if row.get('quality_status') != 'pass':
        reasons.append('peak_or_fragment_quality_not_passed')
    if row.get('eic_apex_verified') != 'yes':
        reasons.append('eic_apex_not_verified')
    start, end, apex, ms2 = (number(row.get(k)) for k in
                            ('feature_rt_start_min', 'feature_rt_end_min', 'eic_apex_rt_min', 'ms2_rt_min'))
    if None in (start, end, apex) or not start <= apex <= end:
        reasons.append('verified_apex_not_inside_feature_boundary')
    if None in (start, end, ms2) or not start <= ms2 <= end:
        reasons.append('ms2_not_inside_feature_boundary')
    if row.get('mgf_link_status') != 'linked_ms2' or not row.get('ms2_scan_id'):
        reasons.append('missing_unambiguous_ms2_scan')
    if row.get('traceability_status') != 'linked_to_validated_conversion' or not row.get('raw_file_sha256'):
        reasons.append('raw_source_traceability_not_verified')
    if not row.get('raw_file') or not row.get('mzml_file'):
        reasons.append('missing_sample_source_paths')
    if (number(row.get('ms2_supported_fragment_count')) or 0) < 2:
        reasons.append('fewer_than_two_supported_product_ions')
    if (number(row.get('reference_fragment_count')) or 0) < 2:
        reasons.append('single_fragment_reference_only')
    if row.get('manual_review_decision') in {'exclude','excluded'}:
        reasons.append('excluded_by_saved_manual_review')
    name = str(row.get('candidate_name') or '').strip().casefold()
    if name in {'', 'unknown', 'unidentified', 'unnamed_reference', 'not identified', 'unidentified compound'}:
        reasons.append('reference_does_not_supply_a_name')
    if row.get('analysis_data_scope') == 'partial_data_screening':
        reasons.append('partial_acquisition_requires_separate_review')
    return reasons


def is_retraceable(row):
    return not admission(row)


def annotate_reporting(rows):
    alternatives = defaultdict(set)
    for row in rows:
        # Missing structures stay distinct names; synonyms are never guessed.
        key = str(row.get('inchikey') or '').strip() or str(row.get('candidate_name') or '').strip().casefold()
        alternatives[row.get('feature_id')].add(key)
    for row in rows:
        count = len(alternatives[row.get('feature_id')])
        single = (number(row.get('reference_fragment_count')) or 0) < 2
        row.update(competing_candidate_count=count, exact_identity_confirmed='no',
                   annotation_status='single_fragment_candidate' if single else
                   'competing_tentative_candidates' if count > 1 else 'tentative_candidate')
        reasons = admission(row)
        row.update(reporting_status='review_required' if reasons else 'retraceable_peak_tentative_annotation',
                   reporting_reasons=';'.join(reasons))
    return rows
