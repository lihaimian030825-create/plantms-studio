from __future__ import annotations

import argparse
import csv
import importlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any


def version_for(module_name: str) -> str:
    try:
        module = importlib.import_module(module_name)
    except Exception as exc:
        return f"import_failed: {exc}"
    return str(getattr(module, "__version__", ""))


def package_report() -> list[dict[str, str]]:
    packages = [
        ("numpy", "numpy"),
        ("pandas", "pandas"),
        ("pymzML", "pymzml"),
        ("Pyteomics", "pyteomics"),
        ("matchms", "matchms"),
        ("Spec2Vec", "spec2vec"),
        ("MS2DeepScore", "ms2deepscore"),
        ("pyOpenMS", "pyopenms"),
        ("RDKit", "rdkit"),
        ("gensim", "gensim"),
    ]
    rows = []
    for label, module_name in packages:
        version = version_for(module_name)
        rows.append(
            {
                "name": label,
                "module": module_name,
                "status": "ok" if not version.startswith("import_failed") else "missing_or_failed",
                "version": version,
            }
        )
    return rows


def find_paths(names: list[str], tools_dir: Path | None) -> list[str]:
    found: list[str] = []
    for name in names:
        path = shutil.which(name)
        if path:
            found.append(str(Path(path)))
    if tools_dir and tools_dir.exists():
        for name in names:
            found.extend(str(path) for path in tools_dir.rglob(name))
    seen = set()
    unique = []
    for item in found:
        key = item.lower()
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


