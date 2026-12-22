"""Explicit, audited WIFF cycle exclusion. Never repairs or silently drops peaks."""
from __future__ import annotations

import array
import base64
from collections import Counter
import csv
import hashlib
import json
import math
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET
import zlib

POLICY = 'exclude_invalid_wiff_cycles_v1'


def sha(path):
    with Path(path).open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def cycle_key(native_id):
    match = re.fullmatch(r'sample=(\d+) period=(\d+) cycle=(\d+) experiment=(\d+)', native_id)
    if not match:
        raise ValueError('partial_conversion_requires_unambiguous_wiff_native_ids:' + native_id)
    return tuple(map(int, match.groups()[:3]))


def decode_array(block, expected):
    cvs = {node.get('accession') for node in block if node.tag.endswith('}cvParam')}
    text = next((node.text or '' for node in block if node.tag.endswith('}binary')), '')
    packed = base64.b64decode(''.join(text.split()), validate=True)
    if not packed and expected == 0:
        packed = b''
    elif 'MS:1000574' in cvs:
        packed = zlib.decompress(packed)
    elif 'MS:1000576' not in cvs:
        raise ValueError('unsupported_binary_compression')
    kind = 'mz' if 'MS:1000514' in cvs else 'intensity' if 'MS:1000515' in cvs else ''
    code = 'd' if 'MS:1000523' in cvs else 'f' if 'MS:1000521' in cvs else ''
    if not code:
        raise ValueError('unsupported_binary_precision')
    values = array.array(code)
    values.frombytes(packed)
    if sys.byteorder != 'little':
        values.byteswap()
    if len(values) != expected:
        raise ValueError('array_length_mismatch')
    return kind, values


