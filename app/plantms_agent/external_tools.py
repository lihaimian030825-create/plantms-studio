from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from .config import AppConfig


def _installed_proteowizard_candidates() -> tuple[Path, ...]:
    """Return installer-managed ProteoWizard locations, newest build first."""
    roots = [
        Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Apps",
        Path(r"C:\Program Files\ProteoWizard"),
        Path(r"C:\Program Files (x86)\ProteoWizard"),
    ]
    matches: list[Path] = []
    for root in roots:
        if not root.is_dir():
            continue
        matches.extend(path for path in root.glob("ProteoWizard*/msconvert.exe") if path.is_file())
        matches.extend(path for path in root.glob("*/msconvert.exe") if path.is_file())
    return tuple(sorted(set(matches), key=lambda path: str(path).lower(), reverse=True))


@dataclass(frozen=True)
class ExternalTool:
    key: str
    name: str
    role: str
    exe_name: str
    candidates: tuple[Path, ...]
    required_for_general: bool = False
    required_for_sciex: bool = False


def tool_registry(config_or_tools_dir: AppConfig | Path) -> list[ExternalTool]:
    if isinstance(config_or_tools_dir, AppConfig):
        config = config_or_tools_dir
        tools_dir = config.tools_dir
        explicit = {
            "sirius": config.sirius_exe,
            "mzmine": config.mzmine_exe,
            "peakview": config.peakview_exe,
            "proteowizard": config.msconvert_exe,
        }
    else:
        tools_dir = config_or_tools_dir
        explicit = {"sirius": None, "mzmine": None, "peakview": None, "proteowizard": None}
    return [
        ExternalTool(
            "sirius",
            "SIRIUS",
            "公式、结构和 CANOPUS 类别支持；只有导出到当前样品结果后才算证据。",
            "sirius.exe",
            tuple(
                path
                for path in (
                    explicit["sirius"],
                    tools_dir / "sirius" / "sirius.exe",
                    tools_dir / "sirius" / "sirius" / "sirius.exe",
                    tools_dir / "SIRIUS" / "sirius.exe",
                    tools_dir / "SIRIUS" / "sirius" / "sirius.exe",
                    Path(r"C:\Program Files\SIRIUS\sirius.exe"),
                    Path(r"C:\Program Files\SIRIUS 6\sirius.exe"),
                )
                if path
            ),
        ),
        ExternalTool(
            "mzmine",
            "MZmine",
            "通用版正式特征表路线；需要 batch/XML 或可验证导出表才算证据。",
            "MZmine.exe",
            tuple(
                path
                for path in (
                    explicit["mzmine"],
                    tools_dir / "mzmine" / "bin" / "MZmine.exe",
                    tools_dir / "MZmine" / "bin" / "MZmine.exe",
                    tools_dir / "mzmine" / "MZmine.exe",
                    tools_dir / "MZmine" / "MZmine.exe",
                    tools_dir / "mzmine" / "mzmine_console.exe",
                    tools_dir / "MZmine" / "mzmine_console.exe",
                )
                if path
            ),
            required_for_general=True,
            required_for_sciex=True,
        ),
        ExternalTool(
            "peakview",
            "PeakView / Analyst",
            "SCIEX 增强版候选级 XIC/MS1/MS2 复核；截图或文本导出才算证据。",
            "PeakView.exe",
            tuple(
                path
                for path in (
                    explicit["peakview"],
                    Path(r"C:\Program Files\SCIEX\PeakView\PeakView.exe"),
                    Path(r"C:\Program Files (x86)\SCIEX\PeakView\PeakView.exe"),
                    Path(r"C:\Program Files (x86)\Analyst\bin\Analyst.exe"),
                    Path(r"D:\Bin\PeakView.exe"),
                    tools_dir / "PeakView" / "PeakView.exe",
                    tools_dir / "Analyst" / "Analyst.exe",
                )
                if path
            ),
            required_for_sciex=True,
        ),
        ExternalTool(
            "proteowizard",
            "ProteoWizard",
            "原始数据转 mzML/MGF；转换 QA 通过才算完成。",
            "msconvert.exe",
            tuple(
                path
                for path in (
                    explicit["proteowizard"],
                    tools_dir / "msconvert.exe",
                    tools_dir / "ProteoWizard" / "msconvert.exe",
                    tools_dir / "ProteoWizard" / "ProteoWizard 3.0.0" / "msconvert.exe",
                    Path(r"C:\Program Files\ProteoWizard\ProteoWizard 3.0.0\msconvert.exe"),
                    *_installed_proteowizard_candidates(),
                )
                if path
            ),
            required_for_sciex=True,
        ),
    ]