def common_windows_tool_paths(label: str, names: list[str]) -> list[str]:
    roots = [Path(r"C:\Program Files"), Path(r"C:\Program Files (x86)")]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        roots.append(Path(local))
    patterns: list[str] = []
    if label in {"msconvert", "msdir", "msaccess"}:
        patterns = [f"ProteoWizard*/**/{name}" for name in names]
    elif label in {"MZmine GUI", "MZmine console"}:
        patterns = [f"MZmine*/**/{name}" for name in names]
    elif label == "SIRIUS CLI":
        patterns = [f"SIRIUS*/**/{name}" for name in names]
    hits: list[str] = []
    for root in roots:
        if not root.exists():
            continue
        for pattern in patterns:
            hits.extend(str(path) for path in root.glob(pattern))
    return hits


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    fields: list[str] = []
    for row in rows:
        for key in row:
            if key not in fields:
                fields.append(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def run_short(command: list[str], timeout: int = 60) -> dict[str, Any]:
    try:
        proc = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
        return {
            "command": command,
            "returncode": proc.returncode,
            "stdout_tail": proc.stdout[-2000:],
            "stderr_tail": proc.stderr[-2000:],
        }
    except Exception as exc:
        return {"command": command, "returncode": None, "error": str(exc)}


def external_tool_report(tools_dir: Path | None) -> list[dict[str, Any]]:
    specs = [
        ("msconvert", ["msconvert.exe", "msconvert"]),
        ("msdir", ["msdir.exe", "msdir"]),
        ("msaccess", ["msaccess.exe", "msaccess"]),
        ("MZmine GUI", ["mzmine.exe"]),
        ("MZmine console", ["mzmine_console.exe"]),
        ("MS-DIAL console", ["MSDIALCUI.exe"]),
        ("SIRIUS CLI", ["sirius.exe", "sirius.bat", "sirius"]),
        ("PeakView/SCIEX OS/Analyst", ["PeakView.exe", "SCIEX OS.exe", "Analyst.exe"]),
    ]
    vendor_paths = [
        Path(r"C:\Program Files (x86)\Analyst\bin\Analyst.exe"),
        Path(r"C:\Program Files\Analyst\bin\Analyst.exe"),
        Path(r"C:\Program Files (x86)\AB SCIEX\PeakView\PeakView.exe"),
        Path(r"C:\Program Files\AB SCIEX\PeakView\PeakView.exe"),
        Path(r"C:\Program Files (x86)\SCIEX\PeakView\PeakView.exe"),
        Path(r"C:\Program Files\SCIEX\PeakView\PeakView.exe"),
        Path(r"C:\Program Files\SCIEX OS\SCIEX OS.exe"),
        Path(r"C:\Program Files (x86)\SCIEX OS\SCIEX OS.exe"),
    ]
    for env_name in ("PEAKVIEW_EXE", "SCIEX_OS_EXE", "ANALYST_EXE"):
        value = os.environ.get(env_name)
        if value:
            vendor_paths.append(Path(value))
    vendor_common_paths = {"PeakView/SCIEX OS/Analyst": vendor_paths}
    rows = []
    for label, names in specs:
        paths = find_paths(names, tools_dir)
        for candidate in common_windows_tool_paths(label, names):
            if candidate not in paths:
                paths.append(candidate)
        for candidate in vendor_common_paths.get(label, []):
            if candidate.exists() and str(candidate) not in paths:
                paths.append(str(candidate))
        rows.append({"name": label, "status": "found" if paths else "not_found", "paths": paths})
    return rows


def analyst_vendor_capability_report(external: list[dict[str, Any]]) -> dict[str, Any]:
    vendor = next((row for row in external if row["name"] == "PeakView/SCIEX OS/Analyst"), {})
    paths = [Path(path) for path in vendor.get("paths", [])]
    analyst_paths = [str(path) for path in paths if path.name.lower() == "analyst.exe"]
    peakview_paths = [str(path) for path in paths if path.name.lower() == "peakview.exe"]
    sciex_os_paths = [str(path) for path in paths if path.name.lower() == "sciex os.exe"]

    report: dict[str, Any] = {
        "analyst_executable_found": bool(analyst_paths),
        "peakview_executable_found": bool(peakview_paths),
        "sciex_os_executable_found": bool(sciex_os_paths),
        "analyst_paths": analyst_paths,
        "peakview_paths": peakview_paths,
        "sciex_os_paths": sciex_os_paths,
        "analyst_com_explore_dir_available": False,
        "analyst_com_check": None,
        "vendor_evidence_status": "software_only_no_vendor_export",
        "evidence_rule": "Vendor software counts as evidence only after EIC/MS1/MS2 exports, screenshots, or a filled review table are written and merged.",
    }

    syswow64_ps = Path(os.environ.get("WINDIR", r"C:\Windows")) / "SysWOW64" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    if syswow64_ps.exists():
        script = (
            "$ErrorActionPreference='Stop'; "
            "$t=[type]::GetTypeFromProgID('Analyst.ExploreDir'); "
            "if($null -eq $t){ throw 'Analyst.ExploreDir ProgID not found' }; "
            "$obj=[Activator]::CreateInstance($t); "
            "$members=$obj | Get-Member | Where-Object { $_.Name -in @('OpenWiffFile','ShowTIC','ShowSpectrum','ShowXICUseRange','ListData') } | Select-Object -ExpandProperty Name; "
            "[pscustomobject]@{available=$true; members=($members -join ',')} | ConvertTo-Json -Compress"
        )
        check = run_short([str(syswow64_ps), "-NoProfile", "-Command", script], timeout=20)
        report["analyst_com_check"] = check
        text = f"{check.get('stdout_tail', '')}\n{check.get('stderr_tail', '')}"
        report["analyst_com_explore_dir_available"] = check.get("returncode") == 0 and "OpenWiffFile" in text
    else:
        report["analyst_com_check"] = {"error": f"32-bit PowerShell not found: {syswow64_ps}"}

    if report["peakview_executable_found"] or report["sciex_os_executable_found"]:
        report["vendor_review_route"] = "direct_gui_or_export_possible_if_raw_open_and_export_artifacts_are_written"
    elif report["analyst_com_explore_dir_available"]:
        report["vendor_review_route"] = "analyst_32bit_com_available_but_raw_open_and_export_must_be_validated_per_dataset"
    elif report["analyst_executable_found"]:
        report["vendor_review_route"] = "analyst_executable_found_but_com_or_gui_export_not_validated"
    else:
        report["vendor_review_route"] = "vendor_software_not_found"
    return report


def sirius_preflight(sirius_path: str | None) -> dict[str, Any]:
    if not sirius_path:
        return {"usable": False, "reason": "SIRIUS executable not found."}
    sirius = Path(sirius_path)
    if not sirius.exists():
        return {"usable": False, "reason": f"SIRIUS executable not found: {sirius}"}
    limits = run_short([str(sirius), "login", "--limits"], timeout=90)
    text = f"{limits.get('stdout_tail', '')}\n{limits.get('stderr_tail', '')}"
    fail_tokens = [
        "Not logged in",
        "No valid refresh token",
        "Not License information found",
        "TERMS ERROR",
        "Bad HTTP Response Code: 403",
        "Login ERROR",
    ]
    usable = limits.get("returncode") == 0 and "Active License Info" in text and not any(token in text for token in fail_tokens)
    reason = "SIRIUS license/login usable." if usable else "SIRIUS installed but login/license/terms preflight did not pass."
    return {"usable": usable, "reason": reason, "limits": limits}


def tool_paths(external: list[dict[str, Any]], label: str) -> list[str]:
    row = next((item for item in external if item["name"] == label), None)
    return list(row.get("paths", [])) if row else []


def run_audit_dual_conversion(args: argparse.Namespace, out_dir: Path) -> tuple[str, list[str], str]:
    if not args.mzml or not args.mgf:
        return "blocked_missing_input", [], "mzML and MGF are required for conversion QA landing."
    audit_dir = out_dir / "proteowizard_conversion_audit"
    command = [
        sys.executable,
        str(Path(__file__).resolve().parent / "audit_dual_conversion.py"),
        "--mzml",
        str(args.mzml),
        "--mgf",
        str(args.mgf),
        "--out-dir",
        str(audit_dir),
    ]
    proc = subprocess.run(command, text=True, capture_output=True)
    (audit_dir / "audit_dual_conversion_stdout.txt").write_text(proc.stdout, encoding="utf-8", errors="replace")
    (audit_dir / "audit_dual_conversion_stderr.txt").write_text(proc.stderr, encoding="utf-8", errors="replace")
    artifacts = [str(path) for path in audit_dir.rglob("*") if path.is_file()]
    if proc.returncode == 0:
        return "complete", artifacts, "mzML/MGF conversion QA passed."
    if artifacts:
        return "usable_partial", artifacts, "conversion QA wrote audit artifacts but did not pass; inspect dual_conversion_audit.json."
    return "blocked_missing_artifact", artifacts, "conversion QA did not write audit artifacts."


def run_mzmine_package(args: argparse.Namespace, external: list[dict[str, Any]], out_dir: Path) -> tuple[str, list[str], str]:
    mzmine_console = args.mzmine_console or (tool_paths(external, "MZmine console")[:1] or [""])[0]
    if not mzmine_console:
        return "blocked_method_or_license", [], "MZmine console executable was not found."
    if not args.mzml:
        return "blocked_missing_input", [], "MZmine landing requires --mzml to prepare the cross-check package."
    package_dir = out_dir / "mzmine_crosscheck_package"
    command = [
        sys.executable,
        str(Path(__file__).resolve().parent / "prepare_mzmine_crosscheck_package.py"),
        "--mzmine-console",
        str(mzmine_console),
        "--mzml",
        str(args.mzml),
        "--out-dir",
        str(package_dir),
    ]
    if args.mzmine_batch:
        command.extend(["--batch", str(args.mzmine_batch)])
    proc = subprocess.run(command, text=True, capture_output=True)
    (package_dir / "prepare_mzmine_stdout.txt").write_text(proc.stdout, encoding="utf-8", errors="replace")
    (package_dir / "prepare_mzmine_stderr.txt").write_text(proc.stderr, encoding="utf-8", errors="replace")
    artifacts = [str(path) for path in package_dir.rglob("*") if path.is_file()]
    manifest = read_json(package_dir / "mzmine_crosscheck_manifest.json")
    if proc.returncode == 0 and manifest.get("status") == "ready_to_run":
        return "usable_partial", artifacts, "MZmine command package is ready; run it to create official feature evidence."
    if artifacts:
        return "usable_partial", artifacts, manifest.get("blocked_reason") or "MZmine package landed with a blocked or partial state."
    return "blocked_missing_artifact", artifacts, "MZmine package did not write artifacts."


def run_peakview_surrogate(args: argparse.Namespace, external: list[dict[str, Any]], out_dir: Path) -> tuple[str, list[str], str]:
    if args.peakview_review and Path(args.peakview_review).exists():
        return "complete", [str(Path(args.peakview_review))], "Filled PeakView/manual review table supplied."
    vendor_paths = tool_paths(external, "PeakView/SCIEX OS/Analyst")
    if not args.run_peakview_surrogate:
        if vendor_paths:
            return "usable_partial", vendor_paths, "Vendor software found; row-level exports or a filled review table are still required."
        return "blocked_method_or_license", [], "Vendor software not found and surrogate export was not requested."
    if not args.mzml or not args.feature_table:
        return "blocked_missing_input", [], "PeakView surrogate landing requires --mzml and --feature-table."
    surrogate_dir = out_dir / "peakview_surrogate_evidence"
    command = [
        sys.executable,
        str(Path(__file__).resolve().parent / "export_peakview_surrogate_evidence.py"),
        "--mzml",
        str(args.mzml),
        "--features",
        str(args.feature_table),
        "--out-dir",
        str(surrogate_dir),
        "--python",
        sys.executable,
        "--max-features",
        str(args.surrogate_max_features),
    ]
    proc = subprocess.run(command, text=True, capture_output=True)
    (surrogate_dir / "export_peakview_surrogate_stdout.txt").write_text(proc.stdout, encoding="utf-8", errors="replace")
    (surrogate_dir / "export_peakview_surrogate_stderr.txt").write_text(proc.stderr, encoding="utf-8", errors="replace")
    artifacts = [str(path) for path in surrogate_dir.rglob("*") if path.is_file()]
    manifest = read_json(surrogate_dir / "peakview_surrogate_export_manifest.json")
    if proc.returncode == 0 and manifest.get("status") == "usable_partial_peakview_surrogate_export":
        return "usable_partial", artifacts, "mzML-derived PeakView surrogate evidence landed; it is not vendor/manual confirmation."
    if artifacts:
        return "usable_partial", artifacts, manifest.get("status") or "PeakView surrogate wrote artifacts but did not complete."
    return "blocked_missing_artifact", artifacts, "PeakView surrogate did not write artifacts."


def external_tool_landing(report: dict[str, Any], args: argparse.Namespace, out_dir: Path) -> list[dict[str, Any]]:
    external = report["external_tools"]
    landing_dir = out_dir / "external_tool_landing"
    landing_dir.mkdir(parents=True, exist_ok=True)

    rows: list[dict[str, Any]] = []
    pwiz_paths = tool_paths(external, "msconvert") + tool_paths(external, "msaccess")
    pwiz_status, pwiz_artifacts, pwiz_reason = run_audit_dual_conversion(args, landing_dir)
    if not pwiz_paths and pwiz_status == "blocked_missing_input":
        pwiz_status = "blocked_method_or_license"
        pwiz_reason = "ProteoWizard executables were not found and no mzML/MGF pair was supplied for conversion QA."
    rows.append(
        {
            "tool_route": "ProteoWizard",
            "landing_status": pwiz_status,
            "detected_paths": "; ".join(pwiz_paths),
            "evidence_artifacts": "; ".join(pwiz_artifacts[:10]),
            "interpretation": pwiz_reason,
            "required_for": "raw conversion and conversion QA",
        }
    )

    sirius_paths = tool_paths(external, "SIRIUS CLI")
    sirius = report["sirius_preflight"]
    sirius_artifact = landing_dir / "sirius_preflight.json"
    sirius_artifact.write_text(json.dumps(sirius, ensure_ascii=True, indent=2), encoding="utf-8")
    rows.append(
        {
            "tool_route": "SIRIUS",
            "landing_status": "complete" if sirius.get("usable") else "blocked_method_or_license",
            "detected_paths": "; ".join(sirius_paths),
            "evidence_artifacts": str(sirius_artifact),
            "interpretation": sirius.get("reason", ""),
            "required_for": "formula/CSI/CANOPUS support",
        }
    )

    mzmine_status, mzmine_artifacts, mzmine_reason = run_mzmine_package(args, external, landing_dir)
    rows.append(
        {
            "tool_route": "MZmine",
            "landing_status": mzmine_status,
            "detected_paths": "; ".join(tool_paths(external, "MZmine console") + tool_paths(external, "MZmine GUI")),
            "evidence_artifacts": "; ".join(mzmine_artifacts[:10]),
            "interpretation": mzmine_reason,
            "required_for": "independent feature-detection cross-check",
        }
    )

    peakview_status, peakview_artifacts, peakview_reason = run_peakview_surrogate(args, external, landing_dir)
    rows.append(
        {
            "tool_route": "PeakView/SCIEX OS/Analyst",
            "landing_status": peakview_status,
            "detected_paths": "; ".join(tool_paths(external, "PeakView/SCIEX OS/Analyst")),
            "evidence_artifacts": "; ".join(peakview_artifacts[:10]),
            "interpretation": peakview_reason,
            "required_for": "vendor/manual peak review or conservative surrogate",
        }
    )
    for row in rows:
        slug = (
            str(row["tool_route"])
            .lower()
            .replace("/", "_")
            .replace(" ", "_")
            .replace("(", "")
            .replace(")", "")
        )
        route_json = landing_dir / f"{slug}_landing_status.json"
        route_json.write_text(json.dumps(row, ensure_ascii=True, indent=2), encoding="utf-8")
        artifacts = [item for item in str(row.get("evidence_artifacts", "")).split("; ") if item]
        if str(route_json) not in artifacts:
            artifacts.insert(0, str(route_json))
        row["evidence_artifacts"] = "; ".join(artifacts[:12])
    write_csv(landing_dir / "external_tool_landing_ledger.csv", rows)
    (landing_dir / "external_tool_landing_summary.json").write_text(
        json.dumps(
            {
                "tool_count": len(rows),
                "complete_count": sum(1 for row in rows if row["landing_status"] == "complete"),
                "usable_partial_count": sum(1 for row in rows if row["landing_status"] == "usable_partial"),
                "blocked_count": sum(1 for row in rows if str(row["landing_status"]).startswith("blocked")),
                "ledger": str(landing_dir / "external_tool_landing_ledger.csv"),
            },
            ensure_ascii=True,
            indent=2,
        ),
        encoding="utf-8",
    )
    return rows


def workflow_readiness(report: dict[str, Any]) -> dict[str, Any]:
    packages = {row["name"]: row["status"] for row in report["python_packages"]}
    tools = {row["name"]: row for row in report["external_tools"]}
    vendor_capabilities = report.get("vendor_capabilities", {})
    ready = {
        "conversion_and_raw_qa": all(tools[name]["status"] == "found" for name in ("msconvert", "msdir", "msaccess")),
        "structured_mzml_audit": packages.get("pymzML") == "ok" or packages.get("pyOpenMS") == "ok",
        "public_library_matchms": packages.get("matchms") == "ok",
        "ml_similarity_packages_present": packages.get("Spec2Vec") == "ok" and packages.get("MS2DeepScore") == "ok",
        "ml_similarity_model_files_required": True,
        "mzmine_available": tools["MZmine console"]["status"] == "found" or tools["MZmine GUI"]["status"] == "found",
        "msdial_available": tools["MS-DIAL console"]["status"] == "found",
        "sirius_validation_available_now": bool(report["sirius_preflight"].get("usable")),
        "peakview_manual_review_available": tools["PeakView/SCIEX OS/Analyst"]["status"] == "found",
        "analyst_com_control_available": bool(vendor_capabilities.get("analyst_com_explore_dir_available")),
        "peakview_executable_found": bool(vendor_capabilities.get("peakview_executable_found")),
        "vendor_peak_evidence_requires_export_or_review_table": True,
    }
    notes = []
    if ready["ml_similarity_packages_present"]:
        notes.append("Spec2Vec/MS2DeepScore packages are present, but trained model files must be supplied before ML scores can be generated.")
    if ready["mzmine_available"]:
        notes.append("MZmine is available; a validated batch XML is still required before treating MZmine as a cross-validation layer.")
    if ready["msdial_available"]:
        notes.append("MS-DIAL console is available; method/project parameters or exported feature tables are required before evidence merging.")
    if not ready["sirius_validation_available_now"]:
        notes.append("SIRIUS cannot be cited as validation until login/license/terms preflight passes and summary files are written.")
    if not ready["peakview_manual_review_available"]:
        notes.append("PeakView/SCIEX OS/Analyst executable was not found automatically; vendor exports/screenshots can still be merged if supplied.")
    elif ready["analyst_com_control_available"] and not ready["peakview_executable_found"]:
        notes.append("Analyst 32-bit COM control is available, but PeakView.exe was not found; vendor evidence is not usable until raw WIFF opens and EIC/MS1/MS2 export or review artifacts are written.")
    elif ready["peakview_manual_review_available"]:
        notes.append("Vendor software was found. This is availability only, not identification evidence; cite it only after exports/screenshots/manual review tables are produced and merged.")
    return {"layers": ready, "notes": notes}


def main() -> int:
    parser = argparse.ArgumentParser(description="Preflight the LC-MS/MS analysis toolchain and write workflow readiness outputs.")
    parser.add_argument("--tools-dir")
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--sirius-exe")
    parser.add_argument("--mzml", type=Path)
    parser.add_argument("--mgf", type=Path)
    parser.add_argument("--feature-table", type=Path)
    parser.add_argument("--peakview-review", type=Path)
    parser.add_argument("--mzmine-console")
    parser.add_argument("--mzmine-batch", type=Path)
    parser.add_argument("--run-peakview-surrogate", action="store_true")
    parser.add_argument("--surrogate-max-features", type=int, default=100)
    args = parser.parse_args()

    tools_dir = Path(args.tools_dir) if args.tools_dir else None
    external = external_tool_report(tools_dir)
    sirius_path = args.sirius_exe
    if not sirius_path:
        sirius_rows = [row for row in external if row["name"] == "SIRIUS CLI" and row["paths"]]
        sirius_path = sirius_rows[0]["paths"][0] if sirius_rows else None

    report: dict[str, Any] = {
        "tools_dir": str(tools_dir) if tools_dir else "",
        "python_packages": package_report(),
        "external_tools": external,
        "sirius_preflight": sirius_preflight(sirius_path),
    }
    report["vendor_capabilities"] = analyst_vendor_capability_report(external)
    report["workflow_readiness"] = workflow_readiness(report)

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    report["external_tool_landing"] = external_tool_landing(report, args, out_dir)
    (out_dir / "analysis_toolchain_preflight.json").write_text(json.dumps(report, ensure_ascii=True, indent=2), encoding="utf-8")
    with (out_dir / "analysis_toolchain_preflight.md").open("w", encoding="utf-8") as handle:
        handle.write("# LC-MS/MS Toolchain Preflight\n\n")
        handle.write("## Ready Layers\n\n")
        for key, value in report["workflow_readiness"]["layers"].items():
            handle.write(f"- {key}: {'yes' if value else 'no'}\n")
        handle.write("\n## Notes\n\n")
        for note in report["workflow_readiness"]["notes"]:
            handle.write(f"- {note}\n")
        handle.write("\n## External Tools\n\n")
        for row in external:
            paths = "; ".join(row["paths"]) if row["paths"] else ""
            handle.write(f"- {row['name']}: {row['status']} {paths}\n")
        handle.write("\n## Python Packages\n\n")
        for row in report["python_packages"]:
            handle.write(f"- {row['name']}: {row['status']} {row['version']}\n")
    print(json.dumps(report["workflow_readiness"], ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
