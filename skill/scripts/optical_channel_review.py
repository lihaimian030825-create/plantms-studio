"""Traceable UV/visible coelution support; no inferred optical data or identity."""
import csv
import hashlib
import math
import re
import statistics
import bisect
from collections import defaultdict, Counter

FIELDS=['optical_wavelength_nm','optical_peak_rt_min','optical_delta_rt_min','optical_time_offset_min',
        'optical_review_status','optical_source_sha256']


def read_traces(path, wavelengths):
    traces=defaultdict(list)
    with path.open(encoding='utf-8-sig',newline='') as handle:
        for row in csv.DictReader(handle):
            fields={k.strip().lower():v for k,v in row.items() if k}
            rt=next((fields[k] for k in ['rt_min','time_min','retention_time_min'] if fields.get(k) not in [None,'']),None)
            if rt is None and fields.get('time_seconds') not in [None,'']:
                rt=float(fields['time_seconds'])/60
            if rt is None:raise ValueError('optical_time_unit_must_be_explicit_rt_min_or_time_seconds')
            rt=float(rt)
            wave=fields.get('wavelength_nm',fields.get('wavelength'))
            value=next((fields[k] for k in ['absorbance','mau','intensity','value'] if fields.get(k) not in [None,'']),None)
            values=[]
            if wave is not None and value is not None:values=[(float(wave),float(value))]
            else:
                for key,value in fields.items():
                    m=re.fullmatch(r'(?:absorbance[_ ]*|intensity[_ ]*)?(\d{3})(?:\s*nm)?',key)
                    if m and value not in [None,'']:values.append((float(m.group(1)),float(value)))
            for wave,value in values:
                if not all(math.isfinite(x) for x in [rt,wave,value]) or rt<0:raise ValueError('invalid_optical_value')
                if wave in wavelengths:traces[wave].append((rt,value))
    for wave,points in traces.items():
        points.sort()
        if len({t for t,v in points})!=len(points):raise ValueError('duplicate_optical_channel_times')
    if not traces:raise ValueError('selected_optical_wavelength_not_in_csv')
    return traces


def peaks(points):
    if len(points)<5:return []
    times=[t for t,v in points];values=[v for t,v in points]
    diff=[b-a for a,b in zip(values,values[1:])];mid=statistics.median(diff)
    noise=max(1e-12,statistics.median(abs(x-mid) for x in diff)/.6745)
    step=statistics.median(b-a for a,b in zip(times,times[1:]) if b>a)
    window=max(.1,6*step)
    smooth=[statistics.median(values[max(0,i-1):i+2]) for i in range(len(values))]
    result={}
    for i in range(2,len(points)-2):
        if not smooth[i]>smooth[i-1] or smooth[i]<smooth[i+1]:continue
        lo=bisect.bisect_left(times,times[i]-window);hi=bisect.bisect_right(times,times[i]+window)
        if lo>=i or hi<=i+1:continue
        baseline=max(min(smooth[lo:i]),min(smooth[i+1:hi]))
        prominence=smooth[i]-baseline
        if prominence<5*noise:continue
        left=right=i;half=baseline+.5*prominence
        while left>lo and smooth[left-1]>=half:left-=1
        while right+1<hi and smooth[right+1]>=half:right+=1
        if right-left+1<3:continue
        if any(times[j+1]-times[j]>3*step for j in range(left,right)):continue
        apex=max(range(left,right+1),key=lambda j:values[j])
        result[apex]=points[apex]
    return [result[k] for k in sorted(result)]


def review_optical(rows,path,wavelengths,offset=None):
    selected={float(x.strip()) for x in wavelengths.split(',') if x.strip()}
    if not selected or any(not 190<=w<=800 for w in selected):raise ValueError('invalid_optical_wavelength')
    if offset is not None and not math.isfinite(offset):raise ValueError('nonfinite_optical_time_offset')
    traces=read_traces(path,selected);found={w:peaks(p) for w,p in traces.items()}
    with path.open('rb') as handle:sha=hashlib.file_digest(handle,'sha256').hexdigest()
    for row in rows:
        rt=float(row['feature_rt_min'] or row['rt_min']);links=[]
        # Unknown detector delay remains a review state, never a strict pass.
        for wave,items in found.items():
            for optical_rt,value in items:
                delta=optical_rt+(offset or 0)-rt
                if abs(delta)<=.1:links.append((abs(delta),wave,optical_rt,delta))
        row.update(optical_source_sha256=sha,optical_time_offset_min='' if offset is None else offset)
        if links:
            _,wave,prt,delta=min(links)
            row.update(optical_wavelength_nm=wave,optical_peak_rt_min=prt,optical_delta_rt_min=delta,
                optical_review_status='aligned_peak_support' if offset is not None else 'nearby_peak_uncalibrated_review')
        else:
            row['optical_review_status']='no_aligned_peak_support' if offset is not None else 'not_aligned_unknown_detector_delay'
    return dict(status='reviewed',policy='support_only_no_identity_promotion',source=str(path.resolve()),sha256=sha,
        wavelengths_nm=sorted(traces),optical_to_ms_offset_min=offset,rt_review_window_min=.1,
        peak_method='median3_local_prominence_5x_MAD_noise_min3_halfheight_points_no_gap_stitching',
        delay_calibrated=offset is not None,peak_counts={str(w):len(p) for w,p in found.items()},
        row_status_counts=dict(Counter(r['optical_review_status'] for r in rows)))
