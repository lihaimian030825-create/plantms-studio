from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import json
import math
import struct
import sys
import time
from dataclasses import asdict
from pathlib import Path


APP_DIR = Path(__file__).resolve().parents[1]
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from plantms_agent.agent_core import PlantMSAgent  # noqa: E402
from plantms_agent.ai_agent import (  # noqa: E402
    AgentAction,
    PlantMSAiAgent,
    execute_agent_action,
    planner_status,
    public_agent_error,
)
from plantms_agent.config import AppConfig  # noqa: E402


SYNTHETIC_FEATURES = (
    {
        "feature_id": "SYN_F001",
        "name": "quercetin rutinoside isomer",
        "mz": 609.146,
        "rt": 2.0,
        "fragments": ((301.035, 1200.0), (300.027, 850.0), (271.061, 500.0), (179.035, 220.0), (151.003, 180.0)),
    },
    {
        "feature_id": "SYN_F002",
        "name": "caffeoylquinic acid isomer",
        "mz": 353.087,
        "rt": 3.0,
        "fragments": ((191.055, 1500.0), (179.035, 700.0), (173.045, 500.0), (135.045, 220.0)),
    },
    {
        "feature_id": "SYN_F003",
        "name": "naringenin glycoside isomer",
        "mz": 579.171,
        "rt": 4.0,
        "fragments": ((271.061, 1400.0), (151.003, 750.0), (119.050, 520.0), (459.129, 250.0)),
    },
)


def _encode(values: list[float]) -> str:
    raw = struct.pack("<" + "d" * len(values), *values)
    return base64.b64encode(raw).decode("ascii")


def _binary_array(kind: str, values: list[float]) -> str:
    accession = "MS:1000514" if kind == "m/z array" else "MS:1000515"
    payload = _encode(values)
    return (
        f'<binaryDataArray encodedLength="{len(payload)}">'
        f'<cvParam accession="{accession}" name="{kind}"/>'
        '<cvParam accession="MS:1000523" name="64-bit float"/>'
        '<cvParam accession="MS:1000576" name="no compression"/>'
        f'<binary>{payload}</binary>'
        '</binaryDataArray>'
    )


def _spectrum(index: int, spectrum_id: str, ms_level: int, rt: float, peaks: list[tuple[float, float]], precursor: float | None = None) -> str:
    mz_values = [mz for mz, _intensity in peaks]
    intensity_values = [intensity for _mz, intensity in peaks]
    tic = sum(intensity_values)
    base_peak = max(intensity_values, default=0.0)
    precursor_xml = ""
    if precursor is not None:
        precursor_xml = (
            '<precursorList count="1"><precursor><selectedIonList count="1"><selectedIon>'
            f'<cvParam accession="MS:1000744" name="selected ion m/z" value="{precursor:.6f}"/>'
            '</selectedIon></selectedIonList></precursor></precursorList>'
        )
    return (
        f'<spectrum index="{index}" id="{spectrum_id}" defaultArrayLength="{len(peaks)}">'
        f'<cvParam accession="MS:1000511" name="ms level" value="{ms_level}"/>'
        '<cvParam accession="MS:1000129" name="negative scan"/>'
        '<scanList count="1"><scan>'
        f'<cvParam accession="MS:1000016" name="scan start time" value="{rt:.5f}" unitName="minute" unitAccession="UO:0000031"/>'
        '</scan></scanList>'
        f'{precursor_xml}'
        f'<cvParam accession="MS:1000285" name="total ion current" value="{tic:.4f}"/>'
        f'<cvParam accession="MS:1000505" name="base peak intensity" value="{base_peak:.4f}"/>'
        '<binaryDataArrayList count="2">'
        f'{_binary_array("m/z array", mz_values)}'
        f'{_binary_array("intensity array", intensity_values)}'
        '</binaryDataArrayList>'
        '</spectrum>'
    )


