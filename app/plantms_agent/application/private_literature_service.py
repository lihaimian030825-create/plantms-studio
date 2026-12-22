from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from typing import Any

from ..config import AppConfig
from ..domain.run_record import RunRecord


class PrivateLiteratureLibraryService:
    """Attach DOI-linked private literature evidence with reproducible provenance."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config

    def attach(self, record: RunRecord, command: list[str], pipeline_out_dir: Path) -> dict[str, Any]:
        library_dir = self.config.knowledge_base_dir / "private_literature_ms_library"
        evidence_path = library_dir / "private_literature_ms_evidence.csv"
        scanner_manifest_path = library_dir / "literature_sidecar_manifest.json"
        scanner_manifest: dict[str, Any] = {}
        if scanner_manifest_path.is_file():
            try:
                scanner_manifest = json.loads(scanner_manifest_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                scanner_manifest = {}
        payload: dict[str, Any] = {
            "schema_version": 1,
            "status": "not_used_optional_private_literature_library_missing",
            "used_by_pipeline": False,
            "source_evidence": str(evidence_path),
            "source_manifest": str(scanner_manifest_path),
            "source_rows": 0,
            "distinct_dois": 0,
            "source_sha256": "",
            "scanner_model": str(scanner_manifest.get("ai_model") or ""),
            "scanner_model_status": str(scanner_manifest.get("ai_model_status") or ""),
            "expected_union_manifest": str(pipeline_out_dir / "04a1a_literature_ms_evidence_union" / "literature_ms_evidence_union_manifest.json"),
            "expected_feature_match_summary": str(pipeline_out_dir / "04a1b_feature_literature_ms_match" / "feature_literature_ms_match_summary.json"),
            "identity_use": "feature_linked_literature_support_not_confirmation",
        }
        if evidence_path.is_file() and evidence_path.stat().st_size > 0:
            with evidence_path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
                rows = list(csv.DictReader(handle))
            digest = hashlib.sha256()
            with evidence_path.open("rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(chunk)
            dois = {
                str(row.get("source_doi") or row.get("doi") or "").strip().lower()
                for row in rows if str(row.get("source_doi") or row.get("doi") or "").strip()
            }
            payload.update({
                "status": "complete_private_literature_library_attached",
                "used_by_pipeline": True,
                "source_rows": len(rows),
                "distinct_dois": len(dois),
                "source_sha256": digest.hexdigest(),
            })
            command.extend(["--private-literature-ms-evidence", str(evidence_path)])
            record.artifacts["private_literature_ms_evidence"] = str(evidence_path)
            if scanner_manifest_path.is_file():
                record.artifacts["literature_sidecar_manifest"] = str(scanner_manifest_path)
        integration_path = Path(record.request.analysis_dir) / "private_literature_integration.json"
        integration_path.parent.mkdir(parents=True, exist_ok=True)
        integration_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        record.artifacts["private_literature_integration"] = str(integration_path)
        return payload

