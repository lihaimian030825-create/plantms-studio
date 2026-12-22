#!/usr/bin/env python3
"""Export selected DAD/PDA wavelength traces from SCIEX WIFF in the background.

The exporter uses the registered 32-bit Analyst COM server directly. It never
opens or automates the PeakView GUI. A wavelength is usable only after the COM
route writes a non-empty vendor trace and the merged CSV passes validation.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable, Sequence

try:
    from validate_peakview_vendor_exports import read_peakview_text, summarize_trace
except ImportError:  # pragma: no cover - package import fallback
    from .validate_peakview_vendor_exports import read_peakview_text, summarize_trace  # type: ignore


DEFAULT_PS32 = Path(r"C:\Windows\SysWOW64\WindowsPowerShell\v1.0\powershell.exe")
DEFAULT_INTEROP_CANDIDATES = (
    Path(r"C:\Program Files (x86)\Analyst\bin\Interop.ExploreDataObjects.dll"),
    Path(r"C:\Program Files\SCIEX\PeakView\Interop.ExploreDataObjects.dll"),
    Path(r"D:\Bin\Interop.ExploreDataObjects.dll"),
)
REQUIRED_COM_PROGIDS = ("Analyst.FMANWiffFile", "Analyst.FMANChromData")
MSI_EVENT_NAMESPACE = {"e": "http://schemas.microsoft.com/win/2004/08/events/event"}


def parse_wavelengths(value: str) -> list[float]:
    values: list[float] = []
    for token in re.split(r"[,;\s]+", str(value or "")):
        if not token:
            continue
        wavelength = float(token)
        if not 190 <= wavelength <= 800:
            raise ValueError(f"DAD wavelength must be between 190 and 800 nm: {token}")
        if wavelength not in values:
            values.append(wavelength)
    if not values:
        raise ValueError("At least one DAD wavelength is required")
    return values


def ps_single_quoted(value: str | Path) -> str:
    return str(value).replace("'", "''")


def safe_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value)[:100] or "trace"


def find_interop(explicit: Path | None, search_root: Path | None) -> Path | None:
    candidates: list[Path] = []
    if explicit:
        candidates.append(explicit)
    if search_root:
        candidates.append(search_root / "Interop.ExploreDataObjects.dll")
    peakview_env = str(os.environ.get("PLANTMS_PEAKVIEW_EXE") or "").strip()
    if peakview_env:
        candidates.append(Path(peakview_env).parent / "Interop.ExploreDataObjects.dll")
    candidates.extend(DEFAULT_INTEROP_CANDIDATES)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    if search_root and search_root.exists():
        matches = sorted(
            search_root.rglob("Interop.ExploreDataObjects.dll"),
            key=lambda path: (len(path.parts), str(path).lower()),
        )
        if matches:
            return matches[0]
    return None


def read_32bit_com_registration(progid: str) -> dict[str, Any]:
    """Read a 32-bit COM registration without instantiating the COM class."""
    result: dict[str, Any] = {"progid": progid, "status": "missing"}
    if os.name != "nt":
        result["reason"] = "windows_required"
        return result
    try:
        import winreg

        access = winreg.KEY_READ | winreg.KEY_WOW64_32KEY
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"{progid}\CLSID", 0, access) as key:
            clsid = str(winreg.QueryValueEx(key, "")[0])
        result["clsid"] = clsid
        for server_kind in ("InprocServer32", "LocalServer32"):
            try:
                with winreg.OpenKey(
                    winreg.HKEY_CLASSES_ROOT,
                    rf"CLSID\{clsid}\{server_kind}",
                    0,
                    access,
                ) as key:
                    server_value, registry_type = winreg.QueryValueEx(key, "")
            except OSError:
                continue
            server_text = os.path.expandvars(str(server_value or "").strip().strip('"'))
            result.update(
                {
                    "status": "registered",
                    "server_kind": server_kind,
                    "server_value": server_text,
                    "registry_type": int(registry_type),
                }
            )
            if server_kind == "InprocServer32":
                server_path = Path(server_text)
                result["server_exists"] = server_path.is_file()
                result["server_path"] = str(server_path)
            else:
                executable = server_text.split('" "', 1)[0].strip('"')
                result["server_exists"] = Path(executable).is_file()
                result["server_path"] = executable
            return result
        result["reason"] = "com_server_registration_missing"
    except (OSError, ValueError) as exc:
        result["reason"] = f"registry_read_failed:{exc}"
    return result


def installed_analyst_msi_products() -> list[dict[str, str]]:
    products: list[dict[str, str]] = []
    if os.name != "nt":
        return products
    try:
        import winreg

        access = winreg.KEY_READ | winreg.KEY_WOW64_32KEY
        root_path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, root_path, 0, access) as root:
            for index in range(winreg.QueryInfoKey(root)[0]):
                subkey_name = winreg.EnumKey(root, index)
                try:
                    with winreg.OpenKey(root, subkey_name, 0, access) as subkey:
                        display_name = str(winreg.QueryValueEx(subkey, "DisplayName")[0])
                        windows_installer = int(winreg.QueryValueEx(subkey, "WindowsInstaller")[0])
                        try:
                            display_version = str(winreg.QueryValueEx(subkey, "DisplayVersion")[0])
                        except OSError:
                            display_version = ""
                except (OSError, ValueError):
                    continue
                if "analyst" not in display_name.lower() or windows_installer != 1:
                    continue
                products.append(
                    {
                        "product_code": subkey_name.upper(),
                        "display_name": display_name,
                        "display_version": display_version,
                    }
                )
    except OSError:
        return products
    return products


def current_msi_component_state(product_code: str, component_code: str) -> dict[str, Any]:
    """Read the current component key path; this call does not install or repair anything."""
    if os.name != "nt":
        return {"state": -1, "path": ""}
    try:
        import ctypes
        from ctypes import wintypes

        get_component_path = ctypes.WinDLL("msi").MsiGetComponentPathW
        get_component_path.argtypes = [
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        get_component_path.restype = ctypes.c_int
        length = wintypes.DWORD(32768)
        buffer = ctypes.create_unicode_buffer(length.value)
        state = int(get_component_path(product_code, component_code, buffer, ctypes.byref(length)))
        return {"state": state, "path": buffer.value}
    except (AttributeError, OSError, ValueError):
        return {"state": -1, "path": ""}


def query_analyst_msi_health_issues(
    products: Sequence[dict[str, str]],
    *,
    runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> list[dict[str, Any]]:
    """Return unresolved Installer component failures already recorded by Windows."""
    product_codes = {str(item.get("product_code") or "").upper() for item in products}
    if os.name != "nt" or not product_codes:
        return []
    query = "*[System[Provider[@Name='MsiInstaller'] and (EventID=1004)]]"
    try:
        completed = runner(
            ["wevtutil", "qe", "Application", f"/q:{query}", "/c:512", "/rd:true", "/f:xml"],
            text=True,
            capture_output=True,
            timeout=15,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if completed.returncode != 0 or not completed.stdout.strip():
        return []
    try:
        root = ET.fromstring(f"<Events>{completed.stdout}</Events>")
    except ET.ParseError:
        return []
    issues: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for event in root.findall("e:Event", MSI_EVENT_NAMESPACE):
        values = [str(item.text or "") for item in event.findall("e:EventData/e:Data", MSI_EVENT_NAMESPACE)]
        if len(values) < 4 or values[0].upper() not in product_codes:
            continue
        product_code, feature, component_code, resource = values[:4]
        resource_missing = bool(resource and resource != "(NULL)" and not Path(resource).exists())
        if not resource_missing:
            continue
        current_state = current_msi_component_state(product_code, component_code)
        current_path = str(current_state.get("path") or "")
        if int(current_state.get("state", -1)) == 3 and current_path and Path(current_path).exists():
            continue
        key = (product_code.upper(), component_code.upper(), resource.lower())
        if key in seen:
            continue
        seen.add(key)
        time_node = event.find("e:System/e:TimeCreated", MSI_EVENT_NAMESPACE)
        issues.append(
            {
                "product_code": product_code,
                "feature": feature,
                "component_code": component_code,
                "missing_resource": resource,
                "current_component_state": int(current_state.get("state", -1)),
                "current_component_path": current_path,
                "event_time_utc": time_node.attrib.get("SystemTime", "") if time_node is not None else "",
                "evidence": "Windows MsiInstaller event 1004",
            }
        )
    return issues


def evaluate_com_preflight(
    registrations: Sequence[dict[str, Any]],
    interop: Path,
    msi_products: Sequence[dict[str, str]],
    msi_health_issues: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    reasons: list[str] = []
    for registration in registrations:
        progid = str(registration.get("progid") or "unknown")
        if registration.get("status") != "registered":
            reasons.append(f"{progid}:not_registered")
            continue
        server_value = str(registration.get("server_value") or "")
        if not registration.get("server_exists"):
            reasons.append(f"{progid}:registered_server_missing")
        if "msiexec" in server_value.lower() or not Path(str(registration.get("server_path") or "")).is_absolute():
            reasons.append(f"{progid}:advertised_or_indirect_com_registration")
    if not interop.is_file():
        reasons.append("interop_dll_missing")
    if msi_health_issues:
        reasons.append("analyst_msi_component_health_failed")
    return {
        "status": "blocked_method_or_license" if reasons else "pass",
        "safe_to_instantiate_com": not reasons,
        "reasons": reasons,
        "registrations": list(registrations),
        "interop_dll": str(interop),
        "interop_exists": interop.is_file(),
        "analyst_msi_products": list(msi_products),
        "msi_health_issues": list(msi_health_issues),
        "interpretation": (
            "COM was not instantiated when registration or Windows Installer health was unsafe. "
            "Repair or reinstall Analyst separately, or provide an explicit DAD/PDA chromatogram CSV."
        ),
    }


def preflight_analyst_com(interop: Path) -> dict[str, Any]:
    registrations = [read_32bit_com_registration(progid) for progid in REQUIRED_COM_PROGIDS]
    products = installed_analyst_msi_products()
    issues = query_analyst_msi_health_issues(products)
    return evaluate_com_preflight(registrations, interop, products, issues)


def snapshot_msiexec_pids() -> set[int]:
    if os.name != "nt":
        return set()
    try:
        import psutil  # type: ignore

        return {
            int(process.info["pid"])
            for process in psutil.process_iter(["pid", "name"])
            if str(process.info.get("name") or "").lower() == "msiexec.exe"
        }
    except (ImportError, OSError):
        completed = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq msiexec.exe", "/FO", "CSV", "/NH"],
            text=True,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        pids: set[int] = set()
        for row in csv.reader(completed.stdout.splitlines()):
            if len(row) >= 2 and row[0].lower() == "msiexec.exe":
                try:
                    pids.add(int(row[1]))
                except ValueError:
                    continue
        return pids


def terminate_owned_process_tree(process: subprocess.Popen[str]) -> None:
    if process.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            text=True,
            capture_output=True,
            check=False,
        )
    else:  # pragma: no cover - exporter itself is Windows-only
        process.terminate()
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        process.kill()


def run_guarded_com_command(
    command: Sequence[str],
    *,
    timeout_seconds: int,
    process_snapshot: Callable[[], set[int]] = snapshot_msiexec_pids,
    popen_factory: Callable[..., subprocess.Popen[str]] = subprocess.Popen,
    poll_seconds: float = 0.2,
) -> dict[str, Any]:
    baseline_msiexec = process_snapshot()
    process = popen_factory(
        list(command),
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        errors="replace",
    )
    deadline = time.monotonic() + timeout_seconds
    detected_msiexec: set[int] = set()
    timed_out = False
    while process.poll() is None:
        detected_msiexec = process_snapshot() - baseline_msiexec
        if detected_msiexec:
            terminate_owned_process_tree(process)
            break
        if time.monotonic() >= deadline:
            timed_out = True
            terminate_owned_process_tree(process)
            break
        time.sleep(poll_seconds)
    detected_msiexec.update(process_snapshot() - baseline_msiexec)
    stdout, stderr = process.communicate()
    return {
        "returncode": process.returncode if process.returncode is not None else 1,
        "stdout": stdout,
        "stderr": stderr,
        "msi_self_repair_detected": bool(detected_msiexec),
        "new_msiexec_pids": sorted(detected_msiexec),
        "timed_out": timed_out,
    }


def write_wide_csv(path: Path, traces: dict[float, list[dict[str, float]]]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    point_count = 0
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["rt_min", "wavelength_nm", "intensity"])
        for wavelength in sorted(traces):
            for row in sorted(traces[wavelength], key=lambda item: float(item["time_min"])):
                writer.writerow(
                    [f"{float(row['time_min']):.9g}", f"{wavelength:g}", f"{float(row['intensity']):.9g}"]
                )
                point_count += 1
    return point_count


def build_powershell_script(
    raw_wiff: Path,
    interop: Path,
    trace_paths: dict[float, Path],
    width_nm: float,
    sample_number: int,
    log_path: Path,
) -> str:
    trace_blocks: list[str] = []
    for wavelength, trace_path in trace_paths.items():
        start_nm = wavelength - width_nm / 2.0
        end_nm = wavelength + width_nm / 2.0
        trace_blocks.append(
            f"""
