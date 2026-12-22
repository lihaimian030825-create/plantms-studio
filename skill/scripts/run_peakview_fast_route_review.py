from __future__ import annotations

import argparse
import csv
import json
import os
import re
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path


DEFAULT_LOCAL_PATHS = {
    "xic_manager_manual_links": [
        r"C:\ProgramData\Microsoft\Windows\Start Menu\Programs\PeakView 1.2\Utilities\XIC Manager User Manual.pdf.lnk",
        r"C:\ProgramData\Microsoft\Windows\Start Menu\Programs\PeakView 1.2\Utilities\PeakView Extra Utils User Manual.pdf.lnk",
    ],
    "xic_manager_manual_pdfs": [],
    "peakview_dlls": [],
    "analyst_scripts": [
        r"C:\Program Files (x86)\Analyst\Scripts\XIC from BPC\Install\XICfromBPC.dll",
        r"C:\Program Files (x86)\Analyst\Scripts\Label XIC's\Install\LabelXICs.dll",
    ],
    "sciex_api_dlls": [],
    "mzmine_sciex_wiff2": [],
    "sciex_ms_data_converter": [
        r"C:\Program Files\SCIEX\MS Data Converter\SciexMSDataConverter.exe",
        r"C:\Program Files\SCIEX\Sciex MS Data Converter\SciexMSDataConverter.exe",
        r"C:\Program Files\AB SCIEX\MS Data Converter\SciexMSDataConverter.exe",
        r"C:\Program Files (x86)\AB SCIEX\MS Data Converter\AB_SCIEX_MS_Converter.exe",
        r"C:\Program Files (x86)\AB SCIEX\MS Data Converter\SciexMSDataConverter.exe",
    ],
}


def existing(paths: list[str]) -> list[str]:
    return [str(Path(p)) for p in paths if Path(p).exists()]


def count_csv_rows(path: Path) -> int:
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        return sum(1 for _ in csv.DictReader(f))


