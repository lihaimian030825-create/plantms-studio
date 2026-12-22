import argparse
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from ms_data_validation import checked_mzml, mgf_inventory, validate_pair, source_fingerprints

_validated = {}


def run_command(command, log_path: Path, timeout_minutes: int) -> dict:
    started = datetime.now(timezone.utc).isoformat()
    result = {
        "command": command,
        "started_utc": started,
        "log": str(log_path),
        "returncode": None,
        "status": "not_run",
    }
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("w", encoding="utf-8") as log:
        log.write("$ " + " ".join(str(part) for part in command) + "\n\n")
        try:
            proc = subprocess.run(
                command,
                stdout=log,
                stderr=subprocess.STDOUT,
                text=True,
                timeout=timeout_minutes * 60,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
            result["returncode"] = proc.returncode
            result["status"] = "ok" if proc.returncode == 0 else "failed"
        except subprocess.TimeoutExpired:
            result["status"] = "timeout"
            result["returncode"] = -1
            log.write(f"\nTIMEOUT after {timeout_minutes} minutes\n")
    result["finished_utc"] = datetime.now(timezone.utc).isoformat()
    return result


def validate_output(path: Path, output_kind: str) -> dict:
    result = {
        "output_path": str(path),
        "output_exists": path.exists(),
        "output_size_bytes": path.stat().st_size if path.exists() else 0,
        "output_valid": False,
        "output_validation_detail": "missing",
    }
    if not path.exists() or path.stat().st_size == 0:
        return result
    try:
        if output_kind == "mzML":
            inventory = checked_mzml(path)
            _validated[str(path.resolve())] = inventory
            result["output_valid"] = True
            result["output_validation_detail"] = "full_centroid_array_inventory_verified"
            result['spectrum_counts'] = inventory['counts']
        elif output_kind == "MGF":
            inventory = mgf_inventory(path)
            _validated[str(path.resolve())] = inventory
            result["output_valid"] = True
            result["output_validation_detail"] = f"complete_ions_blocks={len(inventory)}"
        else:
            result["output_valid"] = True
            result["output_validation_detail"] = "non_empty_output"
    except Exception as exc:
        result["output_validation_detail"] = f"validation_error:{exc}"
    return result


def reconcile_step_status(step: dict, expected_output: Path | None, output_kind: str | None) -> dict:
    if expected_output and output_kind:
        step.update(validate_output(expected_output, output_kind))
        if step.get("returncode") != 0 or not step.get("output_valid"):
            step['status'] = 'failed'
    return step


def check_companion_files(raw: Path) -> list[str]:
    warnings = []
    if raw.suffix.lower() == ".wiff":
        scan = raw.with_suffix(raw.suffix + ".scan")
        alt_scan = raw.with_suffix(".wiff.scan")
        if not scan.exists() and not alt_scan.exists():
            warnings.append("WIFF companion .wiff.scan file not found beside raw file")
    return warnings


def build_msconvert_command(msconvert: Path, raw: Path, out_dir: Path, outfile: str, fmt: str, ms2_only: bool) -> list[str]:
    command = [
        str(msconvert),
        str(raw),
        f"--{fmt}",
        "--filter",
        "peakPicking vendor msLevel=1-",
    ]
    if ms2_only:
        command.extend(["--filter", "msLevel 2"])
    command.extend(["-o", str(out_dir), "--outfile", outfile])
    return command


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Convert vendor LC-MS/MS raw files into mzML + MS2 MGF, preserving logs and a manifest."
    )
    parser.add_argument("--raw", required=True, help="Raw file path, e.g. sample.wiff")
    parser.add_argument("--out-dir", required=True, help="Output analysis directory")
    parser.add_argument("--tools-dir", default="tools", help="Directory containing msconvert.exe and msaccess.exe")
    parser.add_argument("--msconvert-exe", help="Explicit ProteoWizard msconvert.exe path")
    parser.add_argument("--timeout-minutes", type=int, default=120)
    parser.add_argument("--dry-run", action="store_true", help="Write commands and manifest without running conversion")
    parser.add_argument('--allow-partial-conversion', action='store_true',
                        help='Explicitly exclude audited invalid WIFF cycles; never claim full acquisition coverage')
    args = parser.parse_args()

    raw = Path(args.raw).resolve()
    out_root = Path(args.out_dir).resolve()
    tools_dir = Path(args.tools_dir).resolve()
    msconvert = Path(args.msconvert_exe).resolve() if args.msconvert_exe else tools_dir / "msconvert.exe"
    if args.msconvert_exe:
        tools_dir = msconvert.parent
    msaccess = tools_dir / "msaccess.exe"
    runtime_dependencies = [
        tools_dir / "timsdata.dll",
        tools_dir / "pwiz_bindings_cli.dll",
        tools_dir / "SCIEX.Apis.Data.v1.dll",
        tools_dir / "Sciex.Wiff.dll",
        tools_dir / "vcruntime140.dll",
    ]

    mzml_dir = out_root / "mzml"
    mgf_dir = out_root / "mgf"
    qa_dir = out_root / "raw_qa"
    log_dir = out_root / "conversion_logs"
    for directory in (mzml_dir, mgf_dir, qa_dir, log_dir):
        directory.mkdir(parents=True, exist_ok=True)

    if not raw.exists():
        raise FileNotFoundError(f"Raw file not found: {raw}")
    missing_runtime = [path for path in runtime_dependencies if not path.exists()]
    if not msconvert.exists() and not args.dry_run:
        blocked = {
            "status": "blocked_missing_proteowizard",
            "raw_file": str(raw),
            "tool_availability": {"msconvert": str(msconvert), "msconvert_exists": False},
            "required_action": "Install ProteoWizard or provide mzML and MGF converted from this WIFF file.",
            "official_download": "https://proteowizard.sourceforge.io/download.html",
            "outputs": {},
            "steps": [],
        }
        (out_root / "conversion_manifest.json").write_text(
            json.dumps(blocked, indent=2, ensure_ascii=True), encoding="utf-8"
        )
        print(json.dumps(blocked, indent=2, ensure_ascii=True))
        raise SystemExit(2)
    if msconvert.exists() and missing_runtime and not args.dry_run:
        blocked = {
            "status": "blocked_incomplete_proteowizard_runtime",
            "raw_file": str(raw),
            "tool_availability": {
                "msconvert": str(msconvert),
                "msconvert_exists": True,
                "runtime_dependencies_missing": [str(path) for path in missing_runtime],
            },
            "required_action": "Repair or reinstall the complete matching ProteoWizard distribution.",
            "outputs": {},
            "steps": [],
        }
        (out_root / "conversion_manifest.json").write_text(
            json.dumps(blocked, indent=2, ensure_ascii=True), encoding="utf-8"
        )
        print(json.dumps(blocked, indent=2, ensure_ascii=True))
        raise SystemExit(2)

    if args.allow_partial_conversion:
        if args.dry_run:
            parser.error('Partial conversion requires a full scan audit; dry-run cannot approve exclusions')
        from partial_ms_conversion import run_partial_conversion
        try:
            result = run_partial_conversion(msconvert, raw, out_root, args.timeout_minutes, run_command)
            print(json.dumps(result, ensure_ascii=True, indent=2))
        except Exception as exc:
            print(f'Partial conversion blocked: {exc}')
            raise SystemExit(1)
        return

    stem = raw.stem
    mzml_out = f"{stem}.mzML"
    mgf_out = f"{stem}_ms2.mgf"

    commands = []
    if msaccess.exists():
        commands.append(
            {
                "name": "raw_summary",
                "command": [
                    str(msaccess),
                    str(raw),
                    "-o",
                    str(qa_dir),
                    "-x",
                    "run_summary delimiter=tab",
                ],
                "log": str(log_dir / "msaccess_run_summary.log"),
            }
        )
    commands.append(
        {
            "name": "mzml_all_ms_levels",
            "command": build_msconvert_command(msconvert, raw, mzml_dir, mzml_out, "mzML", ms2_only=False),
            "log": str(log_dir / "msconvert_mzml.log"),
            "expected_output": str(mzml_dir / mzml_out),
            "output_kind": "mzML",
        }
    )
    commands.append(
        {
            "name": "mgf_ms2_only",
            "command": build_msconvert_command(msconvert, raw, mgf_dir, mgf_out, "mgf", ms2_only=True),
            "log": str(log_dir / "msconvert_mgf_ms2.log"),
            "expected_output": str(mgf_dir / mgf_out),
            "output_kind": "MGF",
        }
    )

    manifest = {
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "raw_file": str(raw),
        "warnings": check_companion_files(raw),
        "tool_availability": {
            "msconvert": str(msconvert),
            "msconvert_exists": msconvert.exists(),
            "msaccess": str(msaccess),
            "msaccess_exists": msaccess.exists(),
            "runtime_dependencies": [str(path) for path in runtime_dependencies],
            "runtime_dependencies_complete": not missing_runtime,
            "runtime_dependencies_missing": [str(path) for path in missing_runtime],
            "status": "complete" if msconvert.exists() else "blocked_method_or_license",
        },
        "outputs": {
            "mzml": str(mzml_dir / mzml_out),
            "mgf_ms2": str(mgf_dir / mgf_out),
            "raw_qa_dir": str(qa_dir),
            "conversion_logs": str(log_dir),
        },
        "dry_run": args.dry_run,
        "steps": [],
    }

    if args.dry_run:
        for item in commands:
            copied = dict(item)
            copied["status"] = "dry_run"
            manifest["steps"].append(copied)
    else:
        before = source_fingerprints(raw)
        for item in commands:
            step = dict(item)
            step.update(run_command(item["command"], Path(item["log"]), args.timeout_minutes))
            expected = Path(item["expected_output"]) if item.get("expected_output") else None
            step = reconcile_step_status(step, expected, item.get("output_kind"))
            manifest["steps"].append(step)

        after = source_fingerprints(raw)
        manifest['source_hashes'] = before
        if before != after:
            manifest['steps'].append({'name':'source_integrity','status':'failed','reason':'source_changed_during_conversion'})
        if not any(s.get('status') != 'ok' for s in manifest['steps'] if s.get('output_kind')):
            try:
                manifest['conversion_validation'] = validate_pair(
                    mzml_dir / mzml_out, mgf_dir / mgf_out,
                    inventory=_validated.get(str((mzml_dir / mzml_out).resolve())),
                    mgf_rows=_validated.get(str((mgf_dir / mgf_out).resolve())))
            except Exception as exc:
                manifest['steps'].append({'name':'paired_output_integrity','status':'failed','reason':str(exc)})

    manifest_path = out_root / "conversion_manifest.json"
    manifest_json = json.dumps(manifest, indent=2, ensure_ascii=True)
    manifest_path.write_text(manifest_json, encoding="utf-8")
    print(manifest_json)

    failed = [
        step
        for step in manifest["steps"]
        if step.get("status") not in {"ok", "ok_with_warning_output_valid", "dry_run"}
    ]
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
