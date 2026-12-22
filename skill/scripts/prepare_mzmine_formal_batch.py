#!/usr/bin/env python
"""Prepare a reproducible MZmine batch from a validated template.

This script intentionally does not invent a MZmine workflow XML. A batch is
accepted only when a user or release supplies a validated template exported from
MZmine. The script selects a route-specific parameter profile, renders template
tokens, validates XML syntax, and writes the exact command needed for MZmine.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


DEFAULT_TEMPLATE = Path(__file__).resolve().parents[1] / "templates" / "feature_extraction_parameter_template.csv"


def read_json(path: Path | None) -> dict[str, Any]:
    if not path or not path.exists():
        return {}
    with path.open("r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def norm(value: Any) -> str:
    return str(value or "").strip().lower()


def route_value(route: dict[str, Any], names: list[str]) -> str:
    for name in names:
        value = route.get(name)
        if value not in (None, "", []):
            if isinstance(value, list):
                return str(value[0] if value else "").strip()
            return str(value).strip()
    return ""


def polarity_value(route: dict[str, Any], override: str = "") -> str:
    value = (override or route_value(route, ["polarity_from_raw", "polarity", "polarity_expected"])).upper()
    if "NEG" in value:
        return "NEG"
    if "POS" in value:
        return "POS"
    return "AUTO"


def matrix_candidates(route: dict[str, Any], override_part: str = "") -> list[str]:
    sample_matrix = norm(route_value(route, ["sample_matrix", "matrix", "fruit_or_matrix"]))
    tissue = norm(override_part or route_value(route, ["tissue_type", "plant_part"]))
    flower_state = norm(route_value(route, ["flower_state"]))
    candidates: list[str] = []
    if sample_matrix:
        candidates.append(sample_matrix)
    if tissue:
        candidates.append(tissue)
    if "flower" in tissue:
        candidates.append("flower")
    if "fruit" in tissue or "berry" in tissue:
        candidates.append("fruit")
    if "leaf" in tissue:
        candidates.append("leaf")
    if flower_state == "nonflower":
        candidates.append("nonflower_broad")
    candidates.append("unknown")
    return candidates


def score_profile(row: dict[str, str], route: dict[str, Any], polarity: str, plant_part: str) -> int:
    score = 0
    matrices = matrix_candidates(route, plant_part)
    tissue = norm(plant_part or route_value(route, ["tissue_type", "plant_part"]))
    flower_state = norm(route_value(route, ["flower_state"]))
    if norm(row.get("sample_matrix")) in matrices:
        score += 4
    if norm(row.get("tissue_type")) and tissue and norm(row.get("tissue_type")) == tissue:
        score += 3
    if norm(row.get("flower_state")) and flower_state and norm(row.get("flower_state")) == flower_state:
        score += 2
    row_polarity = str(row.get("polarity", "")).strip().upper()
    if row_polarity == polarity:
        score += 4
    elif row_polarity == "AUTO" or polarity == "AUTO":
        score += 1
    return score


def select_profile(route: dict[str, Any], profiles: list[dict[str, str]], polarity: str, plant_part: str) -> tuple[str, dict[str, str], int]:
    if not profiles:
        return "blocked_missing_profile_template", {}, 0
    if polarity == "AUTO":
        return "blocked_unknown_polarity", {}, 0
    scored = sorted(((score_profile(row, route, polarity, plant_part), row) for row in profiles), key=lambda item: item[0], reverse=True)
    best_score, best = scored[0]
    if best_score < 4 or norm(best.get("preferred_tool")) == "blocked_until_route_clear":
        return "blocked_no_route_matched_profile", {}, best_score
    return "selected", best, best_score


def token_map(profile: dict[str, str], args: argparse.Namespace, route: dict[str, Any], polarity: str) -> dict[str, str]:
    out_dir = args.out_dir.resolve()
    export_dir = out_dir / "mzmine4_official_batch_export"
    mapping = {
        "MZML": str(args.mzml.resolve()),
        "MZML_FILE": str(args.mzml.resolve()),
        "INPUT_LIST": str((out_dir / "mzmine_input_files.txt").resolve()),
        "OUTPUT_DIR": str(export_dir.resolve()),
        "EXPORT_DIR": str(export_dir.resolve()),
        "EXPORT_BASE": str((export_dir / args.export_basename).resolve()),
        "POLARITY": polarity,
        "PLANT": route_value(route, ["plant", "stable_plant_code", "plant_code"]),
        "PLANT_PART": args.plant_part or route_value(route, ["plant_part", "tissue_type"]),
    }
    for key, value in profile.items():
        mapping[key.upper()] = str(value)
    return mapping


def render_template(text: str, mapping: dict[str, str]) -> tuple[str, list[str]]:
    unresolved: set[str] = set()

    def repl(match: re.Match[str]) -> str:
        key = match.group(1).strip().upper()
        if key in mapping:
            return mapping[key]
        unresolved.add(key)
        return match.group(0)

    return re.sub(r"\{\{\s*([A-Za-z0-9_]+)\s*\}\}", repl, text), sorted(unresolved)


def validate_xml(path: Path) -> tuple[bool, str]:
    try:
        ET.parse(path)
        return True, ""
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mzml", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--route", type=Path, help="analysis_route.json")
    parser.add_argument("--profile-template", default=DEFAULT_TEMPLATE, type=Path)
    parser.add_argument("--batch-template", type=Path, help="Validated MZmine XML/mzbatch template with {{TOKENS}}.")
    parser.add_argument("--mzmine-console", type=Path, help="Optional MZmine console executable for command rendering.")
    parser.add_argument("--polarity", choices=["POS", "NEG", "AUTO"], default="AUTO")
    parser.add_argument("--plant-part", default="")
    parser.add_argument("--export-basename", default="mzmine_features")
    parser.add_argument("--threads", default="auto")
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    route = read_json(args.route)
    polarity = polarity_value(route, args.polarity)
    profiles = read_csv(args.profile_template)
    profile_status, profile, profile_score = select_profile(route, profiles, polarity, args.plant_part)

    input_list = args.out_dir / "mzmine_input_files.txt"
    input_list.write_text(str(args.mzml.resolve()) + "\n", encoding="utf-8")
    (args.out_dir / "mzmine_selected_parameter_profile.json").write_text(
        json.dumps({"status": profile_status, "score": profile_score, "profile": profile}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    rendered_batch = args.out_dir / "formal_mzmine_batch.xml"
    unresolved: list[str] = []
    xml_ok = False
    xml_error = ""
    if args.batch_template and args.batch_template.exists() and profile:
        text = args.batch_template.read_text(encoding="utf-8", errors="replace")
        rendered, unresolved = render_template(text, token_map(profile, args, route, polarity))
        rendered_batch.write_text(rendered, encoding="utf-8", newline="\n")
        xml_ok, xml_error = validate_xml(rendered_batch)

    status = "blocked_missing_validated_mzmine_batch_template"
    blockers: list[str] = []
    if profile_status != "selected":
        status = profile_status
        blockers.append(profile_status)
    elif not args.batch_template or not args.batch_template.exists():
        blockers.append("validated_mzmine_batch_template_required")
    elif unresolved:
        status = "blocked_unresolved_batch_tokens"
        blockers.extend([f"unresolved_token:{token}" for token in unresolved])
    elif not xml_ok:
        status = "blocked_rendered_batch_xml_invalid"
        blockers.append(xml_error)
    else:
        status = "ready_formal_mzmine_batch"

    command = []
    if status == "ready_formal_mzmine_batch":
        exe = str(args.mzmine_console.resolve()) if args.mzmine_console else "<mzmine_console>"
        command = [
            exe,
            "--batch",
            str(rendered_batch.resolve()),
            "--input",
            str(input_list.resolve()),
            "--output",
            str((args.out_dir / "mzmine4_official_batch_export").resolve()),
            "--threads",
            args.threads,
        ]

    manifest = {
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "status": status,
        "blockers": blockers,
        "mzml": str(args.mzml),
        "route": str(args.route) if args.route else "",
        "profile_template": str(args.profile_template),
        "selected_profile": profile,
        "selected_profile_score": profile_score,
        "batch_template": str(args.batch_template) if args.batch_template else "",
        "rendered_batch": str(rendered_batch) if rendered_batch.exists() else "",
        "rendered_batch_xml_valid": xml_ok,
        "rendered_batch_xml_error": xml_error,
        "unresolved_tokens": unresolved,
        "input_list": str(input_list),
        "command": command,
        "evidence_rule": "MZmine counts only after this rendered batch is run and a non-empty feature table is exported and linked to MS2.",
    }
    (args.out_dir / "formal_mzmine_batch_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    with (args.out_dir / "formal_mzmine_batch_manifest.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["status", "blockers", "rendered_batch", "input_list", "command"])
        writer.writeheader()
        writer.writerow(
            {
                "status": status,
                "blockers": ";".join(blockers),
                "rendered_batch": manifest["rendered_batch"],
                "input_list": str(input_list),
                "command": " ".join(command),
            }
        )
    print(json.dumps({"status": status, "blockers": blockers, "rendered_batch": manifest["rendered_batch"]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
