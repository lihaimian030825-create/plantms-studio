from __future__ import annotations

import json
import os
import sys
import tempfile
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit


APP_NAME = "PlantMS Studio"
CONFIG_SCHEMA_VERSION = 7
APP_DIR = Path(os.environ.get("PLANTMS_APP_DIR", Path(os.environ.get("LOCALAPPDATA", Path.home())) / APP_NAME))
CONFIG_PATH = Path(os.environ.get("PLANTMS_CONFIG", APP_DIR / "config.json"))


def _project_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def _bundle_root() -> Path:
    bundled = getattr(sys, "_MEIPASS", "")
    return Path(bundled) if bundled else _project_root()


def _default_skill_dir() -> Path:
    env = os.environ.get("PLANTMS_SKILL_DIR")
    if env:
        return Path(env)
    bundled_skill = _bundle_root() / "skill"
    if getattr(sys, "frozen", False) and (bundled_skill / "SKILL.md").exists():
        return bundled_skill
    home_skill = Path.home() / ".codex" / "skills" / "blue-honeysuckle-ms-analysis"
    if (home_skill / "SKILL.md").exists():
        return home_skill
    if (bundled_skill / "SKILL.md").exists():
        return bundled_skill
    return _project_root() / "skill"


def _default_tools_dir() -> Path:
    env = os.environ.get("PLANTMS_TOOLS_DIR")
    if env:
        return Path(env)
    project_tools = _project_root() / "tools"
    user_tools = APP_DIR / "tools"
    legacy_skill_tools = _project_root() / "skill" / "tools"
    known_tools_dirs = [user_tools, project_tools, legacy_skill_tools]
    for tools_dir in known_tools_dirs:
        if _looks_like_ms_tools_dir(tools_dir):
            return tools_dir
    return project_tools


def _looks_like_ms_tools_dir(path: Path) -> bool:
    return any(
        candidate.exists()
        for candidate in (
            path / "msconvert.exe",
            path / "mzmine" / "mzmine.exe",
            path / "mzmine" / "mzmine_console.exe",
            path / "sirius" / "sirius" / "sirius.exe",
        )
    )


def _default_run_root() -> Path:
    return Path(os.environ.get("PLANTMS_RUN_ROOT", APP_DIR / "runs"))


def _default_knowledge_base_dir() -> Path:
    return Path(os.environ.get("PLANTMS_KNOWLEDGE_BASE_DIR", APP_DIR / "knowledge_base"))


def _default_pubchem_cache_db() -> Path:
    return Path(os.environ.get("PLANTMS_PUBCHEM_CACHE_DB", _default_knowledge_base_dir() / "pubchem_local_cache.sqlite"))


def _default_python_exe() -> Path:
    env = os.environ.get("PLANTMS_PYTHON_EXE")
    if env:
        return _normalize_python_exe(Path(env))
    if getattr(sys, "frozen", False):
        worker = Path(sys.executable).resolve().with_name("PlantMS-Worker.exe")
        if worker.exists():
            return worker
    return _normalize_python_exe(Path(sys.executable))


def _default_ai_model() -> str:
    return os.environ.get("PLANTMS_AI_MODEL", "gpt-5.6-terra").strip() or "gpt-5.6-terra"


def _default_literature_ai_model() -> str:
    return _default_ai_model()


def normalize_literature_ai_model(value: str) -> str:
    model = str(value or "").strip() or _default_literature_ai_model()
    return model


def normalize_ai_base_url(value: str) -> str:
    text = str(value or "").strip().rstrip("/")
    if not text:
        text = "https://api.openai.com/v1"
    parsed = urlsplit(text)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("AI API 地址必须是完整的 HTTP(S) URL")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("AI API 地址不能包含凭据、查询参数或片段")
    is_loopback = parsed.hostname.lower() in {"localhost", "127.0.0.1", "::1"}
    if parsed.scheme != "https" and not is_loopback:
        raise ValueError("非本机 AI API 地址必须使用 HTTPS")
    path = parsed.path.rstrip("/")
    if not path:
        path = "/v1"
    return urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))


