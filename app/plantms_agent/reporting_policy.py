"""Load the same reporting contract executed by the bundled analysis scripts."""
import importlib.util
from .config import _bundle_root

_path = _bundle_root() / 'skill' / 'scripts' / 'reporting_contract.py'
_spec = importlib.util.spec_from_file_location('_plantms_reporting_contract', _path)
if _spec is None or _spec.loader is None:
    raise RuntimeError('reporting_contract_unavailable')
_contract = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_contract)
admission = _contract.admission
is_retraceable = _contract.is_retraceable
annotate_reporting = _contract.annotate_reporting
POLICY_VERSION = _contract.POLICY_VERSION