def _write_indexed_mzml(path: Path, stem: str, spectra: list[tuple[str, str]]) -> None:
    prefix = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<indexedmzML xmlns="http://psi.hupo.org/ms/mzml">'
        f'<mzML xmlns="http://psi.hupo.org/ms/mzml" id="{stem}" version="1.1.0">'
        '<cvList count="2">'
        '<cv id="MS" fullName="Proteomics Standards Initiative Mass Spectrometry Ontology" version="4.1.232" URI="https://raw.githubusercontent.com/HUPO-PSI/psi-ms-CV/master/psi-ms.obo"/>'
        '<cv id="UO" fullName="Unit Ontology" version="2026-01-16" URI="https://raw.githubusercontent.com/bio-ontology-research-group/unit-ontology/master/uo.obo"/>'
        '</cvList>'
        '<fileDescription><fileContent>'
        '<cvParam accession="MS:1000579" name="MS1 spectrum"/>'
        '<cvParam accession="MS:1000580" name="MSn spectrum"/>'
        '</fileContent></fileDescription>'
        '<softwareList count="1"><software id="PlantMSSynthetic" version="1">'
        '<cvParam accession="MS:1000799" name="custom unreleased software tool"/>'
        '</software></softwareList>'
        '<instrumentConfigurationList count="1"><instrumentConfiguration id="IC1">'
        '<componentList count="3">'
        '<source order="1"><cvParam accession="MS:1000073" name="electrospray ionization"/></source>'
        '<analyzer order="2"><cvParam accession="MS:1000081" name="quadrupole"/></analyzer>'
        '<detector order="3"><cvParam accession="MS:1000253" name="electron multiplier"/></detector>'
        '</componentList></instrumentConfiguration></instrumentConfigurationList>'
        '<dataProcessingList count="1"><dataProcessing id="DP1">'
        '<processingMethod order="1" softwareRef="PlantMSSynthetic">'
        '<cvParam accession="MS:1000544" name="Conversion to mzML"/>'
        '</processingMethod></dataProcessing></dataProcessingList>'
        f'<run id="{stem}" defaultInstrumentConfigurationRef="IC1">'
        f'<spectrumList count="{len(spectra)}" defaultDataProcessingRef="DP1">'
    ).encode("utf-8")
    content = bytearray(prefix)
    offsets: list[tuple[str, int]] = []
    for spectrum_id, spectrum_xml in spectra:
        offsets.append((spectrum_id, len(content)))
        content.extend(spectrum_xml.encode("utf-8"))
    content.extend(b'</spectrumList></run></mzML>')
    index_offset = len(content)
    index_xml = '<indexList count="1"><index name="spectrum">' + "".join(
        f'<offset idRef="{spectrum_id}">{offset}</offset>' for spectrum_id, offset in offsets
    ) + '</index></indexList>'
    content.extend(index_xml.encode("utf-8"))
    content.extend(f'<indexListOffset>{index_offset}</indexListOffset>'.encode("utf-8"))
    checksum = hashlib.sha1(content).hexdigest()
    content.extend(f'<fileChecksum>{checksum}</fileChecksum></indexedmzML>\n'.encode("utf-8"))
    path.write_bytes(bytes(content))


