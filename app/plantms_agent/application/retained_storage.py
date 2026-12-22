"""Reuse the locked, hash-verified native compression engine for computed tables."""
import os
from pathlib import Path
from .windows_storage import compress_verified

REPORT_TABLES={'group_ms_matches.csv','final_master_evidence_table.csv','all_detected_features.csv',
    'quality_passed_candidates.csv','unmatched_or_unusable_features.csv','review_priority_queue.csv',
    'feature_mgf_ms2_link_audit.csv','openms_features_standard.csv'}

def compress_report_tables(pipeline):
    result=dict(method='ntfs_transparent_compression',original_file_bytes_preserved=True,items=[],errors=[],saved_bytes=0)
    if os.name!='nt':return {**result,'status':'unavailable'}
    pipeline=Path(pipeline).resolve();seen=set()
    for path in sorted(pipeline.rglob('*.csv')):
        if path.name not in REPORT_TABLES:continue
        if path.is_symlink() or not path.resolve().is_relative_to(pipeline):continue
        info=path.stat();identity=(info.st_dev,info.st_ino)
        if identity in seen or info.st_size<1024**2:continue
        seen.add(identity)
        if getattr(info,'st_file_attributes',0)&0x800:continue
        try:
            entry=dict(path=str(path),**compress_verified(path,(info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns)))
            result['items'].append(entry);result['saved_bytes']+=entry['saved_bytes']
        except (OSError,ValueError) as exc:
            result['errors'].append(dict(path=str(path),reason=str(exc)))
    result['status']='partial' if result['errors'] else 'complete'
    return result