def audit_mzml(path, *, require_centroid=False, partial_rules=True):
    """Read every spectrum and array, returning all problems, without a capped issue list."""
    spectra, identities, declared = [], set(), None
    counts = Counter()
    for event, node in ET.iterparse(path, events=('start', 'end')):
        tag = node.tag.rsplit('}', 1)[-1]
        if event == 'start':
            if tag == 'spectrumList':
                if declared is not None:
                    raise ValueError('multiple_spectrum_lists')
                declared = int(node.get('count'))
            continue
        if tag != 'spectrum':
            continue
        native_id = node.get('id', '')
        if native_id in identities or int(node.get('index')) != len(spectra):
            raise ValueError('duplicate_native_id_or_noncontiguous_index')
        identities.add(native_id)
        cycle = cycle_key(native_id) if partial_rules else None
        cv_nodes = [c for c in node.iter() if c.tag.endswith('}cvParam')]
        cvs = {c.get('accession'): c.get('value') for c in cv_nodes}
        level = int(cvs['MS:1000511'])
        if partial_rules and level not in (1, 2):
            raise ValueError('partial_conversion_supports_MS1_MS2_only')
        if level < 1:
            raise ValueError('invalid_ms_level')
        polarity = 'NEG' if 'MS:1000129' in cvs else 'POS' if 'MS:1000130' in cvs else ''
        if not polarity or ('MS:1000129' in cvs and 'MS:1000130' in cvs):
            raise ValueError('unresolved_spectrum_polarity')
        scan_time = next(c for c in cv_nodes if c.get('accession') == 'MS:1000016')
        rt = float(scan_time.get('value'))
        unit = scan_time.get('unitAccession')
        if unit == 'UO:0000010':
            rt /= 60
        elif unit != 'UO:0000031':
            raise ValueError('unknown_scan_time_unit')
        lower, upper = float(cvs.get('MS:1000501', 0)), float(cvs.get('MS:1000500', float('inf')))
        if not partial_rules and lower == 0 and upper == float('inf'):
            lower, upper = 0., float('inf')
        elif not all(math.isfinite(v) for v in (lower, upper)) or not 0 < lower < upper:
            raise ValueError('unreadable_scan_window')
        if not math.isfinite(rt) or rt < 0:
            raise ValueError('unreadable_scan_metadata')
        reasons, arrays = [], {}
        precursor_mz = None
        if level == 2:
            try:
                precursor_mz = float(cvs['MS:1000744'])
                if not math.isfinite(precursor_mz) or precursor_mz <= 0:
                    raise ValueError
            except (ValueError, KeyError):
                reasons.append('missing_or_nonfinite_precursor_mz')
        try:
            expected = int(node.get('defaultArrayLength'))
            for block in node.iter():
                if block.tag.endswith('}binaryDataArray'):
                    kind, values = decode_array(block, expected)
                    if kind:
                        if kind in arrays:
                            raise ValueError('duplicate_array_role')
                        arrays[kind] = values
            if set(arrays) != {'mz', 'intensity'}:
                raise ValueError('missing_paired_arrays')
            mz = arrays['mz']
            if any(not math.isfinite(v) for values in arrays.values() for v in values):
                reasons.append('nonfinite_array_values')
            if mz:
                if min(mz) <= 0:
                    reasons.append('nonpositive_mz')
                # Margin is a reader-integrity guard, never the MS matching tolerance.
                if min(mz) < lower - 1 or max(mz) > upper + 1:
                    reasons.append('mz_outside_declared_window_plus_1Da_guard')
            if any(a > b for a, b in zip(mz, mz[1:])):
                reasons.append('descending_mz')
        except (ValueError, zlib.error) as exc:
            reasons.append('unreadable_binary_array:' + str(exc))
        centroid = 'MS:1000127' in cvs and 'MS:1000128' not in cvs
        if require_centroid and not centroid:
            reasons.append('not_verified_centroid')
        counts[f'MS{level}'] += 1
        counts[polarity] += 1
        spectra.append(dict(index=len(spectra), native_id=native_id, cycle=cycle,
                            ms_level=level, polarity=polarity, rt_min=rt,
                            centroid=centroid, precursor_mz=precursor_mz, reasons=reasons,
                            collision_energy=next((str(c.get('value',''))+' '+str(c.get('unitName','')) for c in cv_nodes if c.get('accession')=='MS:1000045'),'').strip(),
                            precursor_charge=cvs.get('MS:1000041',''),
                            isolation_target_mz=cvs.get('MS:1000827',''),
                            isolation_lower_offset=cvs.get('MS:1000828',''),
                            isolation_upper_offset=cvs.get('MS:1000829','')))
        node.clear()
    if declared != len(spectra) or not spectra or not counts['MS1'] or not counts['MS2']:
        raise ValueError('incomplete_spectrum_inventory')
    if partial_rules and counts['NEG'] and counts['POS']:
        raise ValueError('partial_conversion_requires_single_acquisition_polarity')
    return dict(spectra=spectra, counts=dict(counts), declared_spectra=declared)


def index_intervals(indices):
    values = list(indices)
    if not values:
        raise ValueError('no_retained_spectra')
    groups, start, end = [], values[0], values[0]
    for value in values[1:]:
        if value == end + 1:
            end = value
        else:
            groups.append(str(start) if start == end else f'{start}-{end}')
            start = end = value
    groups.append(str(start) if start == end else f'{start}-{end}')
    return ' '.join(groups)