def discover_external_tools(config_or_tools_dir: AppConfig | Path) -> dict[str, dict[str, Any]]:
    config = config_or_tools_dir if isinstance(config_or_tools_dir, AppConfig) else AppConfig(tools_dir=config_or_tools_dir)
    found: dict[str, dict[str, Any]] = {}
    for tool in tool_registry(config):
        path = _resolve_tool_path(str(config.tools_dir), tool.key, _explicit_tool_path(config, tool.key))
        found[tool.key] = {
            "key": tool.key,
            "name": tool.name,
            "role": tool.role,
            "available": path is not None,
            "path": str(path) if path else "",
            "required_for_general": tool.required_for_general,
            "required_for_sciex": tool.required_for_sciex,
            "evidence_warning": "打开软件不等于证据；必须产生当前样品的导出文件、截图或审计表。",
        }
    return found


def build_environment_report(config: AppConfig) -> dict[str, Any]:
    tools = discover_external_tools(config)
    checks: list[dict[str, Any]] = []

    def add(key: str, label: str, ok: bool, required: bool, detail: str, path: Path | str | None = None) -> None:
        checks.append(
            {
                "key": key,
                "label": label,
                "status": "pass" if ok else "fail" if required else "warn",
                "required": required,
                "detail": detail,
                "path": str(path or ""),
            }
        )

    add("edition", "软件版本", config.edition in {"general", "sciex_enhanced"}, True, _edition_label(config.edition))
    add("skill_dir", "Skill 路径", not config.validate(), True, "找到核心 skill 脚本" if not config.validate() else "; ".join(config.validate()), config.skill_dir)
    add("tools_dir", "工具目录", config.tools_dir.exists(), True, "工具目录存在" if config.tools_dir.exists() else "工具目录不存在", config.tools_dir)
    add("run_root", "运行输出目录", _mkdir_ok(config.run_root), True, "可写" if config.run_root.exists() else "不可写", config.run_root)
    add("knowledge_base_dir", "知识库目录", _mkdir_ok(config.knowledge_base_dir), True, "可写" if config.knowledge_base_dir.exists() else "不可写", config.knowledge_base_dir)
    add("pubchem_cache_db", "PubChem 本地库", _sqlite_parent_ok(config.pubchem_cache_db), True, "缓存库路径可写" if _sqlite_parent_ok(config.pubchem_cache_db) else "缓存库目录不可写", config.pubchem_cache_db)
    spectral_library_dir = config.knowledge_base_dir / "spectral_libraries"
    spectral_library_count = len(list(spectral_library_dir.glob("*.mgf"))) if spectral_library_dir.exists() else 0
    add(
        "experimental_msms_libraries",
        "实验 MS/MS 谱库",
        spectral_library_count > 0,
        False,
        f"已配置 {spectral_library_count} 个本地 MGF 谱库" if spectral_library_count else "未配置；身份层会记录 blocked_missing_input",
        spectral_library_dir,
    )
    add("python_exe", "Python", config.python_exe.exists(), True, "Python 可执行文件存在" if config.python_exe.exists() else "Python 不存在", config.python_exe)
    add(
        "mzmine_batch_template",
        "MZmine batch 模板",
        bool(config.mzmine_batch_template and config.mzmine_batch_template.exists()),
        False,
        "已配置验证模板" if config.mzmine_batch_template and config.mzmine_batch_template.exists() else "未配置；MZmine 正式 batch 会停在模板需求",
        config.mzmine_batch_template or "",
    )

    package_requirements = ["PySide6", "qfluentwidgets", "pymzml"]
    for package in package_requirements:
        available = importlib.util.find_spec(package) is not None
        if not available and package == "pymzml":
            worker_root = config.python_exe.parent / "_worker_internal"
            available = (worker_root / package).exists() or (worker_root / f"{package}.py").exists()
        add(
            f"python_package:{package}",
            f"Python 包 {package}",
            available,
            True,
            "可导入" if available else "未安装",
        )

    for key, tool in tools.items():
        required = bool(tool["required_for_general"]) if config.edition == "general" else bool(tool["required_for_general"] or tool["required_for_sciex"])
        add(f"tool:{key}", tool["name"], bool(tool["available"]), required, "已找到" if tool["available"] else "未找到", tool.get("path"))

    mzmine_license = _mzmine_wiff2_license(config.tools_dir)
    add(
        "license:mzmine_wiff2",
        "MZmine SCIEX WIFF2 许可证",
        mzmine_license.exists(),
        config.edition == "sciex_enhanced",
        "已找到 _mzmine.license" if mzmine_license.exists() else "缺 _mzmine.license；WIFF2 no-GUI vendor route 会降级",
        mzmine_license,
    )

    analyst_interop = _analyst_interop_dll(config)
    add(
        "license:analyst_interop",
        "Analyst/PeakView COM 组件",
        analyst_interop.exists(),
        config.edition == "sciex_enhanced",
        "已找到 Interop.ExploreDataObjects.dll" if analyst_interop.exists() else "缺 Interop.ExploreDataObjects.dll；COM XIC 路线会降级",
        analyst_interop,
    )

    required_failures = [check for check in checks if check["required"] and check["status"] == "fail"]
    sciex_failures = [
        check
        for check in checks
        if check["key"] in {"tool:peakview", "tool:proteowizard", "license:mzmine_wiff2", "license:analyst_interop"}
        and check["status"] != "pass"
    ]
    return {
        "edition": config.edition,
        "edition_label": _edition_label(config.edition),
        "config_path": str(config.config_path),
        "portable_general_ready": not [check for check in checks if check["required"] and check["status"] == "fail" and not check["key"].startswith("license:")],
        "sciex_enhanced_ready": not sciex_failures,
        "overall_status": "pass" if not required_failures else "blocked",
        "checks": checks,
        "tools": tools,
    }


