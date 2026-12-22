"""Execution identity recorded only for newly created executions."""
import hashlib
import sys
from pathlib import Path
from . import __version__

def execution_provenance(config):
    paths=[Path(sys.executable)] if getattr(sys,'frozen',False) else sorted(Path(__file__).parent.rglob('*.py'))
    scripts=Path(config.scripts_dir)
    paths+=sorted(scripts.glob('*.py'))
    paths+=sorted(scripts.glob('*.ps1'))
    digest=hashlib.sha256()
    for p in paths:
        digest.update(p.name.encode('utf-8'))
        with p.open('rb') as f:digest.update(hashlib.file_digest(f,'sha256').digest())
    return dict(app_version=__version__,engine_fingerprint=digest.hexdigest())