def _default_ai_base_url() -> str:
    value = (
        os.environ.get("PLANTMS_AI_BASE_URL")
        or os.environ.get("OPENAI_BASE_URL")
        or "https://api.openai.com/v1"
    )
    return normalize_ai_base_url(value)


def _runtime_skill_dir(data: dict) -> Path:
    """Keep a frozen release bound to the Skill shipped beside that release."""
    if getattr(sys, "frozen", False) and not os.environ.get("PLANTMS_SKILL_DIR"):
        return _bundle_root() / "skill"
    configured = _path_from_config(data, "skill_dir", _default_skill_dir())
    return configured if (configured / "SKILL.md").exists() else _default_skill_dir()


def _runtime_python_exe(data: dict) -> Path:
    """Use the co-located worker after a portable release is moved or installed."""
    if getattr(sys, "frozen", False) and not os.environ.get("PLANTMS_PYTHON_EXE"):
        return Path(sys.executable).resolve().with_name("PlantMS-Worker.exe")
    configured = _normalize_python_exe(_path_from_config(data, "python_exe", _default_python_exe()))
    return configured if configured.exists() else _default_python_exe()


def _runtime_tools_dir(data: dict) -> Path:
    """Ignore a tools path left behind by an older or removed installation."""
    if os.environ.get("PLANTMS_TOOLS_DIR"):
        return _default_tools_dir()
    configured = _path_from_config(data, "tools_dir", _default_tools_dir())
    if _looks_like_ms_tools_dir(configured):
        return configured
    discovered = _default_tools_dir()
    if _looks_like_ms_tools_dir(discovered) or not configured.exists():
        return discovered
    return configured


def _normalize_python_exe(path: Path) -> Path:
    if path.name.lower() == "pythonw.exe":
        console_python = path.with_name("python.exe")
        if console_python.exists():
            return console_python
    return path


def _load_config_file() -> dict:
    if not CONFIG_PATH.exists():
        return {}
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _repair_mojibake_text(value: str) -> str:
    markers = ("瀹", "獙", "锛", "鎵", "涓", "鐩", "绋")
    if not any(marker in value for marker in markers):
        return value
    for source_encoding in ("gbk", "cp936"):
        try:
            repaired = value.encode(source_encoding).decode("utf-8")
        except UnicodeError:
            continue
        if repaired and repaired != value:
            return repaired
    return value


def _repair_path_if_needed(path: Path) -> Path:
    text = str(path)
    repaired = _repair_mojibake_text(text)
    repaired_path = Path(repaired)
    if repaired != text and repaired_path.exists():
        return repaired_path
    return path


def _path_from_config(data: dict, key: str, default: Path) -> Path:
    env_name = f"PLANTMS_{key.upper()}"
    if os.environ.get(env_name):
        return _repair_path_if_needed(Path(str(os.environ[env_name])))
    value = data.get(key)
    return _repair_path_if_needed(Path(str(value))) if value else default


def _optional_path(data: dict, key: str) -> Path | None:
    env_name = f"PLANTMS_{key.upper()}"
    value = os.environ.get(env_name) or data.get(key)
    text = str(value or "").strip()
    return _repair_path_if_needed(Path(text)) if text else None


def _runtime_msconvert_exe(data: dict) -> Path | None:
    configured = _optional_path(data, "msconvert_exe")
    if configured and configured.is_file():
        return configured
    local_apps = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Apps"
    roots = [local_apps, Path(r"C:\Program Files\ProteoWizard"), Path(r"C:\Program Files (x86)\ProteoWizard")]
    matches: list[Path] = []
    for root in roots:
        if root.is_dir():
            matches.extend(path for path in root.glob("ProteoWizard*/msconvert.exe") if path.is_file())
            matches.extend(path for path in root.glob("*/msconvert.exe") if path.is_file())
    return sorted(set(matches), key=lambda path: str(path).lower(), reverse=True)[0] if matches else None


