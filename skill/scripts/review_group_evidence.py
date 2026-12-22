"""Selective EIC review and one-row-per-feature result accounting."""
import bisect
from collections import Counter, defaultdict
import math
import re
import xml.etree.ElementTree as ET
from partial_ms_conversion import decode_array

QUALITY_FIELDS = ['quality_status','quality_source','quality_flags','eic_apex_rt_min','eic_signal_to_noise',
                  'eic_points_above_10pct','eic_symmetry_ratio','ms2_supported_fragment_count',
                  'minimum_matched_fragment_relative_intensity','feature_rt_min','ms2_rt_min',
                  'feature_rt_start_min','feature_rt_end_min','ms2_collision_energy','ms2_charge',
                  'target_relation','target_class_evidence','optical_review_status']
QUALITY_FIELDS += ['eic_apex_verified', 'eic_local_max_rt_min', 'eic_context_max_rt_min',
                   'eic_context_max_outside_boundary', 'eic_peak_core_start_min', 'eic_peak_core_end_min']
FEATURE_FIELDS = ['feature_id','mz','feature_rt_min','feature_rt_start_min','feature_rt_end_min','ms2_rt_min',
                  'ms2_scan_id','mgf_link_status','candidate_count','candidate_names','reason','reason_detail',
                  'quality_status','eic_apex_rt_min','eic_signal_to_noise']


def diagnostics(feature, matched_pairs, required, *, relative_floor=.01):
    peaks={}
    for token in str(feature.get('all_ms2_fragments') or feature.get('top_ms2_fragments') or '').split(';'):
        try:
            mass,intensity=map(float,token.strip().split(':'))
            if math.isfinite(mass) and math.isfinite(intensity) and intensity>0:peaks[round(mass,8)]=intensity
        except (ValueError,TypeError):continue
    base=max(peaks.values(),default=0)
    ratios=[peaks.get(round(p['observed_mz'],8),0)/base if base else 0 for p in matched_pairs]
    supported=sum(r>=relative_floor for r in ratios)
    return {'ms2_supported_fragment_count':supported,
            'minimum_matched_fragment_relative_intensity':min(ratios) if ratios else '',
            'quality_flags':'insufficient_matched_fragments_at_1pct_basepeak_review' if supported<required else ''}


def verify_feature_links(features, mgf, metadata):
    """Reject a stale/imported link table even when the MGF/mzML pair is valid."""
    wanted = {r.get('ms2_scan_id') or r.get('linked_mgf_scan') for r in features.values()}
    actual = {}; meta = {}; peaks = []; inside = False
    with open(mgf, encoding='utf-8-sig') as handle:
        for line in handle:
            line = line.strip()
            if line.upper() == 'BEGIN IONS': meta={};peaks=[];inside=True
            elif line.upper() == 'END IONS':
                key=meta.get('TITLE') if meta.get('TITLE') in wanted else meta.get('SCANS')
                if key in wanted:actual[key]=peaks
                inside=False
            elif inside and '=' in line:
                key,value=line.split('=',1);meta[key.upper()]=value
            elif inside and line:
                fields=line.split()
                if len(fields)>=2 and float(fields[1])>0:peaks.append((float(fields[0]),float(fields[1])))
    for fid,row in features.items():
        scan=row.get('ms2_scan_id') or row.get('linked_mgf_scan')
        ref=metadata.get(scan)
        if ref is None or scan not in actual:raise ValueError('stale_feature_ms2_link_scan:'+fid)
        rt=float(row.get('ms2_rt_min') or row.get('linked_mgf_rt_min'))
        precursor=float(row.get('ms2_precursor_mz') or row.get('linked_mgf_precursor_mz'))
        if abs(rt-float(ref['rt_min']))>1e-5 or abs(precursor-float(ref['precursor_mz']))>1e-5:
            raise ValueError('stale_feature_ms2_link_metadata:'+fid)
        provided=[]
        for token in str(row.get('all_ms2_fragments') or '').split(';'):
            if token.strip():provided.append(tuple(map(float,token.strip().split(':'))))
        a,b=sorted(actual[scan]),sorted(provided)
        if len(a)!=len(b) or any(abs(m-n)>1e-6 or abs(i-j)>max(1e-5,abs(i)*1e-6)
                                for (m,i),(n,j) in zip(a,b)):
            raise ValueError('stale_feature_ms2_link_fragments:'+fid)


