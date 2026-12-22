#!/usr/bin/env python3
"""Audit skill scripts for compile, CLI startup, and workflow wiring status."""

from __future__ import annotations

import argparse
import csv
import py_compile
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return ""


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


def smoke_script(path: Path, timeout: int) -> dict[str, Any]:
    row: dict[str, Any] = {
        "script": path.name,
        "path": str(path),
        "compile_status": "",
        "help_status": "",
        "help_exit_code": "",
        "elapsed_sec": "",
        "startup_classification": "",
        "note": "",
    }
    try:
        py_compile.compile(str(path), doraise=True)
        row["compile_status"] = "pass"
    except Exception as exc:
        row["compile_status"] = "fail"
        row["startup_classification"] = "broken_compile"
        row["note"] = repr(exc)[:500]
        return row

    start = time.time()
    try:
        completed = subprocess.run(
            [sys.executable, str(path), "--help"],
            text=True,
            capture_output=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        row["elapsed_sec"] = f"{timeout}+"
        row["help_status"] = "timeout"
        row["startup_classification"] = "cli_help_timeout"
        row["note"] = f"script did not return from --help within {timeout} seconds"
        return row
    except Exception as exc:
        row["help_status"] = "error"
        row["startup_classification"] = "cli_help_exception"
        row["note"] = repr(exc)[:500]
        return row

    row["elapsed_sec"] = f"{time.time() - start:.2f}"
    row["help_exit_code"] = completed.returncode
    combined = (completed.stdout + "\n" + completed.stderr).lower()
    if completed.returncode == 0 and ("usage:" in combined or "options:" in combined):
        row["help_status"] = "pass"
        row["startup_classification"] = "cli_help_ok"
    elif completed.returncode == 0:
        row["help_status"] = "pass"
        row["startup_classification"] = "module_or_no_argparse_help_ok"
    else:
        row["help_status"] = "fail"
        row["startup_classification"] = "cli_help_failed"
        row["note"] = (completed.stderr or completed.stdout).replace("\r", " ").replace("\n", " ")[:500]
    return row


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit all Python scripts inside an LC-MS/MS skill.")
    parser.add_argument("--skill-dir", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--timeout-sec", type=int, default=15)
    args = parser.parse_args()

    scripts_dir = args.skill_dir / "scripts"
    py_files = sorted(path for path in scripts_dir.glob("*.py") if path.is_file())
    run_final = scripts_dir / "run_final_lcmsms_pipeline.py"
    run_text = read_text(run_final)
    doc_files = [args.skill_dir / "SKILL.md"] + list((args.skill_dir / "references").glob("*.md"))
    doc_text = "\n".join(read_text(path) for path in doc_files if path.exists())
    script_texts = {path.name: read_text(path) for path in py_files}

    rows: list[dict[str, Any]] = []
    for path in py_files:
        row = smoke_script(path, args.timeout_sec)
        name = path.name
        stem = path.stem
        used_by_run_final = name in run_text and name != "run_final_lcmsms_pipeline.py"
        referenced_by_docs = name in doc_text or stem in doc_text
        referenced_by_other_scripts = sorted(
            other for other, text in script_texts.items() if other != name and (name in text or stem in text)
        )
        if name == "run_final_lcmsms_pipeline.py":
            usage_category = "canonical_orchestrator"
        elif used_by_run_final:
            usage_category = "canonical_pipeline_step"
        elif referenced_by_docs or referenced_by_other_scripts:
            usage_category = "route_specific_or_optional_referenced"
        else:
            usage_category = "orphan_candidate_review"

        row.update(
            {
                "used_by_run_final": int(used_by_run_final),
                "referenced_by_docs": int(referenced_by_docs),
                "referenced_by_other_scripts_count": len(referenced_by_other_scripts),
                "referenced_by_other_scripts": ";".join(referenced_by_other_scripts[:10]),
                "usage_category": usage_category,
            }
        )
        rows.append(row)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    audit_csv = args.out_dir / "script_compile_help_usage_audit.csv"
    write_csv(audit_csv, rows)
    summary = {
        "script_count": len(rows),
        "compile_fail_count": sum(1 for row in rows if row["compile_status"] != "pass"),
        "help_fail_or_timeout_count": sum(1 for row in rows if row["help_status"] != "pass"),
        "startup_classification_counts": dict(Counter(str(row["startup_classification"]) for row in rows)),
        "usage_category_counts": dict(Counter(str(row["usage_category"]) for row in rows)),
        "orphan_candidate_scripts": [
            row["script"] for row in rows if row["usage_category"] == "orphan_candidate_review"
        ],
        "audit_csv": str(audit_csv),
    }
    (args.out_dir / "script_audit_summary.json").write_text(
        __import__("json").dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(__import__("json").dumps(summary, ensure_ascii=False, indent=2))
    if summary["compile_fail_count"] or summary["help_fail_or_timeout_count"]:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