@dataclass(frozen=True)
class AppConfig:
    skill_dir: Path = _default_skill_dir()
    tools_dir: Path = _default_tools_dir()
    run_root: Path = _default_run_root()
    knowledge_base_dir: Path = _default_knowledge_base_dir()
    python_exe: Path = _default_python_exe()
    edition: str = "general"
    peakview_exe: Path | None = None
    msconvert_exe: Path | None = None
    mzmine_exe: Path | None = None
    sirius_exe: Path | None = None
    mzmine_batch_template: Path | None = None
    pubchem_cache_db: Path = _default_pubchem_cache_db()
    ai_base_url: str = field(default_factory=_default_ai_base_url)
    ai_model: str = field(default_factory=_default_ai_model)
    # Compatibility mirror for older workers/configs, never a second routing choice.
    literature_ai_model: str = ""
    ai_reasoning_effort: str = "medium"
    # Opt-in for tasks started in this GUI session; never purge old projects.
    cleanup_after_success: bool = False
    cache_warning_gib: int = 10
    app_instance_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    config_path: Path = CONFIG_PATH
    schema_version: int = CONFIG_SCHEMA_VERSION

    def __post_init__(self) -> None:
        model = str(self.ai_model or "").strip() or _default_ai_model()
        object.__setattr__(self, "ai_model", model)
        object.__setattr__(self, "literature_ai_model", model)
        object.__setattr__(self, "cleanup_after_success", self.cleanup_after_success is True)
        if isinstance(self.cache_warning_gib, bool) or not isinstance(self.cache_warning_gib, int) or not 1 <= self.cache_warning_gib <= 1000:
            object.__setattr__(self, "cache_warning_gib", 10)

    @classmethod
    def load(cls) -> "AppConfig":
        data = _load_config_file()
        edition = os.environ.get("PLANTMS_EDITION") or str(data.get("edition") or "general")
        ai_base_url = (
            os.environ.get("PLANTMS_AI_BASE_URL")
            or os.environ.get("OPENAI_BASE_URL")
            or str(data.get("ai_base_url") or _default_ai_base_url())
        )
        # The existing primary selection wins during migration. Legacy extraction
        # settings are used only if there has never been a primary selection.
        ai_model = next((str(value).strip() for value in (
            os.environ.get("PLANTMS_AI_MODEL"), data.get("ai_model"),
            os.environ.get("PLANTMS_LITERATURE_AI_MODEL"), data.get("literature_ai_model"),
        ) if str(value or "").strip()), _default_ai_model())
        return cls(
            skill_dir=_runtime_skill_dir(data),
            tools_dir=_runtime_tools_dir(data),
            run_root=_path_from_config(data, "run_root", _default_run_root()),
            knowledge_base_dir=_path_from_config(data, "knowledge_base_dir", _default_knowledge_base_dir()),
            python_exe=_runtime_python_exe(data),
            edition=edition,
            peakview_exe=_optional_path(data, "peakview_exe"),
            msconvert_exe=_runtime_msconvert_exe(data),
            mzmine_exe=_optional_path(data, "mzmine_exe"),
            sirius_exe=_optional_path(data, "sirius_exe"),
            mzmine_batch_template=_optional_path(data, "mzmine_batch_template"),
            pubchem_cache_db=_path_from_config(data, "pubchem_cache_db", _default_pubchem_cache_db()),
            ai_base_url=normalize_ai_base_url(ai_base_url),
            ai_model=ai_model.strip() or _default_ai_model(),
            ai_reasoning_effort=str(data.get("ai_reasoning_effort") or "medium"),
            cleanup_after_success=data.get("cleanup_after_success") is True,
            cache_warning_gib=data.get("cache_warning_gib", 10),
            app_instance_id=str(data.get("app_instance_id") or uuid.uuid4().hex),
            config_path=CONFIG_PATH,
            schema_version=max(CONFIG_SCHEMA_VERSION, int(data.get("schema_version") or CONFIG_SCHEMA_VERSION)),
        )

    @property
    def scripts_dir(self) -> Path:
        return self.skill_dir / "scripts"

    @property
    def app_data_dir(self) -> Path:
        return self.config_path.parent

    @property
    def logs_dir(self) -> Path:
        return self.app_data_dir / "logs"

    def with_updates(self, **updates: object) -> "AppConfig":
        # Old callers may still use the alias; it changes the single shared model.
        if "literature_ai_model" in updates and "ai_model" not in updates:
            updates["ai_model"] = updates["literature_ai_model"]
        updates.pop("literature_ai_model", None)
        normalized: dict[str, object] = {}
        path_keys = {
            "skill_dir",
            "tools_dir",
            "run_root",
            "knowledge_base_dir",
            "python_exe",
            "peakview_exe",
            "msconvert_exe",
            "mzmine_exe",
            "sirius_exe",
            "mzmine_batch_template",
            "pubchem_cache_db",
        }
        for key, value in updates.items():
            if key in path_keys:
                text = str(value or "").strip()
                if key.endswith("_exe") and not text:
                    normalized[key] = None
                elif text:
                    path = Path(text)
                    normalized[key] = _normalize_python_exe(path) if key == "python_exe" else path
            elif key == "edition":
                normalized[key] = str(value or "general").strip() or "general"
            elif key == "ai_base_url":
                normalized[key] = normalize_ai_base_url(str(value or ""))
            elif key == "ai_model":
                normalized[key] = str(value or _default_ai_model()).strip() or _default_ai_model()
            elif key == "ai_reasoning_effort":
                normalized[key] = str(value or "medium").strip() or "medium"
            else:
                normalized[key] = value
        return replace(self, **normalized)

    def save(self) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": CONFIG_SCHEMA_VERSION,
            "edition": self.edition,
            "skill_dir": str(self.skill_dir),
            "tools_dir": str(self.tools_dir),
            "run_root": str(self.run_root),
            "knowledge_base_dir": str(self.knowledge_base_dir),
            "python_exe": str(self.python_exe),
            "peakview_exe": str(self.peakview_exe) if self.peakview_exe else "",
            "msconvert_exe": str(self.msconvert_exe) if self.msconvert_exe else "",
            "mzmine_exe": str(self.mzmine_exe) if self.mzmine_exe else "",
            "sirius_exe": str(self.sirius_exe) if self.sirius_exe else "",
            "mzmine_batch_template": str(self.mzmine_batch_template) if self.mzmine_batch_template else "",
            "pubchem_cache_db": str(self.pubchem_cache_db),
            "ai_base_url": self.ai_base_url,
            "ai_model": self.ai_model,
            "literature_ai_model": self.literature_ai_model,
            "ai_reasoning_effort": self.ai_reasoning_effort,
            "cleanup_after_success": self.cleanup_after_success,
            "cache_warning_gib": self.cache_warning_gib,
            "app_instance_id": self.app_instance_id,
        }
        serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=self.config_path.parent,
            prefix=f".{self.config_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            handle.write(serialized)
            temp_path = Path(handle.name)
        temp_path.replace(self.config_path)

    def validate(self) -> list[str]:
        problems: list[str] = []
        required = [
            self.skill_dir / "SKILL.md",
            self.scripts_dir / "run_lcmsms_analysis_agent.py",
            self.scripts_dir / "run_final_lcmsms_pipeline.py",
            self.scripts_dir / "build_candidate_identity_assignment.py",
            self.scripts_dir / "build_script_role_catalog.py",
            self.scripts_dir / "build_script_value_audit.py",
            self.scripts_dir / "build_feature_detection_overview.py",
            self.scripts_dir / "build_ms1_ms2_linkage_overview.py",
            self.scripts_dir / "build_identity_evidence_overview.py",
            self.scripts_dir / "scan_local_literature_ms_tables.py",
            self.scripts_dir / "build_private_literature_ms_library.py",
            self.scripts_dir / "audit_literature_extraction_quality.py",
            self.scripts_dir / "benchmark_literature_ai_extraction.py",
            self.scripts_dir / "run_analyst_com_dad_export.py",
            self.scripts_dir / "plantms_dad_bridge.ps1",
        ]
        for path in required:
            if not path.exists():
                problems.append(f"missing:{path}")
        if self.edition not in {"general", "sciex_enhanced"}:
            problems.append("edition:must_be_general_or_sciex_enhanced")
        if self.ai_reasoning_effort not in {"none", "low", "medium", "high", "xhigh", "max"}:
            problems.append("ai_reasoning_effort:invalid")
        try:
            normalize_ai_base_url(self.ai_base_url)
        except ValueError:
            problems.append("ai_base_url:invalid")
        return problems
