"""Fail-closed eligibility for source-checked literature screening, not identity."""
import hashlib
import json
import math
import re
from pathlib import Path
SAFE_MASS_ROLES = {
    'explicit_observed_column',
    'reported_precursor_ion_column_observed_vs_calculated_not_explicit',
    'outside_parentheses_mass_distinguished_by_source_footnote',
    'separate_theoretical_column_present',
}
NON_TABLE_ROUTES = {
    'prose_reported_precursor_source_checked': ('prose', 'product_ions_in_source_checked_prose'),
    'prose_and_spectrum_observed_precursor_source_checked': ('spectrum_image', 'product_peaks_in_source_checked_spectrum_image'),
}
COMPONENT_BINDING_FIELDS = (
    'source_id', 'doi', 'pmcid', 'compound_name', 'precursor_mz', 'diagnostic_ms2',
    'polarity', 'adduct', 'source_component_type', 'precursor_mass_role', 'fragment_semantics',
    'source_location', 'xml_sha256', 'library_version', 'source_prose_quote',
    'source_document_path', 'source_document_sha256', 'source_image_path', 'source_image_sha256',
    'source_fulltext_path', 'source_specimen_material', 'collision_energy',
)


def required_fragment_matches(reference_count):
    """Adaptive screening threshold; zero products can never pass MS2."""
    if reference_count < 1:
        return None
    return min(2, reference_count)


def declared_fragment_count_reason(row, actual_count):
    """Do not turn an incomplete extraction into a one-fragment reference."""
    raw = str(row.get('source_independent_fragment_count', '') or '').strip()
    if not raw:
        return ''  # Legacy reviewed records predate this optional field.
    try:
        value = float(raw)
        if not math.isfinite(value) or not value.is_integer() or value < 1:
            return 'reference_reported_fragment_count_invalid'
        if int(value) != actual_count:
            return 'reference_reported_fragment_count_mismatch_requires_source_review'
    except (TypeError, ValueError):
        return 'reference_reported_fragment_count_invalid'
    return ''


def component_gate_reason(row):
    """New source types require a real, digest-bound review, not a status flag."""
    route = NON_TABLE_ROUTES.get(row.get('precursor_mass_role'))
    if not route or (row.get('source_component_type'), row.get('fragment_semantics')) != route:
        return 'literature_non_table_role_pair_conflict'
    if not row.get('source_prose_quote'):
        return 'literature_non_table_precursor_text_anchor_missing'
    if route[0] == 'spectrum_image' and not all(row.get(k) for k in
            ('source_document_path', 'source_image_path', 'source_document_sha256', 'source_image_sha256')):
        return 'literature_spectrum_document_or_image_anchor_missing'
    if route[0] == 'spectrum_image' and not all(re.fullmatch(r'[0-9a-f]{64}', row.get(k, '')) for k in
            ('source_document_sha256', 'source_image_sha256')):
        return 'literature_spectrum_source_digest_invalid'
    try:
        path = Path(row.get('source_component_review_file', ''))
        if not path.is_absolute() or str(path).startswith(('\\\\', '//')) or path.stat().st_size > 2_000_000:
            return 'literature_component_review_path_invalid'
        review = json.loads(path.read_text(encoding='utf-8'))
        sha = hashlib.sha256(json.dumps(review, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        if sha != row.get('review_record_sha256'):
            return 'literature_component_review_digest_mismatch'
        if review.get('checks') != [] or review.get('source_component_replay_verified') is not True:
            return 'literature_component_source_review_not_passed'
        bindings = review.get('row_bindings', {})
        if any(bindings.get(k, '') != row.get(k, '') for k in COMPONENT_BINDING_FIELDS):
            return 'literature_component_review_field_binding_mismatch'
        mz = float(row['precursor_mz'])
        tokens = re.split(r'[;,|]', row['diagnostic_ms2'])
        if not all(re.fullmatch(r'\d{2,4}(?:\.\d{1,8})?', t.strip()) for t in tokens):
            return 'literature_component_product_mass_syntax_unresolved'
        products = sorted(set(float(t) for t in tokens))
        if not math.isfinite(mz) or mz <= 0 or not products or any(not 20 <= m < mz-.5 for m in products):
            return 'literature_component_at_least_one_lower_product_ion_required'
        reason = declared_fragment_count_reason(row, len(products))
        if reason:
            return reason
        if review.get('precursor_value') != mz or review.get('product_values') != products:
            return 'literature_component_review_numeric_replay_mismatch'
    except (OSError, TypeError, ValueError, KeyError, AttributeError):
        return 'literature_component_review_unreadable_or_invalid'
    return ''


def literature_gate_reason(row):
    if str(row.get('screening_eligible', '')).lower() != 'true':
        return row.get('screening_exclusion_reason') or 'literature_not_source_checked'
    if row.get('evidence_review_status') not in {'source_checked_screening', 'human_reviewed_screening'}:
        return 'literature_review_status_not_eligible'
    if row.get('precursor_mass_role') not in SAFE_MASS_ROLES | NON_TABLE_ROUTES.keys():
        return 'literature_precursor_mass_role_unresolved'
    if row.get('precursor_mass_role') in NON_TABLE_ROUTES:
        reason = component_gate_reason(row)
        if reason:
            return reason
    elif row.get('fragment_semantics') != 'product_ion_column':
        return 'literature_fragment_semantics_unresolved'
    if not all(row.get(key) for key in ('source_id', 'doi', 'source_location', 'xml_sha256', 'library_version', 'review_record_sha256')):
        return 'literature_provenance_or_version_missing'
    return ''


def check_library_snapshot(path, *, require_manifest=False):
    manifest_path = Path(path).parent / 'library_manifest.json'
    if require_manifest and not manifest_path.is_file():
        raise ValueError('reviewed_literature_library_manifest_missing:' + str(path))
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        if not isinstance(manifest, dict):
            raise ValueError('reviewed_literature_library_manifest_invalid:' + str(path))
        digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
        if digest != manifest.get('sha256'):
            raise ValueError('reviewed_literature_library_hash_mismatch:' + str(path))