$chrom = New-Object -ComObject Analyst.FMANChromData
$allDataAvailable = 0
$tracePath = '{ps_single_quoted(trace_path)}'
Remove-Item -LiteralPath $tracePath -Force -ErrorAction SilentlyContinue
$wiff.GetDADXWC($sampleNumber, $deviceId, [int]$operatingMode, 0, $cycleCount, {start_nm:.8f}, {end_nm:.8f}, 0.0, $chrom, [ref]$allDataAvailable)
$pointCount = $chrom.GetNumberOfDataPoints()
$writer = New-Object IO.StreamWriter($tracePath, $false, (New-Object Text.UTF8Encoding($false)))
try {{
  for($pointIndex=1; $pointIndex -le $pointCount; $pointIndex++) {{
    [double]$x=$chrom.GetXValueInMin($pointIndex)
    [double]$y=$chrom.GetDataPointYValue($pointIndex)
    if([double]::IsNaN($x) -or [double]::IsInfinity($x) -or [double]::IsNaN($y) -or [double]::IsInfinity($y)) {{ throw 'Nonfinite optical point' }}
    $writer.WriteLine([string]::Format([Globalization.CultureInfo]::InvariantCulture,"{{0:R}}`t{{1:R}}",$x,$y))
  }}
}} finally {{ $writer.Dispose() }}
$size = (Get-Item -LiteralPath $tracePath -ErrorAction Stop).Length
Write-Log ('trace wavelength={wavelength:g} start={start_nm:.8f} end={end_nm:.8f} ' +
  'all_data_available=' + $allDataAvailable + ' points=' + $pointCount + ' bytes=' + $size)