def write_synthetic_inputs(root: Path) -> dict[str, Path]:
    input_dir = root / "inputs"
    analysis_dir = root / "analysis"
    input_dir.mkdir(parents=True, exist_ok=True)
    analysis_dir.mkdir(parents=True, exist_ok=True)
    stem = "citron_peel_nonflower_NEG_SYN001"
    raw = input_dir / f"{stem}.wiff"
    scan = input_dir / f"{stem}.wiff.scan"
    raw.write_bytes((b"PLANTMS_SYNTHETIC_WIFF_NOT_VENDOR_DATA\n" * 160))
    scan.write_bytes((b"PLANTMS_SYNTHETIC_SCAN_COMPANION\n" * 160))

    spectra: list[tuple[str, str]] = []
    index = 0
    ms2_scan = 1000
    for step in range(81):
        rt = 0.5 + step * 0.05
        peaks: list[tuple[float, float]] = [(200.0, 100.0), (450.0, 75.0), (700.0, 40.0)]
        for feature in SYNTHETIC_FEATURES:
            height = 100_000.0 * math.exp(-0.5 * ((rt - float(feature["rt"])) / 0.10) ** 2)
            peaks.append((float(feature["mz"]), height + 5.0))
        spectrum_id = f"scan={index + 1}"
        spectra.append((spectrum_id, _spectrum(index, spectrum_id, 1, rt, sorted(peaks))))
        index += 1
        for feature in SYNTHETIC_FEATURES:
            if abs(rt - float(feature["rt"])) < 1e-8:
                spectrum_id = f"scan={ms2_scan}"
                spectra.append(
                    (
                        spectrum_id,
                        _spectrum(
                        index,
                        spectrum_id,
                        2,
                        rt,
                        list(feature["fragments"]),
                        float(feature["mz"]),
                        ),
                    )
                )
                index += 1
                ms2_scan += 1

    mzml = input_dir / f"{stem}.mzML"
    _write_indexed_mzml(mzml, stem, spectra)

    mgf = input_dir / f"{stem}.mgf"
    mgf_lines: list[str] = []
    for idx, feature in enumerate(SYNTHETIC_FEATURES, start=1):
        mgf_lines.extend(
            [
                "BEGIN IONS",
                f"TITLE={feature['feature_id']}",
                f"SCANS={1000 + idx - 1}",
                f"FEATURE_ID={feature['feature_id']}",
                f"PEPMASS={feature['mz']:.6f}",
                f"RTINSECONDS={float(feature['rt']) * 60:.2f}",
                "ION=[M-H]-",
                "CHARGE=-1",
                *[f"{mz:.6f} {intensity:.1f}" for mz, intensity in feature["fragments"]],
                "END IONS",
                "",
            ]
        )
    mgf_lines.extend(["# synthetic padding " + str(i).zfill(4) + " x" * 40 for i in range(30)])
    mgf.write_text("\n".join(mgf_lines) + "\n", encoding="utf-8")

    mdmsp = input_dir / f"{stem}.mdmsp"
    msp_lines: list[str] = []
    for idx, feature in enumerate(SYNTHETIC_FEATURES, start=1):
        msp_lines.extend(
            [
                f"NAME: {feature['name']}",
                f"PRECURSORMZ: {feature['mz']:.6f}",
                "PRECURSORTYPE: [M-H]-",
                "IONMODE: Negative",
                f"RETENTIONTIME: {feature['rt']:.4f}",
                f"COMMENT: PEAKID={feature['feature_id']}|PEAKHEIGHT=100000|PEAKAREA=25000|MS1SCAN={idx}|MS2SCAN={1000 + idx - 1}",
                f"Num Peaks: {len(feature['fragments'])}",
                *[f"{mz:.6f} {intensity:.1f}" for mz, intensity in feature["fragments"]],
                "",
            ]
        )
    mdmsp.write_text("\n".join(msp_lines) + "\n", encoding="utf-8")

    feature_table = input_dir / "synthetic_raw_feature_universe.csv"
    fields = [
        "peak_id",
        "feature_id",
        "rt_min",
        "rt_start_min",
        "rt_end_min",
        "precursor_mz",
        "mz",
        "height",
        "area",
        "adduct",
        "ion_mode",
        "top_ms2_fragments",
    ]
    with feature_table.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for feature in SYNTHETIC_FEATURES:
            writer.writerow(
                {
                    "peak_id": feature["feature_id"],
                    "feature_id": feature["feature_id"],
                    "rt_min": f"{feature['rt']:.4f}",
                    "rt_start_min": f"{float(feature['rt']) - 0.20:.4f}",
                    "rt_end_min": f"{float(feature['rt']) + 0.20:.4f}",
                    "precursor_mz": f"{feature['mz']:.6f}",
                    "mz": f"{feature['mz']:.6f}",
                    "height": "100000",
                    "area": "25000",
                    "adduct": "[M-H]-",
                    "ion_mode": "Negative",
                    "top_ms2_fragments": ";".join(f"{mz:.6f}:{intensity:.1f}" for mz, intensity in feature["fragments"]),
                }
            )

    manual_targets = input_dir / "synthetic_manual_targets.csv"
    with manual_targets.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["compound_name", "target_mz", "rt_min", "diagnostic_fragments"])
        writer.writeheader()
        writer.writerows(
            [
                {"compound_name": "rutin synthetic audit target", "target_mz": "609.146", "rt_min": "2.0", "diagnostic_fragments": "301;300;271"},
                {"compound_name": "chlorogenic acid synthetic audit target", "target_mz": "353.087", "rt_min": "3.0", "diagnostic_fragments": "191;179;173"},
                {"compound_name": "naringin synthetic audit target", "target_mz": "579.171", "rt_min": "4.0", "diagnostic_fragments": "271;151;119"},
                {"compound_name": "deliberately absent target", "target_mz": "595.166", "rt_min": "4.4", "diagnostic_fragments": "287;269;151"},
            ]
        )

    return {
        "raw": raw,
        "scan": scan,
        "mzml": mzml,
        "mgf": mgf,
        "mdmsp": mdmsp,
        "feature_table": feature_table,
        "manual_targets": manual_targets,
        "analysis_dir": analysis_dir,
    }


