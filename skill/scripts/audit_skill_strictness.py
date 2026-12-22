#!/usr/bin/env python
"""Audit LC-MS/MS skill files for vague execution-gate wording."""

from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path


DEFAULT_CRITICAL_FILES = {
    "SKILL.md",
    "analysis_execution_contract_v3.md",
    "lcmsms_workflow_v2.md",
    "feature_linkage_eic_hardening_protocol.md",
    "skill_quality_standards.md",
}

PHRASES = [
    "should",
    "may",
    "might",
    "usually",
    "prefer",
    "preferred",
    "recommended",
    "can be",
    "if available",
    "where available",
    "when available",
    "try to",
    "rough",
    "maybe",
    "possibly",
    "probably",
    "likely",
    "as needed",
    "reasonable",
    "generally",
    "manual review recommended",
]

ALLOWED_CONTEXT_PATTERNS = [
    re.compile(r"`usable_partial`|usable_partial"),
    re.compile(r"`not_used_optional`|not_used_optional"),
    re.compile(r"historical|legacy", re.I),
    re.compile(r"scientific uncertainty|identity wording", re.I),
    re.compile(r"can be wrong", re.I),
    re.compile(r"may be isomers|may be chromatographic isomers", re.I),
]

DISALLOWED_GATE_HINTS = [
    "gate",
    "required",
    "must",
    "main",
    "manuscript",
    "final",
    "paper",
    "promote",
    "promotion",
    "evidence",
    "complete",
    "workflow",
    "report",
    "count",
    "claim",
    "proof",
    "used",
]


def classify(path: Path, rel: str, line: str, phrase: str) -> tuple[str, str]:
    lowered = line.lower()
    if any(p.search(line) for p in ALLOWED_CONTEXT_PATTERNS):
        return "allowed_context", "Phrase is used as a status, historical note, or scientific uncertainty."

    critical = path.name in DEFAULT_CRITICAL_FILES or rel == "SKILL.md"
    gate_like = critical and any(hint in lowered for hint in DISALLOWED_GATE_HINTS)
    if gate_like:
        return "disallowed", "Rewrite as a hard gate with required artifact, status, and reporting consequence."

    return "review", "Check whether this is explanatory text or an execution gate."


def scan_file(path: Path, root: Path) -> list[dict[str, str]]:
    rel = path.relative_to(root).as_posix()
    rows: list[dict[str, str]] = []
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        text = path.read_text(encoding="utf-8-sig", errors="replace")

    pattern = re.compile(r"\b(" + "|".join(re.escape(p) for p in PHRASES) + r")\b", re.I)
    for line_no, line in enumerate(text.splitlines(), start=1):
        for match in pattern.finditer(line):
            phrase = match.group(1)
            status, recommendation = classify(path, rel, line, phrase)
            rows.append(
                {
                    "file": rel,
                    "line": str(line_no),
                    "phrase": phrase,
                    "status": status,
                    "recommendation": recommendation,
                    "text": line.strip(),
                }
            )
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit skill wording strictness.")
    parser.add_argument("--skill-dir", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument(
        "--include-scripts",
        action="store_true",
        help="Also scan Python scripts. Default scans SKILL.md and references/*.md only.",
    )
    args = parser.parse_args()

    root = args.skill_dir
    files = [root / "SKILL.md"]
    files.extend(sorted((root / "references").glob("*.md")))
    if args.include_scripts:
        files.extend(sorted((root / "scripts").glob("*.py")))

    rows: list[dict[str, str]] = []
    for path in files:
        if path.exists():
            rows.extend(scan_file(path, root))

    args.out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = args.out_dir / "skill_strictness_audit.csv"
    fieldnames = ["file", "line", "phrase", "status", "recommendation", "text"]
    with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    counts: dict[str, int] = {}
    critical_disallowed = 0
    for row in rows:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
        if row["status"] == "disallowed" and (
            row["file"] == "SKILL.md"
            or row["file"].split("/")[-1] in DEFAULT_CRITICAL_FILES
        ):
            critical_disallowed += 1

    summary = {
        "files_scanned": len(files),
        "findings": len(rows),
        "status_counts": counts,
        "critical_disallowed": critical_disallowed,
        "strictness_pass": critical_disallowed == 0,
        "audit_csv": str(csv_path),
    }
    (args.out_dir / "skill_strictness_summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0 if critical_disallowed == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