def bounded_eic_score(times, values, rt, start, end, ms2_rt=None):
    """Context can reveal a neighbour; it can never provide this peak's apex."""
    from extract_openms_feature_table import score_eic_trace
    local = [(t, v) for t, v in zip(times, values) if start * 60 <= t <= end * 60]
    local_times, local_values = zip(*local) if local else ([], [])
    score = score_eic_trace(list(local_times), list(local_values), rt * 60, min_points=5, min_snr=3.)
    flags = list(score['flags'])
    positive = bool(local_values and max(local_values) > 0)
    local_rt = score['apex_rt_seconds'] / 60 if positive else ''
    context_rt = times[max(range(len(values)), key=values.__getitem__)] / 60 if values and max(values) > 0 else ''
    core_start = core_end = ''
    if positive:
        i = max(range(len(local_values)), key=local_values.__getitem__)
        threshold = score['baseline'] + .1 * (local_values[i] - score['baseline'])
        left = right = i
        while left > 0 and local_values[left-1] >= threshold: left -= 1
        while right + 1 < len(local_values) and local_values[right+1] >= threshold: right += 1
        core_start, core_end = local_times[left]/60, local_times[right]/60
        if i in {0, len(local_values)-1}:
            flags.append('eic_apex_at_feature_boundary')
        intervals = sorted(b-a for a,b in zip(local_times,local_times[1:]) if b>a)
        spacing = intervals[len(intervals)//2] if intervals else 0.
        if intervals and intervals[-1] > 3*spacing:
            flags.append('eic_sampling_gap_inside_feature')
        if ms2_rt is not None and not core_start-spacing/120 <= ms2_rt <= core_end+spacing/120:
            flags.append('ms2_outside_eic_peak_core')
    status = score['status']
    if flags and status == 'pass': status = 'review'
    verified = status == 'pass' and positive
    return dict(quality_status=status, eic_apex_verified='yes' if verified else 'no',
        eic_apex_rt_min=local_rt if verified else '', eic_local_max_rt_min=local_rt,
        eic_context_max_rt_min=context_rt,
        eic_context_max_outside_boundary='yes' if context_rt != '' and not start<=context_rt<=end else 'no',
        eic_peak_core_start_min=core_start, eic_peak_core_end_min=core_end,
        eic_signal_to_noise=score['snr'], eic_points_above_10pct=score['points_above_10pct'],
        eic_symmetry_ratio=score['symmetry_ratio'], quality_flags=';'.join(dict.fromkeys(flags)))


def selective_eic_review(features, mzml, ppm, progress=None):
    """Read MS1 once; calculate metrics only for selected features, with no plot files."""
    if not features or not mzml:
        return {}
    selected=[];traces={}
    for fid,r in features.items():
        try:
            rt=float(r.get('feature_rt') or r.get('rt_min'))
            start=float(r.get('feature_rt_start_min') or r.get('rt_start_min'))
            end=float(r.get('feature_rt_end_min') or r.get('rt_end_min'))
            mz=float(r.get('feature_mz') or r.get('mz'))
            if not all(math.isfinite(x) for x in (rt,start,end,mz)) or not start<=rt<=end:continue
            pad=min(.5,max(.1,end-start))
            selected.append((fid,mz,start-pad,end+pad,rt,start,end));traces[fid]=([],[])
        except (TypeError,ValueError):continue
    if not selected:return {}
    ns='{http://psi.hupo.org/ms/mzml}'
    scans=0
    for event,node in ET.iterparse(mzml,events=['end']):
        if node.tag != ns+'spectrum':continue
        cvs={c.get('accession'):c for c in node.iter(ns+'cvParam')}
        if cvs.get('MS:1000511') is None or cvs['MS:1000511'].get('value')!='1':
            node.clear();continue
        t=cvs['MS:1000016'];rt=float(t.get('value'))
        if t.get('unitAccession')=='UO:0000010':rt/=60
        elif t.get('unitAccession')!='UO:0000031':raise ValueError('unknown_eic_rt_unit')
        active=[s for s in selected if s[2]<=rt<=s[3]]
        if active:
            arrays={}
            for block in node.iter(ns+'binaryDataArray'):
                kind,values=decode_array(block,int(node.get('defaultArrayLength')))
                if kind:arrays[kind]=values
            masses,ints=arrays['mz'],arrays['intensity']
            if any(a>b for a,b in zip(masses,masses[1:])):
                ordered=sorted(zip(masses,ints));masses,ints=zip(*ordered)
            for fid,mz,*_ in active:
                tolerance=mz*ppm/1e6
                lo=bisect.bisect_left(masses,mz-tolerance);hi=bisect.bisect_right(masses,mz+tolerance)
                times,values=traces[fid];times.append(rt*60);values.append(sum(ints[lo:hi]))
        scans+=1
        if progress and scans%500==0:progress(scans,len(selected))
        node.clear()
    out={}
    for fid,mz,left,right,rt,start,end in selected:
        times,values=traces[fid]
        ms2=features[fid].get('ms2_rt_min') or features[fid].get('linked_mgf_rt_min')
        out[fid]=bounded_eic_score(times,values,rt,start,end,float(ms2) if ms2 else None)
    return out


def annotate_quality(matches, features, eic, targets='all'):
    """Keep numerical candidates; distinguish measured quality from pending review."""
    for row in matches:
        f=features[row['feature_id']]
        row.update(quality_status='not_evaluated',quality_source='self_computed_eic_and_ms2_diagnostics',
            quality_flags='',feature_rt_min=f.get('feature_rt',f.get('rt_min','')),
            ms2_rt_min=f.get('ms2_rt_min',f.get('linked_mgf_rt_min','')),
            feature_rt_start_min=f.get('feature_rt_start_min',f.get('rt_start_min','')),
            feature_rt_end_min=f.get('feature_rt_end_min',f.get('rt_end_min','')),
            ms2_collision_energy=f.get('ms2_collision_energy',''),ms2_charge=f.get('ms2_charge',''),
            target_relation='not_requested' if targets=='all' else 'class_unverified',
            target_class_evidence='',optical_review_status='not_supplied')
        row.update(eic.get(row['feature_id'],{}))
        if targets!='all':
            name=str(row.get('candidate_name',''))
            if re.search(r'\b(?:cyanidin|delphinidin|pelargonidin|peonidin|petunidin|malvidin)\b',name,re.I):
                row['target_relation']='target_reference_name_hint_review'
                row['target_class_evidence']='reference_name_hint_only_not_structural_class_confirmation'
            elif re.search(r'\b(?:quercetin|kaempferol|myricetin|syringetin|syringic acid|danshensu)\b',name,re.I):
                row['target_relation']='other_class_reference_name_hint_review'
                row['target_class_evidence']='reference_name_hint_only_not_structural_class_confirmation'
        import json
        fragment=diagnostics(f,json.loads(row['ms2_pairs_json']),int(row['required_fragment_matches']))
        flags=[x for x in [row.get('quality_flags',''),fragment.pop('quality_flags')] if x]
        row.update(fragment);row['quality_flags']=';'.join(flags)
        if row['quality_flags'] and row['quality_status']=='pass':row['quality_status']='review'
        if row['quality_status']!='pass':
            row['review_flags']=(row.get('review_flags','')+';quality_'+row['quality_status']).strip(';')
        if row['feature_id'] in eic:
            row['review_flags']=';'.join(x for x in row.get('review_flags','').split(';') if x!='eic_peak_shape_not_verified')
    relations=defaultdict(set)
    for row in matches:relations[row['feature_id']].add(row['target_relation'])
    for row in matches:
        if {'target_reference_name_hint_review','other_class_reference_name_hint_review'}<=relations[row['feature_id']]:
            row['review_flags']+=';cross_class_reference_name_competition_review'


def feature_inventory(features, matches, unmatched):
    by_feature=defaultdict(list)
    for r in matches:by_feature[r['feature_id']].append(r)
    missing={r['feature_id']:r for r in unmatched}
    out=[]
    for f in features:
        fid=f['feature_id'];rs=by_feature.get(fid,[]);candidate=rs[0] if rs else {};reason=missing.get(fid,{})
        out.append(dict(feature_id=fid,mz=f.get('feature_mz',f.get('mz','')),
            feature_rt_min=f.get('feature_rt',f.get('rt_min','')),
            feature_rt_start_min=f.get('feature_rt_start_min',f.get('rt_start_min','')),
            feature_rt_end_min=f.get('feature_rt_end_min',f.get('rt_end_min','')),
            ms2_rt_min=f.get('ms2_rt_min',f.get('linked_mgf_rt_min','')),ms2_scan_id=f.get('ms2_scan_id',''),
            mgf_link_status=f.get('mgf_link_status',''),candidate_count=len(rs),
            candidate_names='; '.join(sorted({r['candidate_name'] for r in rs})),
            reason=reason.get('reason','matched'),reason_detail=reason.get('reason_detail',''),
            quality_status=candidate.get('quality_status','not_evaluated'),
            eic_apex_rt_min=candidate.get('eic_apex_rt_min',''),eic_signal_to_noise=candidate.get('eic_signal_to_noise','')))
    return out