def open_external_tool(config_or_tools_dir: AppConfig | Path, key: str) -> dict[str, Any]:
    config = config_or_tools_dir if isinstance(config_or_tools_dir, AppConfig) else AppConfig(tools_dir=config_or_tools_dir)
    if key == "tools_folder":
        Path(config.tools_dir).mkdir(parents=True, exist_ok=True)
        subprocess.Popen(["explorer", str(config.tools_dir)])
        return {"key": key, "opened": True, "path": str(config.tools_dir)}
    if key == "knowledge_base_folder":
        Path(config.knowledge_base_dir).mkdir(parents=True, exist_ok=True)
        subprocess.Popen(["explorer", str(config.knowledge_base_dir)])
        return {"key": key, "opened": True, "path": str(config.knowledge_base_dir)}
    tools = {tool.key: tool for tool in tool_registry(config)}
    if key not in tools:
        return {"key": key, "opened": False, "error": "unknown_tool"}
    path = _resolve_tool_path(str(config.tools_dir), key, _explicit_tool_path(config, key))
    if path is None:
        return {"key": key, "opened": False, "error": "tool_not_found"}
    subprocess.Popen([str(path)], cwd=str(path.parent))
    return {"key": key, "opened": True, "path": str(path), "warning": "opened_only_not_evidence"}


@lru_cache(maxsize=64)
def _resolve_tool_path(tools_dir_text: str, key: str, explicit_path_text: str = "") -> Path | None:
    tools_dir = Path(tools_dir_text)
    explicit = Path(explicit_path_text) if explicit_path_text else None
    search_dirs = [
        tools_dir,
        Path(r"C:\Program Files\ProteoWizard\ProteoWizard 3.0.0"),
        Path(r"C:\Program Files\SIRIUS"),
        Path(r"C:\Program Files\SIRIUS 6"),
    ]
    config = AppConfig(tools_dir=tools_dir)
    registry = {tool.key: tool for tool in tool_registry(config)}
    tool = registry[key]
    if explicit and explicit.exists():
        return explicit
    for candidate in tool.candidates:
        if candidate.exists():
            return candidate
    for search_dir in search_dirs:
        if not search_dir.exists():
            continue
        matches = sorted(
            (path for path in search_dir.rglob(tool.exe_name) if path.is_file()),
            key=lambda path: (len(path.parts), str(path).lower()),
        )
        if matches:
            return matches[0]
    return None


def _explicit_tool_path(config: AppConfig, key: str) -> str:
    path = {
        "sirius": config.sirius_exe,
        "mzmine": config.mzmine_exe,
        "peakview": config.peakview_exe,
        "proteowizard": config.msconvert_exe,
    }.get(key)
    return str(path) if path else ""


def _mkdir_ok(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".plantms_write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def _sqlite_parent_ok(path: Path) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        probe = path.parent / ".plantms_pubchem_write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def _mzmine_wiff2_license(tools_dir: Path) -> Path:
    return tools_dir / "mzmine" / "external_tools" / "sciex_wiff2" / "Server-win10-x64" / "_mzmine.license"


def _analyst_interop_dll(config: AppConfig) -> Path:
    candidates = [
        Path(r"C:\Program Files (x86)\Analyst\bin\Interop.ExploreDataObjects.dll"),
        Path(r"C:\Program Files\SCIEX\PeakView\Interop.ExploreDataObjects.dll"),
        Path(r"D:\Bin\Interop.ExploreDataObjects.dll"),
    ]
    if config.peakview_exe:
        candidates.insert(0, config.peakview_exe.parent / "Interop.ExploreDataObjects.dll")
    tools_candidate = config.tools_dir / "Interop.ExploreDataObjects.dll"
    candidates.insert(0, tools_candidate)
    for path in candidates:
        if path.exists():
            return path
    if config.tools_dir.exists():
        matches = sorted(config.tools_dir.rglob("Interop.ExploreDataObjects.dll"), key=lambda path: (len(path.parts), str(path).lower()))
        if matches:
            return matches[0]
    return candidates[0]


def _edition_label(edition: str) -> str:
    return {
        "general": "通用版：mzML/MGF + MZmine/EIC，可在普通电脑复现",
        "sciex_enhanced": "SCIEX 增强版：启用 PeakView/Analyst/vendor evidence",
    }.get(edition, f"未知版本：{edition}")
