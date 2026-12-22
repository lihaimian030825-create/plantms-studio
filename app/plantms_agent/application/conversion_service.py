from __future__ import annotations

import json
import shutil
import uuid
import hashlib
from pathlib import Path
from typing import Any

from ..config import AppConfig
from ..domain.run_record import RunRecord
from ..external_tools import discover_external_tools
from .input_resolver import AnalysisInputResolver
from .runtime_port import WorkflowRuntime


class ConversionService:
    """Raw conversion, MGF parsing, and review-only MSP generation."""

    def __init__(self, config: AppConfig, resolver: AnalysisInputResolver, runtime: WorkflowRuntime) -> None:
        self.config = config
        self.resolver = resolver
        self.runtime = runtime

    def _resolve_existing(self, record: RunRecord) -> None:
        for key, value in self.resolver.resolve(record.request).items():
            setattr(record.request, key, value)
            record.artifacts[f"auto_detected_{key}"] = value

    def run_if_needed(self, record: RunRecord) -> None:
        req = record.request
        if not req.allow_partial_conversion:
            self._resolve_existing(record)
        if req.mzml and req.mgf and not req.allow_partial_conversion:
            self.runtime.emit_event(record, "conversion", "complete", "Existing mzML/MGF conversion files were detected")
            return
        tools = discover_external_tools(self.config)
        msconvert_text = str((tools.get("proteowizard") or {}).get("path") or "").strip()
        msconvert = Path(msconvert_text) if msconvert_text else None
        if msconvert is None or not msconvert.is_file():
            record.blockers.append("blocked_missing_proteowizard")
            self.runtime.emit_event(record, "conversion", "needs_user", "缺少ProteoWizard，无法把WIFF转换为mzML/MGF", {
                "required_tool": "ProteoWizard msconvert",
                "official_download": "https://proteowizard.sourceforge.io/download.html",
                "alternative": "提供同一原始文件转换得到的mzML和MGF",
            })
            self.runtime.set_run_status(record, "needs_user", "缺少ProteoWizard；请安装后继续，或提供mzML/MGF")
            return
        out_dir = Path(req.analysis_dir) / "conversion"
        if req.allow_partial_conversion:
            out_dir = out_dir / ('partial_' + uuid.uuid4().hex[:12])
            req.mzml = req.mgf = ''
            self.runtime.emit_event(record, 'conversion', 'running',
                                    '已允许部分数据筛查：检查全部扫描，排除异常周期并核对剩余谱图；不修改原始文件')
        conversion_raw = self.prepare_raw(record, out_dir)
        command = [
            str(self.config.python_exe), str(self.config.scripts_dir / "convert_raw_dual_route.py"),
            "--raw", str(conversion_raw), "--out-dir", str(out_dir), "--tools-dir", str(msconvert.parent),
            "--msconvert-exe", str(msconvert),
        ]
        if req.allow_partial_conversion:
            command.append('--allow-partial-conversion')
        result = self.runtime.run_command(record, command, "conversion")
        manifest_path = out_dir / "conversion_manifest.json"
        record.artifacts["conversion_manifest"] = str(manifest_path)
        if result.returncode != 0:
            record.blockers.append("raw_conversion_failed")
            self.runtime.emit_event(record, "conversion", "blocked", "WIFF转mzML/MGF失败，请查看conversion日志", {"log": record.artifacts.get("conversion_log", "")})
            self.runtime.set_run_status(record, "blocked", "WIFF转mzML/MGF失败")
            return
        if manifest_path.exists():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                manifest = {}
            outputs = manifest.get("outputs", {}) if isinstance(manifest, dict) else {}
            if req.allow_partial_conversion:
                if manifest.get('retained_array_verification') != 'passed' or manifest.get('source_hashes_unchanged') is not True:
                    raise ValueError('partial_conversion_verification_missing')
                if manifest.get('partial_data'):
                    record.artifacts['partial_data_manifest'] = str(manifest_path)
                    record.artifacts['partial_data_summary'] = (
                        f"部分数据分析：排除{manifest['excluded_cycles']}个采集周期、{manifest['excluded_spectra']}张谱；"
                        f"保留{manifest['retained_spectra']}/{manifest['original_spectra']}张谱。跨缺口特征不进入匹配。")
                    record.artifacts['excluded_scans'] = str(outputs['excluded_scans'])
            req.mzml = req.mzml or str(outputs.get("mzml", ""))
            req.mgf = req.mgf or str(outputs.get("mgf_ms2", ""))
            if req.mzml: record.artifacts["auto_detected_mzml"] = req.mzml
            if req.mgf: record.artifacts["auto_detected_mgf"] = req.mgf
        self._resolve_existing(record)
        if not req.mzml or not req.mgf:
            record.blockers.append("conversion_outputs_missing")
            self.runtime.emit_event(record, "conversion", "blocked", "转换结束，但没有找到mzML/MGF输出")
            self.runtime.set_run_status(record, "blocked", "转换结束但缺少mzML/MGF输出")
            return
        self.runtime.emit_event(record, "conversion", "complete", record.artifacts.get('partial_data_summary') or "WIFF已转换为mzML/MGF", {"mzml": req.mzml, "mgf": req.mgf})

    def resume_after_dependency_install(self, record: RunRecord) -> None:
        allowed_blockers = {"blocked_missing_proteowizard", "raw_conversion_failed"}
        if record.status not in {"needs_user", "blocked"} or not allowed_blockers.intersection(
            record.blockers
        ):
            raise ValueError("run_is_not_waiting_for_proteowizard")
        tools = discover_external_tools(self.config)
        msconvert_text = str((tools.get("proteowizard") or {}).get("path") or "").strip()
        if not msconvert_text or not Path(msconvert_text).is_file():
            raise ValueError("proteowizard_msconvert_is_still_missing")
        record.blockers = [item for item in record.blockers if item not in allowed_blockers]
        self.runtime.emit_event(
            record,
            "conversion_dependency",
            "complete",
            "ProteoWizard detected; resume the existing run",
            {"msconvert": msconvert_text},
        )
        self.runtime.set_run_status(record, "running", "ProteoWizard detected; resuming analysis")

    def build_review_msp(self, record: RunRecord) -> None:
        req = record.request
        mgf = Path(req.mgf)
        if not mgf.exists():
            return
        out_dir = Path(req.analysis_dir) / "conversion" / "msp_from_mgf"
        out_dir.mkdir(parents=True, exist_ok=True)
        msp = out_dir / f"{mgf.stem}_review_only_from_mgf.msp"
        summary = out_dir / "msp_from_mgf_summary.json"
        spectra = self.read_mgf_spectra(mgf)
        with msp.open("w", encoding="utf-8", newline="\n") as handle:
            for index, spectrum in enumerate(spectra, 1):
                precursor = spectrum.get("pepmass", "")
                if not precursor: continue
                rt_min = spectrum.get("rt_min", "")
                title = spectrum.get("title") or f"MGF_{index:06d}"
                handle.write(f"NAME: {title}\nPRECURSORMZ: {precursor}\n")
                handle.write(f"PRECURSORTYPE: {'[M-H]-' if req.polarity == 'NEG' else '[M+H]+'}\n")
                handle.write(f"IONMODE: {'Negative' if req.polarity == 'NEG' else 'Positive'}\n")
                if rt_min: handle.write(f"RETENTIONTIME: {rt_min}\n")
                handle.write("COMMENT: " f"PEAKID=MGF_{index:06d}|MS2SCAN={spectrum.get('scan', index)}|" "SOURCE=review_only_msp_generated_from_current_mgf|" "LIMITATION=not_msdial_feature_table_no_peak_area_or_boundaries\n")
                peaks = spectrum.get("peaks", [])
                handle.write(f"Num Peaks: {len(peaks)}\n")
                for mz, intensity in peaks: handle.write(f"{mz} {intensity}\n")
                handle.write("\n")
        payload = {
            "status": "complete_review_only_msp_from_mgf" if msp.exists() and msp.stat().st_size > 0 else "blocked_no_msp_written",
            "input_mgf": str(mgf), "output_msp": str(msp), "spectra_read": len(spectra),
            "limitation": "This MSP is generated from current MGF only; it is not an MS-DIAL/MZmine chromatographic feature table and must be treated as review-only support.",
        }
        summary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        if payload["status"] == "complete_review_only_msp_from_mgf":
            req.mdmsp = str(msp)
            record.artifacts["review_only_msp_from_mgf"] = str(msp)
            record.artifacts["review_only_msp_from_mgf_summary"] = str(summary)
            self.runtime.emit_event(record, "identity", "complete", "已由当前MGF生成review-only MSP兜底", payload)

    @staticmethod
    def read_mgf_spectra(path: Path) -> list[dict[str, Any]]:
        spectra: list[dict[str, Any]] = []
        current: dict[str, Any] | None = None
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for raw_line in handle:
                line = raw_line.strip()
                if not line: continue
                upper = line.upper()
                if upper == "BEGIN IONS": current = {"peaks": []}; continue
                if upper == "END IONS":
                    if current and current.get("pepmass"): spectra.append(current)
                    current = None; continue
                if current is None: continue
                if "=" in line:
                    key, value = line.split("=", 1); key = key.upper()
                    if key == "PEPMASS": current["pepmass"] = value.split()[0]
                    elif key == "TITLE": current["title"] = value[:160]
                    elif key == "SCANS": current["scan"] = value
                    elif key == "RTINSECONDS":
                        try: current["rt_min"] = f"{float(value) / 60:.6f}"
                        except ValueError: pass
                    elif key == "RTINMINUTES": current["rt_min"] = value
                    continue
                parts = line.split()
                if len(parts) >= 2:
                    try: float(parts[0]); float(parts[1])
                    except ValueError: continue
                    current["peaks"].append((parts[0], parts[1]))
        return spectra

    def prepare_raw(self, record: RunRecord, conversion_dir: Path) -> Path:
        req = record.request
        raw = Path(req.raw_file)
        scan = Path(req.raw_scan_file) if req.raw_scan_file else None
        if raw.suffix.lower() != ".wiff" or not scan or not scan.exists(): return raw
        if raw.with_suffix(raw.suffix + ".scan").exists() or raw.with_suffix(".wiff.scan").exists(): return raw
        staging_dir = conversion_dir / "raw_staging"; staging_dir.mkdir(parents=True, exist_ok=True)
        staged_raw = staging_dir / raw.name; staged_scan = staging_dir / f"{raw.name}.scan"
        def same_bytes(left, right):
            if not left.is_file() or left.stat().st_size != right.stat().st_size:
                return False
            with left.open('rb') as a, right.open('rb') as b:
                return hashlib.file_digest(a, 'sha256').digest() == hashlib.file_digest(b, 'sha256').digest()
        if not same_bytes(staged_raw, raw): shutil.copy2(raw, staged_raw)
        if not same_bytes(staged_scan, scan): shutil.copy2(scan, staged_scan)
        record.artifacts.update({"conversion_raw_staging_dir": str(staging_dir), "conversion_staged_raw": str(staged_raw), "conversion_staged_scan": str(staged_scan)})
        self.runtime.emit_event(record, "conversion", "running", "WIFF/SCAN已整理到临时转换目录", {"staged_raw": str(staged_raw), "staged_scan": str(staged_scan)})
        return staged_raw
