"""Strict, bounded-memory validation of converted MS1/MS2 inputs."""
import hashlib
import json
import math
import re
from pathlib import Path
from partial_ms_conversion import audit_mzml


def digest(path):
    with Path(path).open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def number(value):
    n = float(str(value).split()[0])
    if not math.isfinite(n):
        raise ValueError('nonfinite_mgf_value')
    return n


def mgf_inventory(path):
    result, meta, count, inside = [], {}, 0, False
    with Path(path).open(encoding='utf-8-sig', errors='strict') as handle:
        for line_number, raw in enumerate(handle, 1):
            line = raw.strip()
            if not line or line.startswith(('#', ';')):
                continue
            if line.upper() == 'BEGIN IONS':
                if inside:
                    raise ValueError(f'nested_mgf_block:{line_number}')
                meta, count, inside = {}, 0, True
            elif line.upper() == 'END IONS':
                if not inside:
                    raise ValueError(f'unmatched_mgf_end:{line_number}')
                mz, rt = number(meta['PEPMASS']), number(meta.get('RTINSECONDS', meta.get('RTINSECONDS[0]', 'nan')))
                if mz <= 0 or rt < 0:
                    raise ValueError('invalid_mgf_precursor_or_rt')
                # Empty MS2 scans are real inventory members, not silently discarded.
                result.append(dict(native_id=meta.get('TITLE', ''), scan=meta.get('SCANS', ''),
                                   precursor_mz=mz, rt_min=rt / 60, peak_count=count,
                                   polarity=meta.get('IONMODE', meta.get('POLARITY', '')),
                                   charge=meta.get('CHARGE', '')))
                inside = False
            elif inside and '=' in line:
                key, value = line.split('=', 1)
                key = key.upper().strip()
                if key in meta and meta[key] != value.strip():
                    raise ValueError('conflicting_mgf_metadata:' + key)
                meta[key] = value.strip()
            elif inside:
                fields = line.split()
                if len(fields) < 2 or number(fields[0]) <= 0 or number(fields[1]) < 0:
                    raise ValueError(f'invalid_mgf_peak:{line_number}')
                count += 1
    if inside or not result:
        raise ValueError('truncated_or_empty_mgf')
    return result


def checked_mzml(path):
    inventory = audit_mzml(path, require_centroid=True, partial_rules=False)
    bad = [r for r in inventory['spectra'] if r['reasons']]
    if bad:
        raise ValueError('invalid_mzml_spectra:' + json.dumps([
            {'native_id':r['native_id'], 'reasons':r['reasons']} for r in bad[:5]]))
    return inventory


def validate_pair(mzml, mgf, expected_polarity='', *, inventory=None, mgf_rows=None, metadata_path=None):
    inventory = inventory if inventory is not None else checked_mzml(mzml)
    rows = mgf_rows if mgf_rows is not None else mgf_inventory(mgf)
    expected = [r for r in inventory['spectra'] if r['ms_level'] == 2]
    if len(expected) != len(rows):
        raise ValueError('mzml_mgf_ms2_count_mismatch')
    if expected_polarity and any(r['polarity'] != expected_polarity for r in inventory['spectra']):
        raise ValueError('acquisition_polarity_conflicts_with_request')
    by_id = {r['native_id']:r for r in expected}
    if len(by_id) != len(expected):
        raise ValueError('duplicate_mzml_ms2_identity')
    used = set()
    for observed in rows:
        key = observed['native_id'] if observed['native_id'] in by_id else observed['scan']
        if key not in by_id or key in used:
            raise ValueError('mgf_ms2_native_identity_missing_or_duplicated')
        used.add(key)
        ref = by_id[key]
        # This is same-scan round-trip precision, not a library matching window.
        if abs(observed['rt_min']-ref['rt_min']) > 1e-5 or abs(observed['precursor_mz']-ref['precursor_mz']) > max(1e-5, ref['precursor_mz']*1e-7):
            raise ValueError('mgf_ms2_metadata_differs_from_mzml')
        pol = observed['polarity'].strip().upper()
        signs=set(re.findall(r'[+-]',observed['charge']))
        mode='POS' if pol in {'POS','POSITIVE','+'} else 'NEG' if pol in {'NEG','NEGATIVE','-'} else ''
        charge_mode='POS' if signs=={'+'} else 'NEG' if signs=={'-'} else ''
        if len(signs)>1 or (mode and charge_mode and mode!=charge_mode):
            raise ValueError('contradictory_mgf_polarity_metadata')
        declared=mode or charge_mode
        if declared and declared != ref['polarity']:
            raise ValueError('mgf_polarity_conflicts_with_mzml')
    result=dict(status='passed', counts=inventory['counts'], ms2_count=len(rows),
                identity_rt_precursor_verification='passed', arrays_verified=True,
                mzml_sha256=digest(mzml), mgf_sha256=digest(mgf),
                acquisition_polarity=(expected_polarity or next(iter({r['polarity'] for r in expected}))) if len({r['polarity'] for r in expected}) == 1 else 'mixed')
    if metadata_path:
        p=Path(metadata_path);p.parent.mkdir(parents=True,exist_ok=True)
        p.write_text(json.dumps({'mzml_sha256':result['mzml_sha256'],'mgf_sha256':result['mgf_sha256'],
            'ms2':{r['native_id']:{k:r.get(k,'') for k in ['polarity','rt_min','precursor_mz','precursor_charge','collision_energy','isolation_target_mz','isolation_lower_offset','isolation_upper_offset']} for r in expected}},ensure_ascii=False),encoding='utf-8')
    return result


def source_fingerprints(raw, scan=None):
    raw = Path(raw)
    paths = [raw]
    companion = Path(scan) if scan else Path(str(raw)+'.scan')
    if raw.suffix.lower() == '.wiff':
        if not companion.is_file():
            raise ValueError('missing_wiff_scan_companion')
        paths.append(companion)
    return {str(p.resolve()):digest(p) for p in paths}