def exclusion_plan(audit, *, max_excluded_fraction=.01):
    spectra = audit['spectra']
    cycle_ms1 = Counter(tuple(row['cycle']) for row in spectra if row['ms_level'] == 1)
    if any(value > 1 for value in cycle_ms1.values()):
        raise ValueError('cannot_resolve_one_MS1_per_cycle')
    for row in spectra:
        if not cycle_ms1[tuple(row['cycle'])]:
            row['reasons'].append('cycle_without_survey_scan')
    bad_cycles = {tuple(row['cycle']) for row in spectra if row['reasons']}
    excluded = [row for row in spectra if tuple(row['cycle']) in bad_cycles]
    retained = [row for row in spectra if tuple(row['cycle']) not in bad_cycles]
    if len(excluded) / len(spectra) > max_excluded_fraction:
        raise ValueError('exclusions_exceed_1_percent_requires_manual_review')
    if not retained or not any(r['ms_level'] == 2 for r in retained):
        raise ValueError('no_usable_retained_acquisition')
    cycle_starts = {}
    for row in spectra:
        key = tuple(row['cycle'])
        cycle_starts[key] = min(cycle_starts.get(key, math.inf), row['rt_min'])
    starts = sorted(cycle_starts.values())
    intervals = []
    for cycle in sorted(bad_cycles):
        members = [r for r in excluded if tuple(r['cycle']) == cycle]
        start = cycle_starts[cycle]
        following = next((v for v in starts if v > start), None)
        intervals.append(dict(cycle=list(cycle), start_min=start,
                              end_min=following if following is not None else max(r['rt_min'] for r in members),
                              end_exclusive=following is not None))
    return dict(policy_version=POLICY, partial_data=bool(excluded),
                original_spectra=len(spectra), retained_spectra=len(retained),
                excluded_spectra=len(excluded), excluded_cycles=len(bad_cycles),
                excluded_fraction=len(excluded) / len(spectra),
                retained_counts=dict(Counter(f"MS{r['ms_level']}" for r in retained)),
                keep_index_filter='index ' + index_intervals(r['index'] for r in retained),
                gap_intervals=intervals, excluded=excluded, retained=retained,
                source_corruption_proven=False, matching_tolerances_changed=False)


def verify_retained(audit, plan):
    actual, expected = audit['spectra'], plan['retained']
    if len(actual) != len(expected):
        raise ValueError('retained_spectrum_count_mismatch')
    for left, right in zip(actual, expected):
        if left['reasons'] or not left['centroid']:
            raise ValueError('retained_spectrum_invalid:' + left['native_id'])
        if any(left[key] != right[key] for key in ('native_id', 'ms_level', 'polarity')) or abs(left['rt_min'] - right['rt_min']) > 1e-8:
            raise ValueError('retained_spectrum_identity_or_metadata_changed')


def write_exclusions(path, plan):
    fields = ['native_id', 'ms_level', 'rt_min', 'cycle', 'reason']
    with Path(path).open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in plan['excluded']:
            writer.writerow({**{key: row[key] for key in fields if key in row},
                             'reason': ';'.join(row['reasons']) or 'same_cycle_as_invalid_scan'})


