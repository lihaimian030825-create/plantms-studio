from __future__ import annotations

from pathlib import Path
import hashlib
import json

from ..domain.sample_request import SampleRequest


class AnalysisInputResolver:
    """Reuse only a source-bound conversion pair, never unrelated latest files."""

    def resolve(self, request: SampleRequest) -> dict[str, str]:
        if not request.reuse_existing_analysis_inputs:
            return {}
        raw = Path(request.raw_file)
        root = Path(request.analysis_dir) if request.analysis_dir else None
        if not raw.is_file() or root is None or not root.is_dir():
            return {}
        with raw.open('rb') as handle:
            raw_sha = hashlib.file_digest(handle, 'sha256').hexdigest()
        scan_sha=None
        if raw.suffix.lower()=='.wiff':
            scan=Path(getattr(request,'raw_scan_file','') or str(raw)+'.scan')
            if not scan.is_file():return {}
            with scan.open('rb') as handle:scan_sha=hashlib.file_digest(handle,'sha256').hexdigest()
        for manifest in sorted(root.glob('**/conversion_manifest.json'), key=lambda p:p.stat().st_mtime, reverse=True):
            try:
                value = json.loads(manifest.read_text(encoding='utf-8'))
                check = value.get('conversion_validation', {})
                if check.get('status') != 'passed' or raw_sha not in value.get('source_hashes', {}).values():
                    continue
                if scan_sha and scan_sha not in value.get('source_hashes',{}).values():continue
                paths = {'mzml':Path(value['outputs']['mzml']), 'mgf':Path(value['outputs']['mgf_ms2'])}
                if any(getattr(request,k) and Path(getattr(request,k)).resolve() != p.resolve() for k,p in paths.items()):
                    continue
                valid = True
                for key, path in paths.items():
                    with path.open('rb') as handle:
                        valid &= hashlib.file_digest(handle, 'sha256').hexdigest() == check.get(key+'_sha256')
                if valid:
                    return {key:str(path) for key,path in paths.items() if not getattr(request,key)}
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return {}

