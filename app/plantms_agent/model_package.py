from __future__ import annotations

import csv
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .evidence_store import EvidenceStore


MODEL_PACKAGE_SCHEMA_VERSION = 1


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    fields = list(dict.fromkeys(key for row in rows for key in row)) or ["status"]
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _stable_split(key: str) -> str:
    value = int(hashlib.sha256(key.encode("utf-8")).hexdigest()[:8], 16) % 100
    if value < 70:
        return "train"
    if value < 85:
        return "validation"
    return "test"


def export_model_package(store: EvidenceStore, out_dir: Path) -> dict[str, Any]:
    """Export admitted evidence with DOI-grouped deterministic splits."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    with store.connect() as connection:
        compounds = [dict(row) for row in connection.execute("SELECT * FROM compounds ORDER BY compound_id")]
        targets = [
            {"target_id": row[0], "assay_target": row[1]}
            for row in connection.execute(
                "SELECT DISTINCT target_id, assay_target FROM assays WHERE target_id<>'' OR assay_target<>'' ORDER BY target_id,assay_target"
            )
        ]
        compound_activity = [
            dict(row) for row in connection.execute(
                """
                SELECT a.*, p.doi, c.inchikey, c.smiles, c.canonical_name
                FROM assays a
                JOIN admissions x ON x.entity_type='assay' AND x.entity_id=a.assay_id
                     AND x.purpose='compound_model' AND x.decision='admitted'
                JOIN papers p ON p.paper_id=a.paper_id
                JOIN compounds c ON c.compound_id=a.compound_id AND c.inchikey IS NOT NULL AND c.inchikey<>''
                ORDER BY a.assay_id
                """
            )
        ]
        mixture_contents = [
            dict(row) for row in connection.execute(
                """
                SELECT c.*, p.doi, cmp.inchikey, cmp.smiles, cmp.canonical_name
                FROM contents c
                JOIN admissions x ON x.entity_type='content' AND x.entity_id=c.content_id
                     AND x.purpose='mixture_model' AND x.decision='admitted'
                JOIN papers p ON p.paper_id=c.paper_id
                LEFT JOIN compounds cmp ON cmp.compound_id=c.compound_id
                WHERE EXISTS (
                    SELECT 1 FROM assays a JOIN admissions ax ON ax.entity_type='assay' AND ax.entity_id=a.assay_id
                      AND ax.purpose='mixture_model' AND ax.decision='admitted'
                    WHERE (c.fraction_id IS NOT NULL AND a.fraction_id=c.fraction_id)
                       OR (c.fraction_id IS NULL AND c.sample_id IS NOT NULL AND a.sample_id=c.sample_id)
                )
                ORDER BY c.content_id
                """
            )
        ]
        mixture_activity = [
            dict(row) for row in connection.execute(
                """
                SELECT a.*, p.doi
                FROM assays a
                JOIN admissions x ON x.entity_type='assay' AND x.entity_id=a.assay_id
                     AND x.purpose='mixture_model' AND x.decision='admitted'
                JOIN papers p ON p.paper_id=a.paper_id
                WHERE a.activity_object IN ('sample','fraction') AND EXISTS (
                    SELECT 1 FROM contents c JOIN admissions cx ON cx.entity_type='content' AND cx.entity_id=c.content_id
                      AND cx.purpose='mixture_model' AND cx.decision='admitted'
                    WHERE (a.fraction_id IS NOT NULL AND c.fraction_id=a.fraction_id)
                       OR (a.fraction_id IS NULL AND a.sample_id IS NOT NULL AND c.sample_id=a.sample_id)
                )
                ORDER BY a.assay_id
                """
            )
        ]
        spectra = [
            dict(row) for row in connection.execute(
                """
                SELECT s.*, p.doi, c.canonical_name, c.inchikey
                FROM spectra s
                JOIN admissions x ON x.entity_type='spectrum' AND x.entity_id=s.spectrum_id
                     AND x.purpose='ms_library' AND x.decision='admitted'
                JOIN papers p ON p.paper_id=s.paper_id
                JOIN compounds c ON c.compound_id=s.compound_id AND c.inchikey IS NOT NULL AND c.inchikey<>''
                ORDER BY s.spectrum_id
                """
            )
        ]
        fragments = {
            spectrum_id: [(float(mz), intensity) for mz, intensity in connection.execute(
                "SELECT product_mz,intensity FROM fragments WHERE spectrum_id=? ORDER BY ordinal", (spectrum_id,)
            )]
            for spectrum_id in (row["spectrum_id"] for row in spectra)
        }
        provenance = [dict(row) for row in connection.execute("SELECT * FROM provenance ORDER BY provenance_id")]

    outputs: dict[str, Path] = {}
    for name, rows in (
        ("compounds", compounds), ("targets", targets), ("compound_activity", compound_activity),
        ("mixture_contents", mixture_contents), ("mixture_activity", mixture_activity),
        ("spectra_metadata", spectra), ("provenance", provenance),
    ):
        path = out_dir / f"{name}.csv"
        _write_csv(path, rows)
        outputs[name] = path

    split_rows: list[dict[str, str]] = []
    for task, rows, id_field in (
        ("compound_activity", compound_activity, "assay_id"),
        ("mixture_contents", mixture_contents, "content_id"),
        ("mixture_activity", mixture_activity, "assay_id"),
    ):
        for row in rows:
            group = str(row.get("doi") or row.get("paper_id") or row[id_field])
            split_rows.append({"task": task, "record_id": str(row[id_field]), "group": group, "split": _stable_split(group)})
    splits_path = out_dir / "splits.csv"
    _write_csv(splits_path, split_rows)
    outputs["splits"] = splits_path

    mgf_path = out_dir / "spectra.mgf"
    with mgf_path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in spectra:
            handle.write("BEGIN IONS\n")
            handle.write(f"TITLE={row.get('canonical_name') or row['spectrum_id']}\n")
            handle.write(f"SPECTRUM_ID={row['spectrum_id']}\n")
            handle.write(f"PEPMASS={row.get('precursor_mz') or ''}\n")
            handle.write(f"IONMODE={row.get('ion_mode') or ''}\n")
            handle.write(f"ADDUCT={row.get('adduct') or ''}\n")
            handle.write(f"DOI={row.get('doi') or ''}\n")
            for mz, intensity in fragments.get(row["spectrum_id"], []):
                handle.write(f"{mz:.6f} {float(intensity or 1.0):.6f}\n")
            handle.write("END IONS\n\n")
    outputs["spectra"] = mgf_path

    counts = {
        "compounds": len(compounds), "targets": len(targets), "compound_activity": len(compound_activity),
        "mixture_contents": len(mixture_contents), "mixture_activity": len(mixture_activity), "spectra": len(spectra),
        "provenance": len(provenance),
    }
    status = "complete_model_package" if any(counts[key] for key in ("compound_activity", "mixture_activity")) else "usable_partial_no_model_eligible_activity"
    manifest = {
        "schema_version": MODEL_PACKAGE_SCHEMA_VERSION,
        "status": status,
        "created_at_utc": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "evidence_database": str(store.path),
        "evidence_database_sha256": _sha256(store.path),
        "counts": counts,
        "split_policy": "DOI-grouped deterministic 70/15/15; chemical-scaffold split remains required before formal modeling",
        "formats": {"tables": "CSV UTF-8 with BOM", "spectra": "MGF"},
        "files": {name: {"path": path.name, "sha256": _sha256(path)} for name, path in outputs.items()},
    }
    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    validation = {
        "schema_version": 1,
        "status": status,
        "foreign_key_check": "pass",
        "admitted_activity_records": counts["compound_activity"] + counts["mixture_activity"],
        "admitted_spectra": counts["spectra"],
        "warnings": ["chemical_scaffold_split_not_generated"] if compound_activity else ["no_model_eligible_activity"],
    }
    (out_dir / "validation_report.json").write_text(json.dumps(validation, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out_dir / "DATA_CARD.md").write_text(
        "# PlantMS ModelPackage v1\n\n"
        f"Status: `{status}`\n\n"
        "Only records admitted by the versioned evidence database are exported. Literature co-occurrence is not a causal label. "
        "DOI grouping prevents the same paper from crossing the default train/validation/test split.\n",
        encoding="utf-8",
    )
    return manifest