def run_partial_conversion(msconvert, raw, out_root, timeout, run_command, *, profile_input=None):
    """Return a manifest only after exact survivor and array verification succeeds."""
    root = Path(out_root)
    root.mkdir(parents=True, exist_ok=True)
    manifest_path = root / 'conversion_manifest.json'
    if manifest_path.exists():
        raise FileExistsError('partial_conversion_requires_new_output_directory')
    profile = root / 'diagnostic_profile.mzML'
    centroid = root / (raw.stem + '_retained.mzML')
    mgf = root / (raw.stem + '_retained_ms2.mgf')
    sources = [raw, raw.with_suffix(raw.suffix + '.scan')]
    before = {str(p): sha(p) for p in sources}
    manifest = dict(status='partial_conversion_running', partial_data=False, policy_version=POLICY,
                    raw_file=str(raw), input_sha256=before, steps=[], outputs={})

    def execute(label, command):
        step = run_command(command, root / (label + '.log'), timeout)
        manifest['steps'].append(step)
        write_json(manifest_path, manifest)
        if step['returncode'] != 0:
            raise ValueError('partial_conversion_step_failed:' + label)

    try:
        # profile_input is for a source-hash-bound diagnostic acceptance probe only.
        if profile_input is None:
            execute('profile_inventory', [str(msconvert), str(raw), '--mzML', '--zlib',
                    '--ignoreMissingZeroSamples', '-o', str(root), '--outfile', profile.name])
        else:
            profile = Path(profile_input)
        audit = audit_mzml(profile)
        plan = exclusion_plan(audit)
        write_exclusions(root / 'excluded_scans.csv', plan)
        plan_public = {k: v for k, v in plan.items() if k not in {'retained', 'excluded', 'keep_index_filter'}}
        manifest.update(plan_public)
        manifest['profile_sha256'] = sha(profile)
        manifest['profile_path'] = str(profile)
        write_json(root / 'exclusion_plan.json', {**plan_public, 'keep_index_filter': plan['keep_index_filter'],
                                                'profile_sha256': manifest['profile_sha256'], 'raw_sha256': before})
        # Vendor peakPicking stays first. The outer index filter prevents requests
        # for binary data in excluded spectra; exact native IDs are then verified.
        execute('retained_vendor_centroid', [str(msconvert), str(raw), '--mzML', '--zlib',
                '--ignoreMissingZeroSamples', '--filter', 'peakPicking vendor msLevel=1-',
                '--filter', plan['keep_index_filter'], '-o', str(root), '--outfile', centroid.name])
        verify_retained(audit_mzml(centroid, require_centroid=True), plan)
        execute('retained_mgf', [str(msconvert), str(centroid), '--mgf', '--filter', 'msLevel 2',
                '-o', str(root), '--outfile', mgf.name])
        begin = end = 0
        with mgf.open(encoding='utf-8') as stream:
            for line in stream:
                begin += line.strip() == 'BEGIN IONS'
                end += line.strip() == 'END IONS'
        if begin != end or begin != plan['retained_counts'].get('MS2'):
            raise ValueError('retained_mgf_spectrum_count_mismatch')
        if any(sha(p) != before[str(p)] for p in sources):
            raise ValueError('raw_input_changed_during_partial_conversion')
        manifest.update(status='complete_partial_conversion' if plan['partial_data'] else 'complete_verified_conversion',
                        retained_array_verification='passed', source_hashes_unchanged=True,
                        full_acquisition_complete=not plan['partial_data'],
                        outputs=dict(mzml=str(centroid), mgf_ms2=str(mgf),
                                     exclusion_manifest=str(root / 'exclusion_plan.json'),
                                     excluded_scans=str(root / 'excluded_scans.csv')))
        manifest['output_sha256'] = {str(p): sha(p) for p in (centroid, mgf)}
        # Regenerable profile cache is never needed for a released screening result.
        if profile_input is None:
            profile.unlink()
            manifest['diagnostic_profile_removed_after_verification'] = True
        write_json(manifest_path, manifest)
        return manifest
    except Exception as exc:
        manifest.update(status='blocked_partial_conversion', error=str(exc), outputs={})
        write_json(manifest_path, manifest)
        raise


def split_gap_features(features, intervals):
    """Reject an entire feature intersecting a gap; never stitch or interpolate it."""
    retained, excluded = [], []
    for row in features:
        try:
            start = float(row.get('rt_start_min') or row.get('feature_rt_start_min'))
            end = float(row.get('rt_end_min') or row.get('feature_rt_end_min'))
            if not math.isfinite(start) or not math.isfinite(end) or start > end:
                raise ValueError
        except (ValueError, TypeError):
            excluded.append({**row, 'exclusion_reason': 'partial_data_feature_rt_bounds_unavailable'})
            continue
        hit = any(start < gap['end_min'] and end >= gap['start_min'] for gap in intervals)
        (excluded if hit else retained).append({**row, 'exclusion_reason': 'feature_intersects_excluded_cycle'} if hit else row)
    return retained, excluded


def conversion_context(path, mzml, mgf):
    manifest = json.loads(Path(path).read_text(encoding='utf-8'))
    if manifest.get('policy_version') != POLICY or manifest.get('retained_array_verification') != 'passed' or manifest.get('source_hashes_unchanged') is not True:
        raise ValueError('unverified_partial_conversion_manifest')
    for kind, supplied in (('mzml', mzml), ('mgf_ms2', mgf)):
        expected = Path(manifest['outputs'][kind])
        if supplied is None or Path(supplied).resolve() != expected.resolve() or sha(expected) != manifest['output_sha256'][str(expected)]:
            raise ValueError('partial_conversion_input_binding_failed:' + kind)
    return {key: manifest[key] for key in ('policy_version', 'partial_data', 'original_spectra',
            'retained_spectra', 'excluded_spectra', 'excluded_cycles', 'excluded_fraction', 'gap_intervals')}