class SynchronousPlantMSAgent(PlantMSAgent):
    def create_run(self, payload: dict[str, object], background: bool = True):  # type: ignore[override]
        return super().create_run(payload, background=False)


def _read_json(path: Path) -> dict[str, object]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _file_summary(root: Path) -> dict[str, object]:
    files = [path for path in root.rglob("*") if path.is_file()]
    return {
        "file_count": len(files),
        "nonempty_file_count": sum(path.stat().st_size > 0 for path in files),
        "csv_count": sum(path.suffix.lower() == ".csv" for path in files),
        "json_count": sum(path.suffix.lower() == ".json" for path in files),
        "png_count": sum(path.suffix.lower() == ".png" for path in files),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run a synthetic PlantMS intake, AI Planner, and full deterministic pipeline.")
    parser.add_argument("--out-root", type=Path, default=Path("build") / "synthetic-e2e")
    parser.add_argument("--skip-openai", action="store_true")
    parser.add_argument("--use-openms-feature-detection", action="store_true")
    args = parser.parse_args()

    run_root = args.out_root / time.strftime("%Y%m%d_%H%M%S")
    inputs = write_synthetic_inputs(run_root)
    base = AppConfig.load()
    project_root = Path(__file__).resolve().parents[2]
    config = base.with_updates(
        skill_dir=project_root / "skill",
        run_root=run_root / "runs",
        config_path=run_root / "appdata" / "config.json",
        knowledge_base_dir=run_root / "appdata" / "knowledge_base",
        pubchem_cache_db=run_root / "appdata" / "pubchem_local_cache.sqlite",
        python_exe=Path(sys.executable),
    )
    config.save()
    payload = {
        "plant": "citron",
        "plant_part": "peel",
        "flower_state": "nonflower",
        "polarity": "NEG",
        "raw_file": str(inputs["raw"]),
        "raw_scan_file": str(inputs["scan"]),
        "analysis_dir": str(inputs["analysis_dir"]),
        "mzml": str(inputs["mzml"]),
        "mgf": str(inputs["mgf"]),
        "mdmsp": str(inputs["mdmsp"]),
        "raw_feature_universe": str(inputs["feature_table"]),
        "ms_feature_table": "" if args.use_openms_feature_detection else str(inputs["feature_table"]),
        "manual_targets": str(inputs["manual_targets"]),
        "run_mode": "intake_only",
        "discovery_scope": "ms_first",
    }

    controller = SynchronousPlantMSAgent(config)
    intake = controller.create_run(payload, background=False)
    intake_state = planner_status(config, intake.run_id)
    ai_result: dict[str, object] = {"attempted": not args.skip_openai, "status": "skipped"}
    proposal: AgentAction | None = None
    if not args.skip_openai:
        try:
            reply = PlantMSAiAgent(config).ask(
                "这是完全虚构的测试样品。请读取 Planner 状态，提出继续完整确定性分析的下一步动作。",
                intake.run_id,
            )
            proposal = reply.proposed_action
            ai_result = {
                "attempted": True,
                "status": "complete",
                "model": reply.model,
                "tools_used": list(reply.tools_used),
                "text": reply.text,
                "proposal": asdict(proposal) if proposal else None,
                "usage": reply.usage,
            }
        except Exception as exc:  # noqa: BLE001 - this report must preserve a bounded product failure.
            ai_result = {"attempted": True, "status": "failed", "error": public_agent_error(exc)}

    if proposal is None:
        allowed = list(intake_state.get("allowed_actions") or [])
        action = next((value for value in allowed if value.startswith("run_") and value != "run_intake_gate"), "")
        if not action:
            raise RuntimeError(f"Synthetic intake did not allow the next deterministic module: {allowed}")
        proposal = AgentAction(
            action=action,
            title="执行下一受控分析模块",
            reason="虚拟样品入口已经通过，按 Planner 当前模块继续确定性证据流程。",
            source_run_id=intake.run_id,
            target_run_mode="final_pipeline",
            planned_step=str(intake_state["current_stage"]),
            evidence_gap="; ".join(str(value) for value in intake_state.get("evidence_gaps") or []),
            target_scripts=tuple(str(value) for value in intake_state.get("target_scripts") or []),
            expected_artifacts=tuple(str(value) for value in intake_state.get("expected_artifacts") or []),
            stop_conditions=tuple(str(value) for value in intake_state.get("stop_conditions") or []),
        )
        ai_result["fallback"] = "deterministic_local_planner"

    action_result = execute_agent_action(config, proposal, controller=controller)
    final_record_path = config.run_root / action_result.run_id / "plantms_agent_run.json"
    final_record = _read_json(final_record_path)
    final_request = final_record.get("request") if isinstance(final_record.get("request"), dict) else {}
    final_analysis_dir = Path(str(final_request.get("analysis_dir") or inputs["analysis_dir"]))
    manifest_path = final_analysis_dir / "final_pipeline_v1" / "final_pipeline_manifest.json"
    manifest = _read_json(manifest_path)
    count_ladder_path = final_analysis_dir / "final_pipeline_v1" / "final_count_ladder.csv"
    count_rows: list[dict[str, str]] = []
    if count_ladder_path.exists():
        with count_ladder_path.open(encoding="utf-8-sig", newline="") as handle:
            count_rows = list(csv.DictReader(handle))
    final_manifest_status = str(manifest.get("status") or "")
    e2e_pass = (
        final_record.get("status") == "complete"
        and manifest_path.exists()
        and final_manifest_status.startswith("complete")
        and not (manifest.get("landing_blockers") or [])
        and not (manifest.get("postflight_blockers") or [])
    )

    report = {
        "schema_version": 1,
        "synthetic_only": True,
        "run_root": str(run_root),
        "input_files": {key: str(value) for key, value in inputs.items()},
        "intake_run_id": intake.run_id,
        "intake_status": intake.status,
        "planner_after_intake": intake_state,
        "ai_planner": ai_result,
        "confirmed_action": asdict(proposal),
        "final_run_id": action_result.run_id,
        "final_analysis_dir": str(final_analysis_dir),
        "final_run_status": final_record.get("status"),
        "final_run_message": final_record.get("message"),
        "final_run_blockers": final_record.get("blockers") or [],
        "final_manifest_exists": manifest_path.exists(),
        "final_manifest_status": final_manifest_status,
        "landing_blockers": manifest.get("landing_blockers") or [],
        "postflight_blockers": manifest.get("postflight_blockers") or [],
        "count_ladder_rows": count_rows,
        "analysis_file_summary": _file_summary(final_analysis_dir),
        "planner_after_final": planner_status(config, action_result.run_id),
        "authorization_audit_exists": action_result.audit_path.exists(),
        "e2e_pass": e2e_pass,
    }
    report_path = run_root / "synthetic_e2e_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"report": str(report_path), **report}, ensure_ascii=False, indent=2))
    return 0 if report["e2e_pass"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