"""
        )
    return f"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
function Write-Log([string]$Text) {{
  Add-Content -LiteralPath '{ps_single_quoted(log_path)}' -Value $Text
  Write-Output $Text
}}

# Disable Windows Installer UI inside this COM host. A broken Analyst install
# must fail as a blocked route instead of opening a repair/setup dialog.
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class PlantMSMsiUi {{
  [DllImport("msi.dll")]
  public static extern uint MsiSetInternalUI(uint level, IntPtr window);
}}
'@
[void][PlantMSMsiUi]::MsiSetInternalUI(2, [IntPtr]::Zero)

[Reflection.Assembly]::LoadFrom('{ps_single_quoted(interop)}') | Out-Null
$wiff = New-Object -ComObject Analyst.FMANWiffFile
$wiff.OpenWiffFile('{ps_single_quoted(raw_wiff)}')
try {{
  $sampleNumber = {sample_number}
  $sampleCount = $wiff.GetActualNumberOfSamples()
  if($sampleNumber -lt 1 -or $sampleNumber -gt $sampleCount) {{
    throw ('Requested sample ' + $sampleNumber + ' is outside 1..' + $sampleCount)
  }}
  $deviceId = 0
  $wiff.GetDADDeviceID($sampleNumber, [ref]$deviceId)
  [int16]$operatingMode = 0
  $wiff.GetDADOperatingMode($sampleNumber, $deviceId, [ref]$operatingMode)
  [single]$rangeStart = 0
  [single]$rangeEnd = 0
  [single]$rangeStep = 0
  $wiff.GetWaveLengthRange($sampleNumber, $deviceId, [ref]$rangeStart, [ref]$rangeEnd, [ref]$rangeStep)
  $dadScanCount = 0
  $wiff.GetNumberOfDADScans($sampleNumber, $deviceId, [ref]$dadScanCount)
  $cycleCount = $wiff.GetActualNumberOfCycles($sampleNumber, 0)
  Write-Log ('metadata samples=' + $sampleCount + ' sample=' + $sampleNumber +
    ' device=' + $deviceId + ' mode=' + $operatingMode + ' dad_scans=' + $dadScanCount +
    ' cycles=' + $cycleCount + ' wavelength_start=' + $rangeStart +
    ' wavelength_end=' + $rangeEnd + ' wavelength_step=' + $rangeStep)
  if($dadScanCount -le 0 -or $cycleCount -le 0) {{ throw 'No DAD scans were found in the selected sample' }}
  {''.join(trace_blocks)}
}} finally {{
  $wiff.CloseWiffFile()
}}
"""