def choose_python(preferred: str | None, project_dir: Path | None) -> str:
    candidates: list[Path] = []
    if preferred:
        candidates.append(Path(preferred))
    if project_dir:
        candidates.append(project_dir / ".venv-ms" / "Scripts" / "python.exe")
    candidates.append(Path(sys.executable))
    for py in candidates:
        if not py.exists():
            continue
        probe = subprocess.run(
            [str(py), "-c", "import pymzml"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        if probe.returncode == 0:
            return str(py)
    return sys.executable


def write_progress(out_dir: Path, stage: str, **extra: object) -> None:
    payload = {
        "updated_utc": datetime.now(timezone.utc).isoformat(),
        "stage": stage,
        **extra,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "peakview_fast_route_progress.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def normalize_candidate_table(candidates: Path, out_csv: Path, max_rows: int = 0) -> int:
    with candidates.open("r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise RuntimeError(f"No candidate rows found: {candidates}")
    if max_rows > 0:
        rows = rows[:max_rows]

    fieldnames = [
        "feature_id",
        "mz",
        "rt_apex_min",
        "rt_min",
        "rt_start_min",
        "rt_end_min",
        "annotation",
        "source_peak_id",
        "source_precursor_mz",
    ]
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    with out_csv.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for idx, row in enumerate(rows, start=1):
            feature_id = row.get("feature_id") or row.get("peak_id") or row.get("candidate_peak_id") or f"candidate_{idx}"
            mz = row.get("mz") or row.get("precursor_mz") or row.get("candidate_mz")
            rt = row.get("rt_apex_min") or row.get("rt_min") or row.get("candidate_rt_min") or row.get("expected_rt_min")
            if not mz or not rt:
                continue
            writer.writerow(
                {
                    "feature_id": feature_id,
                    "mz": mz,
                    "rt_apex_min": rt,
                    "rt_min": row.get("rt_min") or rt,
                    "rt_start_min": row.get("rt_start_min") or rt,
                    "rt_end_min": row.get("rt_end_min") or rt,
                    "annotation": row.get("annotation") or row.get("Conservative identification") or row.get("name") or "",
                    "source_peak_id": row.get("peak_id") or row.get("candidate_peak_id") or feature_id,
                    "source_precursor_mz": row.get("precursor_mz") or mz,
                }
            )
    return count_csv_rows(out_csv)


def run_command(cmd: list[str], log_path: Path) -> dict:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=90)
        log_path.write_text(result.stdout, encoding="utf-8", errors="replace")
        return {"cmd": cmd, "returncode": result.returncode, "log": str(log_path)}
    except subprocess.TimeoutExpired as exc:
        log_path.write_text(exc.stdout or "TIMEOUT", encoding="utf-8", errors="replace")
        return {"cmd": cmd, "returncode": 124, "log": str(log_path), "status": "blocked_timeout"}


def run_short_command(cmd: list[str], log_path: Path, timeout_seconds: int = 10) -> dict:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    proc: subprocess.Popen[str] | None = None
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        stdout, _stderr = proc.communicate(timeout=timeout_seconds)
        log_path.write_text(stdout or "", encoding="utf-8", errors="replace")
        return {"cmd": cmd, "returncode": proc.returncode, "log": str(log_path)}
    except subprocess.TimeoutExpired as exc:
        if proc is not None and proc.poll() is None:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
            else:
                proc.kill()
        stdout = exc.stdout or ""
        if isinstance(stdout, bytes):
            stdout = stdout.decode("utf-8", errors="replace")
        log_path.write_text((stdout or "") + "\nTIMEOUT\n", encoding="utf-8", errors="replace")
        return {
            "cmd": cmd,
            "returncode": 124,
            "log": str(log_path),
            "status": "blocked_timeout",
            "timeout_seconds": timeout_seconds,
        }


def run_reflection_probe(out_dir: Path) -> dict:
    dlls = DEFAULT_LOCAL_PATHS["peakview_dlls"] + DEFAULT_LOCAL_PATHS["sciex_api_dlls"]
    dlls_existing = existing(dlls)
    out = out_dir / "sciex_peakview_reflection_probe.txt"
    if not dlls_existing:
        out.write_text("No PeakView/SCIEX DLLs found.\n", encoding="utf-8")
        return {"status": "blocked_missing_artifact", "dlls_found": [], "output": str(out)}

    script = r"""
$dlls = @(
__DLLS__
)
foreach($dll in $dlls){
  Write-Output "### $dll"
  try {
    $asm=[Reflection.Assembly]::LoadFrom($dll)
    $asm.GetTypes() |
      Where-Object { $_.FullName -match 'Xic|Tic|Chrom|Export|Wiff|Data|Process|Script' } |
      Select-Object -First 120 -ExpandProperty FullName
  } catch {
    Write-Output ("ERROR: " + $_.Exception.Message)
    if($_.Exception.LoaderExceptions){
      foreach($le in $_.Exception.LoaderExceptions){ Write-Output ("LOADER: " + $le.Message) }
    }
  }
}
"""
    quoted = ",\n".join([f"  '{p}'" for p in dlls_existing])
    ps_script = script.replace("__DLLS__", quoted)
    ps_path = out_dir / "sciex_peakview_reflection_probe.ps1"
    ps_path.write_text(ps_script, encoding="utf-8")
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=20,
        )
        stdout = result.stdout
        returncode = result.returncode
        status = "available_probe_only_no_validated_export" if returncode == 0 else "usable_partial_probe_failed"
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout or "TIMEOUT"
        if isinstance(stdout, bytes):
            stdout = stdout.decode("utf-8", errors="replace")
        returncode = 124
        status = "blocked_timeout"
    out.write_text(stdout, encoding="utf-8", errors="replace")
    return {
        "status": status,
        "dlls_found": dlls_existing,
        "output": str(out),
        "returncode": returncode,
    }


def extract_xic_manager_manuals(out_dir: Path) -> dict:
    manual_dir = out_dir / "vendor_manual_probe"
    manual_dir.mkdir(parents=True, exist_ok=True)
    pdfs = existing(DEFAULT_LOCAL_PATHS["xic_manager_manual_pdfs"])
    outputs: list[str] = []
    evidence: list[str] = []
    if not pdfs:
        summary = {"status": "blocked_missing_artifact", "pdfs_found": [], "outputs": []}
        (manual_dir / "xic_manager_manual_probe.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        return summary

    try:
        from pypdf import PdfReader
    except Exception as exc:
        summary = {
            "status": "blocked_missing_artifact",
            "pdfs_found": pdfs,
            "outputs": [],
            "error": f"pypdf import failed: {exc}",
        }
        (manual_dir / "xic_manager_manual_probe.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        return summary

    for pdf in pdfs:
        reader = PdfReader(pdf)
        parts: list[str] = []
        for idx, page in enumerate(reader.pages, start=1):
            parts.append(f"\n\n--- PAGE {idx} ---\n{page.extract_text() or ''}")
        text = "\n".join(parts)
        out = manual_dir / (Path(pdf).stem.replace(" ", "_") + ".txt")
        out.write_text(text, encoding="utf-8", errors="replace")
        outputs.append(str(out))
        for line in text.splitlines():
            if re.search(r"\b(command|batch|csv|text|save|export|xic|markerView|multiQuant)\b", line, re.I):
                evidence.append(line.strip())

    cli_terms = [line for line in evidence if re.search(r"\bcommand|batch\b", line, re.I)]
    summary = {
        "status": "complete_manual_extracted_no_cli_batch_route_found" if outputs else "blocked_missing_artifact",
        "pdfs_found": pdfs,
        "outputs": outputs,
        "evidence_excerpt_count": len(evidence),
        "manual_cli_batch_terms": cli_terms[:40],
        "interpretation": (
            "XIC Manager manual describes a PeakView add-in with table save/export actions. "
            "No standalone command-line batch export route was found in the extracted manual text."
        ),
    }
    (manual_dir / "xic_manager_manual_probe.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def scan_mzmine_wiff2_capabilities(tools_dir: Path | None, out_dir: Path) -> dict:
    cap_dir = out_dir / "mzmine_wiff2_capability_probe"
    cap_dir.mkdir(parents=True, exist_ok=True)
    jar = None
    if tools_dir:
        candidates = sorted((tools_dir / "mzmine" / "app").glob("mzmine-community-*.jar"))
        if candidates:
            jar = candidates[-1]
    if jar is None:
        summary = {"status": "blocked_missing_artifact", "jar": None}
        (cap_dir / "mzmine_wiff2_api_capabilities.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        return summary

    wanted = (
        "GetScanXicRequest",
        "GetMrmXicRequest",
        "GetExperimentTicRequest",
        "GetBpcRequest",
        "GetSpectraRequest",
        "DataProviderGrpc",
        "Wiff2DataAccess",
        "ClearcoreServer",
    )
    with zipfile.ZipFile(jar) as zf:
        hits = [name for name in zf.namelist() if "import_rawdata_wiff2" in name and any(token in name for token in wanted)]
    summary = {
        "status": "complete_capability_probe",
        "jar": str(jar),
        "capability_class_count": len(hits),
        "capability_classes": hits[:200],
        "interpretation": "MZmine contains WIFF2 gRPC client classes for TIC/BPC/spectra/XIC, but this is capability evidence only until the service starts and writes export files.",
    }
    (cap_dir / "mzmine_wiff2_api_capabilities.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def run_mzmine_sciex_service_probe(tools_dir: Path | None, out_dir: Path) -> dict:
    probe_dir = out_dir / "mzmine_sciex_wiff2_service_probe"
    probe_dir.mkdir(parents=True, exist_ok=True)
    if not tools_dir:
        summary = {"status": "blocked_missing_input", "reason": "tools_dir_missing"}
        (probe_dir / "mzmine_sciex_wiff2_service_probe.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        return summary

    server_dir = tools_dir / "mzmine" / "external_tools" / "sciex_wiff2" / "Server-win10-x64"
    exe = server_dir / "Clearcore2.SampleData.DataAccessApi.exe"
    appsettings = server_dir / "appsettings.json"
    license_path = server_dir / "_mzmine.license"
    launcher = tools_dir / "mzmine" / "external_tools" / "sciex_wiff2" / "Wiff2Launcher.dll"

    exe_run = None
    if exe.exists():
        exe_run = run_short_command([str(exe), "--help"], probe_dir / "data_access_api_help_probe.log", timeout_seconds=8)
    log_excerpt = ""
    if exe_run and Path(exe_run["log"]).exists():
        log_excerpt = Path(exe_run["log"]).read_text(encoding="utf-8", errors="replace")[:2000]

    status = "blocked_missing_artifact"
    blocked_reason = "data_access_api_not_found"
    if exe.exists() and not license_path.exists():
        status = "blocked_method_or_license"
        blocked_reason = "missing_mzmine_license_file"
    elif exe.exists() and exe_run and exe_run.get("returncode") == 124:
        status = "blocked_timeout"
        blocked_reason = "data_access_api_probe_timeout"
    elif exe.exists() and exe_run and exe_run.get("returncode") != 0:
        status = "blocked_method_or_license"
        blocked_reason = "data_access_api_start_failed"
    elif exe.exists():
        status = "usable_partial_service_starts_no_export"
        blocked_reason = "service_probe_started_but_no_tic_xic_export_written"

    summary = {
        "status": status,
        "blocked_reason": blocked_reason,
        "server_dir": str(server_dir),
        "data_access_api_exe": str(exe),
        "data_access_api_exists": exe.exists(),
        "appsettings": str(appsettings),
        "appsettings_exists": appsettings.exists(),
        "expected_license": str(license_path),
        "license_exists": license_path.exists(),
        "wiff2_launcher": str(launcher),
        "wiff2_launcher_exists": launcher.exists(),
        "probe_run": exe_run,
        "probe_log_excerpt": log_excerpt,
        "required_vendor_export_artifact": str(probe_dir / "vendor_xic_export.csv"),
        "vendor_xic_export_exists": (probe_dir / "vendor_xic_export.csv").exists(),
        "interpretation": (
            "SCIEX/MZmine DataAccess API can count as a no-GUI vendor route only after it starts "
            "and writes non-empty TIC/XIC export files. Missing _mzmine.license blocks that route."
        ),
    }
    (probe_dir / "mzmine_sciex_wiff2_service_probe.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def discover_sciex_ms_data_converters(tools_dir: Path | None = None) -> list[str]:
    paths = list(DEFAULT_LOCAL_PATHS["sciex_ms_data_converter"])
    search_roots: list[Path] = []
    if tools_dir:
        search_roots.extend(
            [
                tools_dir,
                tools_dir / "sciex_ms_data_converter",
                tools_dir / "sciex_ms_data_converter" / "installed",
                tools_dir / "sciex_ms_data_converter" / "extracted",
            ]
        )
    search_roots.extend([Path(r"C:\Program Files"), Path(r"C:\Program Files (x86)")])
    names = ["SciexMSDataConverter.exe", "AB_SCIEX_MS_Converter.exe"]
    for root in search_roots:
        if not root.exists():
            continue
        for name in names:
            try:
                paths.extend(str(p) for p in root.rglob(name))
            except OSError:
                continue
    seen: set[str] = set()
    hits: list[str] = []
    for path in paths:
        key = str(Path(path)).lower()
        if key in seen or not Path(path).exists():
            continue
        seen.add(key)
        hits.append(str(Path(path)))
    return hits


def run_sciex_converter_command(converter: str, raw_wiff: Path, out_mzml: Path, probe_dir: Path) -> dict:
    out_mzml.parent.mkdir(parents=True, exist_ok=True)
    log_path = probe_dir / f"{Path(converter).stem}_conversion.log"
    cmd = [
        converter,
        str(raw_wiff),
        f"--output:{out_mzml}",
        "--sample:1",
        "--centroid",
        "--mzMLIndexed",
    ]
    result = run_short_command(cmd, log_path, timeout_seconds=180)
    artifact_exists = out_mzml.exists() and out_mzml.stat().st_size > 0
    result.update(
        {
            "output_mzml": str(out_mzml),
            "output_mzml_exists": out_mzml.exists(),
            "output_mzml_size": out_mzml.stat().st_size if out_mzml.exists() else 0,
            "conversion_artifact_status": "complete_conversion_artifact_written"
            if artifact_exists
            else "blocked_missing_artifact",
        }
    )
    return result


def run_sciex_ms_data_converter_probe(out_dir: Path, tools_dir: Path | None, raw_wiff: str | None) -> dict:
    probe_dir = out_dir / "sciex_ms_data_converter_probe"
    probe_dir.mkdir(parents=True, exist_ok=True)
    converters = discover_sciex_ms_data_converters(tools_dir)
    if not converters:
        summary = {
            "status": "blocked_missing_artifact",
            "converter_executables": [],
            "expected_executables": DEFAULT_LOCAL_PATHS["sciex_ms_data_converter"],
            "searched_tools_dir": str(tools_dir) if tools_dir else None,
            "official_route": "SCIEX MS Data Converter 2.0 command-line conversion to mzML",
            "blocked_reason": "sciex_ms_data_converter_not_found_in_common_install_paths",
        }
        (probe_dir / "sciex_ms_data_converter_probe.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        return summary

    help_runs = []
    for converter in converters[:3]:
        help_runs.append(run_short_command([converter, "--help"], probe_dir / (Path(converter).stem + "_help.log"), timeout_seconds=8))

    raw_path = Path(raw_wiff) if raw_wiff else None
    if not raw_path or not raw_path.exists():
        summary = {
            "status": "usable_partial_converter_found_no_raw_input",
            "converter_executables": converters,
            "help_runs": help_runs,
            "required_conversion_artifact": str(probe_dir / "converted_by_sciex_ms_data_converter.mzML"),
            "blocked_reason": "raw_wiff_missing_or_not_readable",
            "interpretation": "The converter was found, but it cannot count as used until the active WIFF file is converted and written as mzML.",
        }
        (probe_dir / "sciex_ms_data_converter_probe.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        return summary

    scan_path = raw_path.with_suffix(raw_path.suffix + ".scan")
    conversion_runs = []
    for i, converter in enumerate(converters[:3], start=1):
        out_mzml = probe_dir / f"converted_by_sciex_ms_data_converter_{i}.mzML"
        conversion_runs.append(run_sciex_converter_command(converter, raw_path, out_mzml, probe_dir))
        if conversion_runs[-1].get("conversion_artifact_status") == "complete_conversion_artifact_written":
            break

    successful = [r for r in conversion_runs if r.get("conversion_artifact_status") == "complete_conversion_artifact_written"]
    if successful:
        status = "complete_conversion_artifact_written"
        blocked_reason = None
        required_artifact = successful[0].get("output_mzml")
    else:
        status = "blocked_missing_artifact"
        blocked_reason = "converter_found_but_no_mzml_written_for_active_raw"
        required_artifact = str(probe_dir / "converted_by_sciex_ms_data_converter_1.mzML")

    summary = {
        "status": status,
        "converter_executables": converters,
        "help_runs": help_runs,
        "raw_wiff": str(raw_path),
        "raw_scan": str(scan_path),
        "raw_scan_exists": scan_path.exists(),
        "conversion_runs": conversion_runs,
        "required_conversion_artifact": required_artifact,
        "blocked_reason": blocked_reason,
        "interpretation": "SCIEX MS Data Converter counts as used only when status is complete_conversion_artifact_written. This is a raw-conversion route, not a candidate-level PeakView XIC review route.",
    }
    (probe_dir / "sciex_ms_data_converter_probe.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def run_analyst_com_vendor_probe(
    out_dir: Path,
    raw_wiff: str | None,
    candidate_input: Path,
    skill_dir: Path,
    python_exe: str,
    timeout_seconds: int = 25,
) -> dict:
    """Use 32-bit Analyst COM for a bounded vendor-export probe.

    This is intentionally small and time-bounded. A valid TIC proves the active
    WIFF opens through vendor COM; only a candidate-level XIC export can satisfy
    the PeakView/vendor XIC evidence gate.
    """
    probe_dir = out_dir / "analyst_com_vendor_probe"
    probe_dir.mkdir(parents=True, exist_ok=True)
    summary_path = probe_dir / "analyst_com_vendor_probe.json"
    ps32 = Path(r"C:\Windows\SysWOW64\WindowsPowerShell\v1.0\powershell.exe")
    if not raw_wiff or not Path(raw_wiff).exists():
        summary = {
            "status": "blocked_missing_input",
            "blocked_reason": "raw_wiff_missing",
            "raw_wiff": raw_wiff or "",
        }
        summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        return summary
    if not ps32.exists():
        summary = {
            "status": "blocked_missing_artifact",
            "blocked_reason": "32bit_powershell_missing_for_analyst_com",
            "raw_wiff": raw_wiff,
        }
        summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        return summary
    interop_candidates: list[Path] = []
    interop_env = os.environ.get("ANALYST_INTEROP_DLL")
    if interop_env:
        interop_candidates.append(Path(interop_env))
    interop_candidates.extend(
        [
            Path(r"C:\Program Files (x86)\Analyst\bin\Interop.ExploreDataObjects.dll"),
            Path(r"C:\Program Files\Analyst\bin\Interop.ExploreDataObjects.dll"),
        ]
    )
    analyst_interop = next((path for path in interop_candidates if path.exists()), None)
    interop_load_line = ""
    if analyst_interop:
        interop_load_line = f"[Reflection.Assembly]::LoadFrom('{str(analyst_interop)}') | Out-Null"

    first_candidate: dict[str, str] = {}
    with candidate_input.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            if row.get("mz"):
                first_candidate = row
                break
    if not first_candidate:
        summary = {
            "status": "blocked_missing_input",
            "blocked_reason": "candidate_input_has_no_mz_rows",
            "raw_wiff": raw_wiff,
            "candidate_input": str(candidate_input),
        }
        summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        return summary

    mz = first_candidate.get("mz", "")
    feature_id = first_candidate.get("feature_id", "candidate_1")
    tic_export = probe_dir / "analyst_com_tic_exp0.txt"
    xic_export = probe_dir / f"analyst_com_xic_{safe_filename(feature_id)}_mz{safe_filename(mz)}.txt"
    ps_script = probe_dir / "analyst_com_vendor_probe.ps1"
    script = f"""
$ErrorActionPreference = "Continue"
New-Item -ItemType Directory -Force -Path '{str(probe_dir)}' | Out-Null
$log = '{str(probe_dir / "analyst_com_vendor_probe.log")}'
Remove-Item -LiteralPath $log -Force -ErrorAction SilentlyContinue
function L($s) {{ Add-Content -LiteralPath $log -Value $s; Write-Output $s }}
{interop_load_line}
$w = New-Object -ComObject Analyst.FMANWiffFile
$w.OpenWiffFile('{raw_wiff}')
L "opened=$($w.GetWiffFileName())"
$tic = New-Object -ComObject Analyst.FMANChromData
$err = 0
try {{
  $w.GetTIC(1,0,0,1,1000,0.0,$tic,[ref]$err)
  L "tic_err=$err tic_points=$($tic.GetNumberOfDataPoints())"
  if($tic.GetNumberOfDataPoints() -gt 0) {{ $tic.SaveToTextFile('{str(tic_export)}'); L "tic_wrote={str(tic_export)}" }}
}} catch {{ L "tic_failed=$($_.Exception.Message)" }}
$xic = New-Object -ComObject Analyst.FMANChromData
$err = 0
try {{
  $mz = [double]::Parse('{mz}', [Globalization.CultureInfo]::InvariantCulture)
  $win = [Math]::Max(0.01, $mz * 10.0 / 1000000.0)
  $w.GetOneFullScanXIC(1,0,0,1,1000,$mz-$win,$mz+$win,0.0,$xic,[ref]$err)
  L "xic_err=$err xic_points=$($xic.GetNumberOfDataPoints()) mz={mz} win=$win"
  if($xic.GetNumberOfDataPoints() -gt 0) {{ $xic.SaveToTextFile('{str(xic_export)}'); L "xic_wrote={str(xic_export)}" }}
}} catch {{ L "xic_failed=$($_.Exception.Message)" }}
$w.CloseWiffFile()
"""
    ps_script.write_text(script, encoding="utf-8")
    run = run_short_command(
        [
            str(ps32),
            "-NoProfile",
            "-STA",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(ps_script),
        ],
        probe_dir / "analyst_com_vendor_probe_runner.log",
        timeout_seconds=timeout_seconds,
    )

    tic_exists = tic_export.exists() and tic_export.stat().st_size > 0
    xic_exists = xic_export.exists() and xic_export.stat().st_size > 0
    validation_dir = probe_dir / "validated_exports"
    validate_cmd = [
        python_exe,
        str(skill_dir / "scripts" / "validate_peakview_vendor_exports.py"),
        "--out-dir",
        str(validation_dir),
        "--raw-wiff",
        str(raw_wiff),
    ]
    if tic_exists:
        validate_cmd.extend(["--tic-export", str(tic_export)])
    if xic_exists:
        validate_cmd.extend(["--xic-export", str(xic_export)])
    validation_run = (
        run_short_command(validate_cmd, probe_dir / "validate_analyst_com_exports.log", timeout_seconds=20)
        if tic_exists or xic_exists
        else {"returncode": None, "status": "not_run_no_exports"}
    )

    if xic_exists:
        status = "complete_candidate_xic_export"
        blocked_reason = ""
    elif tic_exists:
        status = "usable_partial_tic_only_candidate_xic_blocked"
        blocked_reason = "analyst_com_tic_export_succeeded_but_candidate_xic_export_failed_or_timed_out"
    else:
        status = "blocked_missing_artifact"
        blocked_reason = "analyst_com_open_or_tic_export_failed"

    summary = {
        "status": status,
        "blocked_reason": blocked_reason,
        "raw_wiff": raw_wiff,
        "candidate_input": str(candidate_input),
        "analyst_interop": str(analyst_interop) if analyst_interop else "",
        "analyst_interop_required": False,
        "tested_feature_id": feature_id,
        "tested_mz": mz,
        "tested_xic_method": "FMANWiffFile.GetOneFullScanXIC(sample=1, period=0, experiment=0, cycles=1-1000, +/-max(0.01Da,10ppm))",
        "candidate_xic_timeout_seconds": timeout_seconds,
        "tic_export": str(tic_export),
        "tic_export_exists": tic_exists,
        "xic_export": str(xic_export),
        "xic_export_exists": xic_exists,
        "probe_script": str(ps_script),
        "run": run,
        "validation_run": validation_run,
        "validation_manifest": str(validation_dir / "peakview_vendor_export_manifest.json"),
        "interpretation": (
            "TIC-only proves vendor COM can open the active WIFF, but it is not candidate-level PeakView evidence. "
            "Only complete_candidate_xic_export satisfies the vendor XIC gate."
        ),
    }
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def prepare_peakview_manual_review_package(
    out_dir: Path,
    candidate_input: Path,
    py: str,
    skill_dir: Path,
    raw_wiff: str | None,
    max_features: int,
) -> dict:
    package_dir = out_dir / "peakview_manual_review_package"
    package_dir.mkdir(parents=True, exist_ok=True)
    if not raw_wiff:
        summary = {
            "status": "blocked_missing_input",
            "blocked_reason": "raw_wiff_required_for_peakview_gui_review_package",
        }
        (package_dir / "peakview_manual_review_package_manifest.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return summary
    script = skill_dir / "scripts" / "prepare_peakview_gui_xic_review_package.py"
    if not script.exists():
        summary = {
            "status": "blocked_missing_artifact",
            "blocked_reason": "prepare_peakview_gui_xic_review_package_script_missing",
            "expected_script": str(script),
        }
        (package_dir / "peakview_manual_review_package_manifest.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return summary
    cmd = [
        py,
        str(script),
        "--candidates",
        str(candidate_input),
        "--out-dir",
        str(package_dir),
        "--max-candidates",
        str(max_features),
        "--raw-wiff",
        raw_wiff,
    ]
    run = run_short_command(cmd, out_dir / "logs" / "prepare_peakview_manual_review_package.log", timeout_seconds=60)
    expected = package_dir / "peakview_gui_xic_targets.csv"
    filled = package_dir / "peakview_current_status.csv"
    status = "complete_manual_review_queue_written" if expected.exists() and expected.stat().st_size > 0 else "blocked_missing_artifact"
    summary = {
        "status": status,
        "run": run,
        "target_queue": str(expected),
        "target_queue_exists": expected.exists(),
        "filled_review_template": str(filled),
        "filled_review_template_exists": filled.exists(),
        "interpretation": (
            "This package is the required manual/vendor fallback when Analyst COM cannot write candidate-level XIC. "
            "PeakView is complete only after the filled review table, screenshot evidence, or candidate-level XIC export is merged."
        ),
    }
    (package_dir / "peakview_manual_review_package_manifest.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return summary


def safe_filename(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value))[:80] or "unknown"


def find_masic(tools_dir: Path | None) -> list[str]:
    candidates: list[Path] = []
    if tools_dir:
        candidates.extend(
            [
                tools_dir / "MASIC.exe",
                tools_dir / "MASIC_Console.exe",
                tools_dir / "MASIC" / "MASIC.exe",
                tools_dir / "MASIC" / "MASIC_Console.exe",
            ]
        )
    candidates.extend(
        [
            Path(r"C:\Program Files\MASIC\MASIC.exe"),
            Path(r"C:\Program Files\MASIC\MASIC_Console.exe"),
            Path(r"C:\Program Files (x86)\MASIC\MASIC.exe"),
            Path(r"C:\Program Files (x86)\MASIC\MASIC_Console.exe"),
        ]
    )
    hits: list[str] = []
    for candidate in candidates:
        if candidate.exists():
            hits.append(str(candidate))
    return hits


def main() -> int:
    parser = argparse.ArgumentParser(description="Probe PeakView/SCIEX fast routes and land targeted EIC fallback artifacts.")
    parser.add_argument("--raw-wiff")
    parser.add_argument("--mzml", required=True)
    parser.add_argument("--candidates", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--tools-dir")
    parser.add_argument("--skill-dir", default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument("--python-exe")
    parser.add_argument("--max-features", type=int, default=0)
    parser.add_argument("--skip-sciex-converter-probe", action="store_true")
    parser.add_argument("--analyst-com-timeout-seconds", type=int, default=25)
    parser.add_argument("--run-peakview-gui-automation", action="store_true")
    parser.add_argument("--peakview-gui-max-candidates", type=int, default=1)
    parser.add_argument(
        "--skip-peakview-gui-text-export",
        action="store_true",
        help="Run PeakView GUI screenshot automation without Data as Text export.",
    )
    parser.add_argument("--peakview-exe")
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    tools_dir = Path(args.tools_dir) if args.tools_dir else None
    skill_dir = Path(args.skill_dir)
    project_dir = Path.cwd()
    py = choose_python(args.python_exe, project_dir)

    source_candidate_count = count_csv_rows(Path(args.candidates))
    max_features = args.max_features or source_candidate_count
    write_progress(
        out_dir,
        "normalizing_candidate_table",
        source_candidate_count=source_candidate_count,
        max_features=max_features,
    )
    candidate_input = out_dir / "targeted_candidate_eic_input.csv"
    candidate_count = normalize_candidate_table(Path(args.candidates), candidate_input, max_rows=max_features)
    write_progress(
        out_dir,
        "candidate_table_ready",
        source_candidate_count=source_candidate_count,
        candidate_count=candidate_count,
        max_features=max_features,
        candidate_input=str(candidate_input),
    )

    tool_dir_sciex_dlls: list[str] = []
    tool_dir_mzmine_wiff2: list[str] = []
    if tools_dir and tools_dir.exists():
        for name in ["SCIEX.Apis.Data.v1.dll", "Sciex.Wiff.dll", "Sciex.Data.Processing.dll", "Sciex.Data.XYData.dll", "Sciex.FMan.dll"]:
            p = tools_dir / name
            if p.exists():
                tool_dir_sciex_dlls.append(str(p))
        for p in [
            tools_dir / "mzmine" / "external_tools" / "sciex_wiff2" / "Wiff2Launcher.dll",
            tools_dir / "mzmine" / "external_tools" / "sciex_wiff2" / "Server-win10-x64" / "Clearcore2.Data.WiffReader.dll",
            tools_dir / "mzmine" / "external_tools" / "sciex_wiff2" / "Server-win10-x64" / "Clearcore2.SampleData.DataAccessApi.exe",
        ]:
            if p.exists():
                tool_dir_mzmine_wiff2.append(str(p))

    route_probe = {
        "xic_manager_manual_links": existing(DEFAULT_LOCAL_PATHS["xic_manager_manual_links"]),
        "xic_manager_manual_pdfs": existing(DEFAULT_LOCAL_PATHS["xic_manager_manual_pdfs"]),
        "peakview_dlls": existing(DEFAULT_LOCAL_PATHS["peakview_dlls"]),
        "analyst_scripts": existing(DEFAULT_LOCAL_PATHS["analyst_scripts"]),
        "sciex_api_dlls": existing(DEFAULT_LOCAL_PATHS["sciex_api_dlls"]) + tool_dir_sciex_dlls,
        "mzmine_sciex_wiff2": existing(DEFAULT_LOCAL_PATHS["mzmine_sciex_wiff2"]) + tool_dir_mzmine_wiff2,
        "masic_executables": find_masic(tools_dir),
    }
    manual_probe = extract_xic_manager_manuals(out_dir)
    write_progress(out_dir, "vendor_manual_probe_complete", candidate_count=candidate_count)
    mzmine_wiff2_capability_probe = scan_mzmine_wiff2_capabilities(tools_dir, out_dir)
    write_progress(out_dir, "mzmine_wiff2_capability_probe_complete", candidate_count=candidate_count)
    mzmine_sciex_service_probe = run_mzmine_sciex_service_probe(tools_dir, out_dir)
    write_progress(out_dir, "mzmine_sciex_service_probe_complete", candidate_count=candidate_count)
    if args.skip_sciex_converter_probe:
        sciex_ms_data_converter_probe = {
            "status": "not_used_optional",
            "blocked_reason": "",
            "interpretation": "SCIEX MS Data Converter probe was skipped because it is a raw-conversion route, not candidate-level PeakView XIC evidence.",
        }
        converter_probe_dir = out_dir / "sciex_ms_data_converter_probe"
        converter_probe_dir.mkdir(parents=True, exist_ok=True)
        (converter_probe_dir / "sciex_ms_data_converter_probe.json").write_text(
            json.dumps(sciex_ms_data_converter_probe, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    else:
        write_progress(out_dir, "sciex_ms_data_converter_probe_started", candidate_count=candidate_count)
        sciex_ms_data_converter_probe = run_sciex_ms_data_converter_probe(out_dir, tools_dir, args.raw_wiff)
    write_progress(
        out_dir,
        "sciex_ms_data_converter_probe_complete",
        candidate_count=candidate_count,
        status=sciex_ms_data_converter_probe.get("status"),
    )
    analyst_com_vendor_probe = run_analyst_com_vendor_probe(
        out_dir,
        args.raw_wiff,
        candidate_input,
        skill_dir,
        py,
        timeout_seconds=args.analyst_com_timeout_seconds,
    )
    write_progress(out_dir, "analyst_com_vendor_probe_complete", candidate_count=candidate_count)
    reflection = run_reflection_probe(out_dir)
    write_progress(out_dir, "reflection_probe_complete", candidate_count=candidate_count)
    manual_review_package = prepare_peakview_manual_review_package(
        out_dir,
        candidate_input,
        py,
        skill_dir,
        args.raw_wiff,
        max_features,
    )
    write_progress(out_dir, "manual_review_package_complete", candidate_count=candidate_count)
    gui_automation = {
        "status": "not_used_optional",
        "reason": "Pass --run-peakview-gui-automation to generate bounded candidate-level PeakView GUI XIC screenshots.",
    }
    if args.run_peakview_gui_automation:
        gui_script = skill_dir / "scripts" / "run_peakview_gui_xic_automation.py"
        target_queue = Path(str(manual_review_package.get("target_queue", "")))
        if not args.raw_wiff:
            gui_automation = {
                "status": "blocked_missing_input",
                "blocked_reason": "raw_wiff_required_for_peakview_gui_automation",
            }
        elif not target_queue.exists():
            gui_automation = {
                "status": "blocked_missing_artifact",
                "blocked_reason": "peakview_gui_xic_targets_csv_missing",
                "expected_target_queue": str(target_queue),
            }
        elif not gui_script.exists():
            gui_automation = {
                "status": "blocked_missing_artifact",
                "blocked_reason": "run_peakview_gui_xic_automation_script_missing",
                "expected_script": str(gui_script),
            }
        else:
            gui_cmd = [
                py,
                str(gui_script),
                "--raw-wiff",
                str(args.raw_wiff),
                "--targets",
                str(target_queue),
                "--out-dir",
                str(out_dir / "peakview_gui_xic_automation"),
                "--max-candidates",
                str(args.peakview_gui_max_candidates),
                "--python-exe",
                py,
                "--skill-dir",
                str(skill_dir),
            ]
            if args.peakview_exe:
                gui_cmd.extend(["--peakview-exe", args.peakview_exe])
            if not args.skip_peakview_gui_text_export:
                gui_cmd.append("--export-text")
            timeout = max(90, int(args.peakview_gui_max_candidates) * 50)
            gui_run = run_short_command(
                gui_cmd,
                out_dir / "logs" / "peakview_gui_xic_automation.log",
                timeout_seconds=timeout,
            )
            gui_manifest = out_dir / "peakview_gui_xic_automation" / "peakview_gui_xic_automation_manifest.json"
            gui_status = "blocked_missing_artifact"
            gui_summary: dict = {}
            if gui_manifest.exists():
                try:
                    gui_summary = json.loads(gui_manifest.read_text(encoding="utf-8"))
                    gui_status = str(gui_summary.get("status", gui_status))
                except json.JSONDecodeError:
                    gui_status = "blocked_malformed_manifest"
            gui_automation = {
                "status": gui_status,
                "run": gui_run,
                "manifest": str(gui_manifest),
                "manifest_exists": gui_manifest.exists(),
                "summary": gui_summary,
            }

    extract_script = skill_dir / "scripts" / "extract_eic_peak_images.py"
    audit_script = skill_dir / "scripts" / "audit_feature_peak_evidence.py"
    eic_cmd = [
        py,
        str(extract_script),
        "--mzml",
        args.mzml,
        "--features",
        str(candidate_input),
        "--out-dir",
        str(out_dir / "targeted_mzml_eic"),
        "--ppm-tolerance",
        "10",
        "--mz-abs-tolerance",
        "0.01",
        "--rt-window-min",
        "1.0",
        "--local-rt-window-min",
        "0.15",
        "--apex-tolerance-min",
        "0.20",
        "--max-peak-width-min",
        "1.50",
        "--max-features",
        str(max_features),
    ]
    write_progress(out_dir, "targeted_mzml_eic_started", candidate_count=candidate_count, max_features=max_features)
    eic_run = run_command(eic_cmd, out_dir / "logs" / "targeted_eic.log")
    write_progress(out_dir, "targeted_mzml_eic_complete", candidate_count=candidate_count, returncode=eic_run.get("returncode"))

    audit_run = {"returncode": None}
    eic_summary_path = out_dir / "targeted_mzml_eic" / "eic_peak_image_summary.json"
    eic_audit_path = out_dir / "targeted_mzml_eic" / "eic_peak_image_audit.csv"
    if eic_run["returncode"] == 0 and eic_audit_path.exists():
        audit_cmd = [
            py,
            str(audit_script),
            "--feature-table",
            str(candidate_input),
            "--eic-audit",
            str(eic_audit_path),
            "--out-dir",
            str(out_dir / "targeted_peak_evidence"),
            "--ms2-rt-tolerance-min",
            "0.20",
            "--max-peak-width-min",
            "1.50",
        ]
        write_progress(out_dir, "targeted_peak_evidence_audit_started", candidate_count=candidate_count)
        audit_run = run_command(audit_cmd, out_dir / "logs" / "targeted_peak_evidence.log")
        write_progress(
            out_dir,
            "targeted_peak_evidence_audit_complete",
            candidate_count=candidate_count,
            returncode=audit_run.get("returncode"),
        )

    summary = {}
    if eic_summary_path.exists():
        summary = json.loads(eic_summary_path.read_text(encoding="utf-8"))

    vendor_xic_export_path = out_dir / "mzmine_sciex_wiff2_service_probe" / "vendor_xic_export.csv"
    vendor_export_complete = vendor_xic_export_path.exists() and vendor_xic_export_path.stat().st_size > 0
    if str(gui_automation.get("status", "")).startswith("complete_candidate_xic_text_export"):
        vendor_route_status = "complete_vendor_peakview_gui_candidate_xic_text_export"
        selected_landed_route = "peakview_gui_candidate_xic_text_export"
        selected_route_reason = (
            "PeakView GUI automation wrote non-empty candidate-level Data as Text XIC exports "
            "for the active raw file and validator accepted the text exports."
        )
    elif str(gui_automation.get("status", "")).startswith("complete_candidate_xic_screenshot"):
        vendor_route_status = "complete_vendor_peakview_gui_candidate_xic_screenshot"
        selected_landed_route = "peakview_gui_candidate_xic_screenshot"
        selected_route_reason = (
            "PeakView GUI automation wrote non-empty candidate-level XIC screenshot artifacts "
            "for the active raw file and validator accepted the screenshots."
        )
    elif analyst_com_vendor_probe.get("status") == "complete_candidate_xic_export":
        vendor_route_status = "complete_vendor_analyst_com_candidate_xic_export"
        selected_landed_route = "analyst_com_candidate_xic_export"
        selected_route_reason = "Analyst 32-bit COM wrote a non-empty candidate-level XIC export artifact for the active raw file."
    elif vendor_export_complete:
        vendor_route_status = "complete_vendor_no_gui_xic_export"
        selected_landed_route = "vendor_no_gui_xic_export"
        selected_route_reason = "SCIEX/MZmine no-GUI vendor route wrote a non-empty TIC/XIC export artifact."
    elif analyst_com_vendor_probe.get("status") == "usable_partial_tic_only_candidate_xic_blocked":
        vendor_route_status = "usable_partial_tic_only_candidate_xic_blocked"
        selected_landed_route = "targeted_mzml_eic"
        selected_route_reason = (
            "Analyst 32-bit COM opened the active WIFF and wrote a validated TIC text export, "
            "but candidate-level XIC export did not produce a non-empty artifact; targeted mzML EIC is the landed candidate-level peak-review route."
        )
    elif mzmine_sciex_service_probe.get("status") == "blocked_method_or_license":
        vendor_route_status = "blocked_method_or_license"
        selected_landed_route = "targeted_mzml_eic"
        selected_route_reason = (
            "Vendor fast-route components and MZmine WIFF2 gRPC capability were found, "
            "but the no-GUI SCIEX DataAccess route did not write TIC/XIC exports because the service is license-blocked; "
            "targeted mzML EIC is the landed candidate-level peak-review route."
        )
    elif route_probe["xic_manager_manual_links"] or route_probe["sciex_api_dlls"] or route_probe["peakview_dlls"]:
        vendor_route_status = "available_probe_only_no_validated_export"
        selected_landed_route = "targeted_mzml_eic"
        selected_route_reason = (
            "Vendor fast routes were detected, but no validated no-GUI TIC/XIC export API has written a non-empty file yet; "
            "targeted mzML EIC writes auditable files now."
        )
    else:
        vendor_route_status = "blocked_missing_artifact"
        selected_landed_route = "targeted_mzml_eic"
        selected_route_reason = "No vendor fast-route components wrote a validated export; targeted mzML EIC writes auditable files now."

    manifest = {
        "status": "complete_targeted_mzml_eic_fallback"
        if eic_run["returncode"] == 0 and audit_run.get("returncode") == 0
        else "blocked_missing_artifact",
        "raw_wiff": args.raw_wiff,
        "mzml": args.mzml,
        "candidates": args.candidates,
        "candidate_input": str(candidate_input),
        "source_candidate_count": source_candidate_count,
        "candidate_count": candidate_count,
        "max_features": max_features,
        "bounded_candidate_probe": max_features < source_candidate_count,
        "python_exe": py,
        "fast_route_probe": route_probe,
        "xic_manager_manual_probe": manual_probe,
        "mzmine_wiff2_capability_probe": mzmine_wiff2_capability_probe,
        "mzmine_sciex_wiff2_service_probe": mzmine_sciex_service_probe,
        "sciex_ms_data_converter_probe": sciex_ms_data_converter_probe,
        "analyst_com_vendor_probe": analyst_com_vendor_probe,
        "reflection_probe": reflection,
        "peakview_manual_review_package": manual_review_package,
        "peakview_gui_xic_automation": gui_automation,
        "vendor_route_status": vendor_route_status,
        "selected_landed_route": selected_landed_route,
        "selected_route_reason": selected_route_reason,
        "targeted_eic_run": eic_run,
        "targeted_peak_evidence_run": audit_run,
        "targeted_eic_summary": summary,
        "required_outputs": {
            "eic_peak_image_audit": str(eic_audit_path),
            "eic_peak_image_summary": str(eic_summary_path),
            "feature_peak_evidence_audit": str(out_dir / "targeted_peak_evidence" / "feature_peak_evidence_audit.csv"),
            "xic_manager_manual_probe": str(out_dir / "vendor_manual_probe" / "xic_manager_manual_probe.json"),
            "mzmine_wiff2_api_capabilities": str(out_dir / "mzmine_wiff2_capability_probe" / "mzmine_wiff2_api_capabilities.json"),
            "mzmine_sciex_wiff2_service_probe": str(out_dir / "mzmine_sciex_wiff2_service_probe" / "mzmine_sciex_wiff2_service_probe.json"),
            "sciex_ms_data_converter_probe": str(out_dir / "sciex_ms_data_converter_probe" / "sciex_ms_data_converter_probe.json"),
            "analyst_com_vendor_probe": str(out_dir / "analyst_com_vendor_probe" / "analyst_com_vendor_probe.json"),
            "peakview_manual_review_package": str(out_dir / "peakview_manual_review_package" / "peakview_manual_review_package_manifest.json"),
            "vendor_xic_export_required_for_vendor_complete": str(vendor_xic_export_path),
            "manifest": str(out_dir / "peakview_fast_route_manifest.json"),
        },
    }
    (out_dir / "peakview_fast_route_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    write_progress(
        out_dir,
        "complete" if manifest["status"].startswith("complete") else "blocked",
        source_candidate_count=source_candidate_count,
        candidate_count=candidate_count,
        max_features=max_features,
        status=manifest["status"],
        vendor_route_status=manifest["vendor_route_status"],
        manifest=manifest["required_outputs"]["manifest"],
    )
    print(
        json.dumps(
            {
                "status": manifest["status"],
                "vendor_route_status": manifest["vendor_route_status"],
                "selected_landed_route": manifest["selected_landed_route"],
                "candidate_count": manifest["candidate_count"],
                "max_features": manifest["max_features"],
                "targeted_eic_status": manifest.get("targeted_eic_summary", {}).get("status_counts", {}),
                "manifest": manifest["required_outputs"]["manifest"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if manifest["status"].startswith("complete") else 2


if __name__ == "__main__":
    raise SystemExit(main())