def native_trace_is_complete(trace_rows, native):
    return (bool(trace_rows) and len(trace_rows)==int(native.get('point_count') or 0)
            and native.get('all_data_available')==1 and native.get('status')=='exported_vendor_trace'
            and all(math.isfinite(float(r[k])) for r in trace_rows for k in ['time_min','intensity'])
            and all(a['time_min']<b['time_min'] for a,b in zip(trace_rows,trace_rows[1:])))


def export_dad_traces(
    raw_wiff: Path,
    out_dir: Path,
    wavelengths: list[float],
    width_nm: float = 4.0,
    sample_number: int = 1,
    powershell32: Path = DEFAULT_PS32,
    interop: Path | None = None,
    tools_dir: Path | None = None,
    timeout_seconds: int = 180,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / "dad_auto_export_manifest.json"
    if os.name != "nt":
        raise RuntimeError("Analyst COM DAD export requires Windows")
    if not raw_wiff.is_file() or raw_wiff.suffix.lower() != ".wiff":
        raise RuntimeError(f"WIFF file not found: {raw_wiff}")
    if not powershell32.is_file():
        raise RuntimeError(f"32-bit PowerShell not found: {powershell32}")
    if width_nm <= 0 or width_nm > 100:
        raise ValueError("DAD wavelength width must be > 0 and <= 100 nm")
    if sample_number < 1:
        raise ValueError("DAD sample number must be >= 1")

    interop_path = find_interop(interop, tools_dir)
    if interop_path is None:
        raise RuntimeError("Interop.ExploreDataObjects.dll was not found; Analyst COM runtime is unavailable")

    preflight = preflight_analyst_com(interop_path)
    preflight_path = out_dir / "analyst_com_preflight.json"
    preflight_path.write_text(json.dumps(preflight, ensure_ascii=False, indent=2), encoding="utf-8")
    if preflight.get("status") != "pass":
        manifest = {
            "status": "blocked_method_or_license",
            "route": "analyst_com_background",
            "gui_automation_used": False,
            "raw_wiff": str(raw_wiff),
            "requested_wavelengths_nm": wavelengths,
            "interop_dll": str(interop_path),
            "preflight": str(preflight_path),
            "block_reason": ";".join(str(item) for item in preflight.get("reasons", [])),
            "dad_chromatogram_csv": "",
            "merged_point_count": 0,
            "interpretation": (
                "Analyst COM was not instantiated because the read-only preflight found an unsafe "
                "registration or Windows Installer repair condition. No Analyst install/repair action was allowed."
            ),
        }
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        with (out_dir / "dad_auto_export_status.csv").open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.DictWriter(handle, fieldnames=["status", "reason"])
            writer.writeheader()
            writer.writerow({"status": manifest["status"], "reason": manifest["block_reason"]})
        return manifest

    trace_dir = out_dir / "vendor_text_exports"
    trace_dir.mkdir(parents=True, exist_ok=True)
    trace_paths = {
        wavelength: trace_dir / f"DAD_{safe_name(f'{wavelength:g}nm')}.txt" for wavelength in wavelengths
    }
    log_path = out_dir / "analyst_com_dad_export.log"
    log_path.unlink(missing_ok=True)
    bridge_script = Path(__file__).resolve().with_name("plantms_dad_bridge.ps1")
    if not bridge_script.is_file():
        raise RuntimeError(f"PlantMS-DAD-Bridge script was not found: {bridge_script}")
    bridge_request_path = out_dir / "dad_bridge_request.json"
    bridge_response_path = out_dir / "dad_bridge_response.json"
    bridge_request = {
        "protocol": "plantms.dad.bridge/v1",
        "operation": "extract",
        "raw_wiff": str(raw_wiff.resolve()),
        "sample_number": sample_number,
        "interop_dll": str(interop_path.resolve()),
        "traces": [
            {
                "wavelength_nm": wavelength,
                "range_start_nm": wavelength - width_nm / 2.0,
                "range_end_nm": wavelength + width_nm / 2.0,
                "trace_file": str(trace_path.resolve()),
            }
            for wavelength, trace_path in trace_paths.items()
        ],
    }
    bridge_request_path.write_text(
        json.dumps(bridge_request, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    completed = run_guarded_com_command(
        [
            str(powershell32),
            "-NoProfile",
            "-NonInteractive",
            "-STA",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(bridge_script),
            "-RequestPath",
            str(bridge_request_path),
            "-ResponsePath",
            str(bridge_response_path),
        ],
        timeout_seconds=timeout_seconds,
    )
    (out_dir / "analyst_com_dad_export_stdout.txt").write_text(str(completed["stdout"]), encoding="utf-8")
    (out_dir / "analyst_com_dad_export_stderr.txt").write_text(str(completed["stderr"]), encoding="utf-8")

    try:
        bridge_response = json.loads(bridge_response_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        bridge_response = {
            "status": "blocked_bridge_missing_response",
            "block_reason": "The 32-bit bridge did not write a valid JSON response",
        }

    traces: dict[float, list[dict[str, float]]] = {}
    rows: list[dict[str, Any]] = []
    for wavelength, path in trace_paths.items():
        trace_rows, warnings = read_peakview_text(path)
        summary = summarize_trace(path, "dad_xwc")
        native=next((r for r in bridge_response.get('traces',[]) if float(r.get('wavelength_nm',-1))==wavelength),{})
        expected=int(native.get('point_count') or 0)
        valid=native_trace_is_complete(trace_rows,native)
        if len(trace_rows)!=expected:warnings.append(f'native_point_count_mismatch:{len(trace_rows)}/{expected}')
        if valid:
            traces[wavelength] = trace_rows
        rows.append(
            {
                "wavelength_nm": f"{wavelength:g}",
                "width_nm": f"{width_nm:g}",
                "range_start_nm": f"{wavelength - width_nm / 2.0:g}",
                "range_end_nm": f"{wavelength + width_nm / 2.0:g}",
                "status": "complete_vendor_com_dad_wavelength_export" if valid else "blocked_missing_artifact",
                "trace_file": str(path),
                "points": len(trace_rows),
                'native_point_count':expected,
                'dense_native_points_verified':valid,
                "max_intensity": summary.get("max_intensity", "0"),
                "apex_rt_min": summary.get("apex_rt_min", ""),
                "warnings": ";".join(warnings),
            }
        )

    merged = out_dir / "dad_chromatogram.csv"
    merged_points = write_wide_csv(merged, traces) if traces else 0
    all_requested_complete = len(traces) == len(wavelengths)
    bridge_status = str(bridge_response.get("status") or "")
    if completed["msi_self_repair_detected"]:
        status = "blocked_method_or_license"
    elif (
        completed["returncode"] == 0
        and bridge_status == "complete_dad_extract"
        and all_requested_complete
        and merged_points > 0
    ):
        status = "complete_vendor_com_dad_export"
    elif traces and merged_points > 0:
        status = "usable_partial_vendor_com_dad_export"
    elif bridge_status in {
        "blocked_no_dad_channel",
        "blocked_invalid_wavelength_metadata",
        "blocked_wavelength_unavailable",
        "blocked_analyst_com_or_license",
        "blocked_bridge_failure",
        "blocked_bridge_missing_response",
    }:
        status = bridge_status
    elif completed["returncode"] != 0:
        status = "blocked_vendor_com_dad_export_failed"
    else:
        status = "blocked_missing_artifact"

    manifest = {
        "status": status,
        "route": "analyst_com_background",
        "gui_automation_used": False,
        "raw_wiff": str(raw_wiff),
        "sample_number": sample_number,
        "interop_dll": str(interop_path),
        "powershell32": str(powershell32),
        "bridge_protocol": "plantms.dad.bridge/v1",
        "bridge_name": "PlantMS-DAD-Bridge",
        "bridge_process_bitness": bridge_response.get("process_bitness"),
        "bridge_script": str(bridge_script),
        "bridge_request": str(bridge_request_path),
        "bridge_response": str(bridge_response_path),
        "bridge_status": bridge_status,
        "bridge_block_reason": str(bridge_response.get("block_reason") or ""),
        "detector_metadata": bridge_response.get("metadata") or {},
        "preflight": str(preflight_path),
        "requested_wavelengths_nm": wavelengths,
        "completed_wavelengths_nm": sorted(traces),
        "width_nm": width_nm,
        "dad_chromatogram_csv": str(merged),
        "merged_point_count": merged_points,
        "returncode": completed["returncode"],
        "msi_self_repair_detected": completed["msi_self_repair_detected"],
        "new_msiexec_pids": completed["new_msiexec_pids"],
        "timed_out": completed["timed_out"],
        "rows": rows,
        "log": str(log_path),
        "interpretation": (
            "Selected wavelengths count as active only when the background Analyst COM route writes "
            "non-empty vendor traces and the merged chromatogram is consumed by DAD peak/link audits."
        ),
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    with (out_dir / "dad_auto_export_status.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]) if rows else ["status"])
        writer.writeheader()
        writer.writerows(rows)
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description="Export selected SCIEX DAD/PDA wavelengths through background Analyst COM.")
    parser.add_argument("--raw-wiff", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--wavelengths", required=True)
    parser.add_argument("--width-nm", type=float, default=4.0)
    parser.add_argument("--sample-number", type=int, default=1)
    parser.add_argument("--powershell32", type=Path, default=DEFAULT_PS32)
    parser.add_argument("--interop", type=Path)
    parser.add_argument("--tools-dir", type=Path)
    parser.add_argument("--timeout-seconds", type=int, default=180)
    args = parser.parse_args()
    try:
        manifest = export_dad_traces(
            raw_wiff=args.raw_wiff,
            out_dir=args.out_dir,
            wavelengths=parse_wavelengths(args.wavelengths),
            width_nm=args.width_nm,
            sample_number=args.sample_number,
            powershell32=args.powershell32,
            interop=args.interop,
            tools_dir=args.tools_dir,
            timeout_seconds=args.timeout_seconds,
        )
    except Exception as exc:  # noqa: BLE001 - route must land an explicit block.
        args.out_dir.mkdir(parents=True, exist_ok=True)
        error_text = str(exc)
        method_block_markers = (
            "requires Windows",
            "PowerShell not found",
            "COM runtime is unavailable",
            "Interop.ExploreDataObjects.dll was not found",
        )
        manifest = {
            "status": (
                "blocked_method_or_license"
                if any(marker in error_text for marker in method_block_markers)
                else "blocked_vendor_com_dad_export_failed"
            ),
            "route": "analyst_com_background",
            "gui_automation_used": False,
            "raw_wiff": str(args.raw_wiff),
            "error": error_text,
        }
        (args.out_dir / "dad_auto_export_manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0 if manifest.get("status") == "complete_vendor_com_dad_export" else 2


if __name__ == "__main__":
    raise SystemExit(main())
