from __future__ import annotations

import csv
import hashlib
import json
import os
import shutil
import sqlite3
import uuid
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator


EVIDENCE_SCHEMA_VERSION = 1
ENTITY_NAMESPACE = uuid.UUID("5f72f31e-e8c8-4b89-a5c0-b19ea018890f")
ADMISSION_PURPOSES = {"ms_library", "compound_model", "mixture_model"}
REVIEW_DECISIONS = {"accepted", "rejected", "hold"}
MIXTURE_ACTIVITY_OBJECTS = {"sample", "fraction", "extract", "material", "combination"}


class _ClosingConnection(sqlite3.Connection):
    def __exit__(self, exc_type: object, exc_value: object, traceback: object) -> bool:
        try:
            return bool(super().__exit__(exc_type, exc_value, traceback))
        finally:
            self.close()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def normalize_doi(value: str) -> str:
    text = str(value or "").strip().lower()
    for prefix in ("https://doi.org/", "http://doi.org/", "https://dx.doi.org/", "doi:"):
        if text.startswith(prefix):
            text = text[len(prefix) :]
            break
    return text.rstrip(".,;)")


def normalize_name(value: str) -> str:
    return " ".join(str(value or "").strip().casefold().replace("β", "beta").replace("α", "alpha").split())


def stable_uuid(kind: str, *parts: str) -> str:
    key = "\x1f".join([kind, *(str(part or "").strip() for part in parts)])
    return str(uuid.uuid5(ENTITY_NAMESPACE, key))


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_csv(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return [{str(key): str(value or "").strip() for key, value in row.items()} for row in csv.DictReader(handle)]


@dataclass(frozen=True)
class EvidenceImportResult:
    import_run_id: str
    status: str
    papers: int
    compounds: int
    spectra: int
    assays: int
    contents: int
    relations: int
    provenance: int
    admissions: int
    source_hashes: dict[str, str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": EVIDENCE_SCHEMA_VERSION,
            "import_run_id": self.import_run_id,
            "status": self.status,
            "papers": self.papers,
            "compounds": self.compounds,
            "spectra": self.spectra,
            "assays": self.assays,
            "contents": self.contents,
            "relations": self.relations,
            "provenance": self.provenance,
            "admissions": self.admissions,
            "source_hashes": self.source_hashes,
        }


class EvidenceStore:
    """Transactional evidence store for literature MS, activity, and model admission."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.backup_dir = self.path.parent / "evidence_backups"
        self._migrate()

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30.0, factory=_ClosingConnection)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=FULL")
        connection.execute("PRAGMA busy_timeout=30000")
        return connection

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        connection = self.connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @contextmanager
    def import_lock(self) -> Iterator[None]:
        """Prevent two desktop processes from importing into the same store."""
        lock_path = self.path.with_suffix(self.path.suffix + ".import.lock")
        payload = json.dumps({"pid": os.getpid(), "created_at_utc": utc_now()})
        try:
            descriptor = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError as exc:
            try:
                owner = json.loads(lock_path.read_text(encoding="utf-8"))
                owner_pid = int(owner.get("pid", 0) or 0)
                if owner_pid > 0:
                    os.kill(owner_pid, 0)
                raise RuntimeError(f"evidence import already running in process {owner_pid}") from exc
            except (OSError, ValueError, json.JSONDecodeError):
                lock_path.unlink(missing_ok=True)
                descriptor = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        try:
            os.write(descriptor, payload.encode("utf-8"))
            os.close(descriptor)
            descriptor = -1
            yield
        finally:
            if descriptor >= 0:
                os.close(descriptor)
            lock_path.unlink(missing_ok=True)

    def backup(self, reason: str) -> Path | None:
        if not self.path.is_file() or self.path.stat().st_size == 0:
            return None
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        target = self.backup_dir / f"plantms_evidence_{stamp}_{reason}.sqlite"
        source = sqlite3.connect(self.path)
        destination = sqlite3.connect(target)
        try:
            source.backup(destination)
        finally:
            destination.close()
            source.close()
        return target

    def restore(self, backup_path: Path) -> Path:
        source_path = Path(backup_path)
        if not source_path.is_file():
            raise FileNotFoundError(source_path)
        with closing(sqlite3.connect(source_path)) as source:
            quick_check = str(source.execute("PRAGMA quick_check").fetchone()[0])
            if quick_check != "ok":
                raise ValueError(f"invalid evidence backup: {quick_check}")
            table = source.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
            ).fetchone()
            if not table:
                raise ValueError("invalid evidence backup: missing schema_migrations")
        safety_backup = self.backup("before_restore")
        with self.import_lock(), closing(sqlite3.connect(source_path)) as source, closing(sqlite3.connect(self.path)) as destination:
            source.backup(destination)
            destination.commit()
        for suffix in ("-wal", "-shm"):
            Path(str(self.path) + suffix).unlink(missing_ok=True)
        return safety_backup or self.path

    def integrity_audit(self) -> dict[str, Any]:
        entity_tables = {
            "paper": ("papers", "paper_id"), "sample": ("samples", "sample_id"),
            "fraction": ("fractions", "fraction_id"), "compound": ("compounds", "compound_id"),
            "spectrum": ("spectra", "spectrum_id"), "assay": ("assays", "assay_id"),
            "content": ("contents", "content_id"),
        }
        with self.connect() as connection:
            quick_check = [str(row[0]) for row in connection.execute("PRAGMA quick_check").fetchall()]
            foreign_keys = [dict(row) for row in connection.execute("PRAGMA foreign_key_check").fetchall()]
            dangling: list[dict[str, str]] = []
            for audit_table in ("provenance", "admissions", "reviews"):
                rows = connection.execute(
                    f"SELECT rowid,entity_type,entity_id FROM {audit_table}"
                ).fetchall()
                for row in rows:
                    target = entity_tables.get(str(row["entity_type"]))
                    if target is None:
                        dangling.append({"table": audit_table, "rowid": str(row["rowid"]), "reason": "unknown_entity_type"})
                        continue
                    target_table, target_column = target
                    exists = connection.execute(
                        f"SELECT 1 FROM {target_table} WHERE {target_column}=?", (row["entity_id"],)
                    ).fetchone()
                    if exists is None:
                        dangling.append({"table": audit_table, "rowid": str(row["rowid"]), "reason": "missing_entity"})
            relation_dangling = 0
            for row in connection.execute(
                "SELECT source_entity_type,source_entity_id,target_entity_type,target_entity_id FROM relations"
            ).fetchall():
                for type_key, id_key in (("source_entity_type", "source_entity_id"), ("target_entity_type", "target_entity_id")):
                    target = entity_tables.get(str(row[type_key]))
                    if target is None or connection.execute(
                        f"SELECT 1 FROM {target[0]} WHERE {target[1]}=?", (row[id_key],)
                    ).fetchone() is None:
                        relation_dangling += 1
            unresolved_model_admissions = int(connection.execute(
                """
                SELECT COUNT(*) FROM admissions x JOIN assays a ON a.assay_id=x.entity_id
                LEFT JOIN compounds c ON c.compound_id=a.compound_id
                WHERE x.entity_type='assay' AND x.purpose='compound_model' AND x.decision='admitted'
                  AND (c.inchikey IS NULL OR c.inchikey='')
                """
            ).fetchone()[0])
        passed = quick_check == ["ok"] and not foreign_keys and not dangling and not relation_dangling and not unresolved_model_admissions
        return {
            "status": "pass" if passed else "fail", "quick_check": quick_check,
            "foreign_key_errors": foreign_keys, "dangling_polymorphic_entities": dangling,
            "dangling_relation_endpoints": relation_dangling,
            "unresolved_compound_model_admissions": unresolved_model_admissions,
        }

    def _migrate(self) -> None:
        old_version = 0
        if self.path.is_file() and self.path.stat().st_size:
            with closing(sqlite3.connect(self.path)) as connection:
                table = connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
                ).fetchone()
                if table:
                    row = connection.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
                    old_version = int(row[0] or 0)
        if old_version >= EVIDENCE_SCHEMA_VERSION:
            return
        if old_version:
            self.backup(f"before_schema_v{EVIDENCE_SCHEMA_VERSION}")
        with self.import_lock(), self.transaction() as connection:
            if old_version < 1:
                connection.executescript(_SCHEMA_V1)
                connection.execute(
                    "INSERT INTO schema_migrations(version, applied_at_utc, description) VALUES(?,?,?)",
                    (1, utc_now(), "initial relational evidence store"),
                )

    def summary(self) -> dict[str, Any]:
        tables = (
            "papers", "files", "samples", "fractions", "compounds", "compound_aliases", "spectra",
            "fragments", "assays", "contents", "relations", "provenance", "reviews", "admissions", "import_runs",
        )
        with self.connect() as connection:
            counts = {table: int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]) for table in tables}
            admission = {
                row["purpose"]: {"admitted": int(row["admitted"]), "hold": int(row["held"]), "rejected": int(row["rejected"])}
                for row in connection.execute(
                    """
                    SELECT purpose,
                           SUM(decision='admitted') AS admitted,
                           SUM(decision='hold') AS held,
                           SUM(decision='rejected') AS rejected
                    FROM admissions GROUP BY purpose
                    """
                )
            }
            version = int(connection.execute("SELECT COALESCE(MAX(version),0) FROM schema_migrations").fetchone()[0])
        return {"schema_version": version, "database": str(self.path), "counts": counts, "admission": admission}

    def list_rows(self, table: str, *, limit: int = 200) -> list[dict[str, Any]]:
        allowed = {
            "papers", "samples", "fractions", "compounds", "spectra", "assays", "contents", "relations",
            "provenance", "reviews", "admissions", "import_runs",
        }
        if table not in allowed:
            raise ValueError(f"unsupported evidence table: {table}")
        with self.connect() as connection:
            return [dict(row) for row in connection.execute(f"SELECT * FROM {table} ORDER BY rowid DESC LIMIT ?", (limit,))]

    def list_admission_queue(self, *, limit: int = 500) -> list[dict[str, Any]]:
        with self.connect() as connection:
            return [dict(row) for row in connection.execute(
                """
                SELECT x.entity_type,x.entity_id,x.purpose,x.decision,x.block_reason,x.review_id,x.updated_at_utc,
                       CASE x.entity_type
                         WHEN 'spectrum' THEN COALESCE((SELECT c.canonical_name FROM spectra s LEFT JOIN compounds c ON c.compound_id=s.compound_id WHERE s.spectrum_id=x.entity_id),'')
                         WHEN 'assay' THEN COALESCE((SELECT COALESCE(c.canonical_name,a.subject) FROM assays a LEFT JOIN compounds c ON c.compound_id=a.compound_id WHERE a.assay_id=x.entity_id),'')
                         WHEN 'content' THEN COALESCE((SELECT COALESCE(c.canonical_name,n.analyte_name) FROM contents n LEFT JOIN compounds c ON c.compound_id=n.compound_id WHERE n.content_id=x.entity_id),'')
                         ELSE '' END AS entity_label,
                       COALESCE((SELECT p.doi FROM provenance v LEFT JOIN papers p ON p.paper_id=v.paper_id
                                 WHERE v.entity_type=x.entity_type AND v.entity_id=x.entity_id LIMIT 1),'') AS doi
                FROM admissions x
                ORDER BY CASE x.decision WHEN 'hold' THEN 0 WHEN 'rejected' THEN 1 ELSE 2 END, x.updated_at_utc DESC
                LIMIT ?
                """, (limit,),
            ).fetchall()]

    def provenance_for(self, entity_type: str, entity_id: str) -> list[dict[str, Any]]:
        with self.connect() as connection:
            return [dict(row) for row in connection.execute(
                """
                SELECT v.*,p.doi,p.title,p.journal,p.year FROM provenance v
                LEFT JOIN papers p ON p.paper_id=v.paper_id
                WHERE v.entity_type=? AND v.entity_id=? ORDER BY v.created_at_utc DESC
                """, (entity_type, entity_id),
            ).fetchall()]

    def admission_blockers(self, entity_type: str, entity_id: str, purpose: str) -> list[str]:
        if purpose not in ADMISSION_PURPOSES:
            return ["invalid_admission_purpose"]
        with self.connect() as connection:
            if purpose == "ms_library" and entity_type == "spectrum":
                row = connection.execute(
                    """
                    SELECT s.precursor_mz,s.paper_id,c.inchikey,COUNT(f.fragment_id) AS fragment_count
                    FROM spectra s LEFT JOIN compounds c ON c.compound_id=s.compound_id
                    LEFT JOIN fragments f ON f.spectrum_id=s.spectrum_id WHERE s.spectrum_id=? GROUP BY s.spectrum_id
                    """, (entity_id,),
                ).fetchone()
                if row is None:
                    return ["spectrum_not_found"]
                checks = {
                    "missing_inchikey": not row["inchikey"], "missing_precursor_mz": row["precursor_mz"] is None,
                    "missing_ms2_fragments": int(row["fragment_count"] or 0) < 1, "missing_paper": not row["paper_id"],
                }
                return [key for key, blocked in checks.items() if blocked]
            if purpose == "compound_model" and entity_type == "assay":
                row = connection.execute(
                    "SELECT a.*,c.inchikey FROM assays a LEFT JOIN compounds c ON c.compound_id=a.compound_id WHERE a.assay_id=?",
                    (entity_id,),
                ).fetchone()
                if row is None:
                    return ["assay_not_found"]
                checks = {
                    "activity_object_not_compound": row["activity_object"] != "compound",
                    "missing_inchikey": not row["inchikey"], "missing_activity_value": row["value_normalized"] is None,
                    "missing_normalized_unit": not row["unit_normalized"], "missing_endpoint": not row["endpoint"],
                    "missing_assay_method": not row["assay_method"],
                }
                return [key for key, blocked in checks.items() if blocked]
            if purpose == "mixture_model" and entity_type == "content":
                row = connection.execute("SELECT * FROM contents WHERE content_id=?", (entity_id,)).fetchone()
                if row is None:
                    return ["content_not_found"]
                paired = connection.execute(
                    """SELECT 1 FROM assays a WHERE a.activity_object IN ('sample','fraction') AND
                       ((? IS NOT NULL AND a.fraction_id=?) OR (? IS NOT NULL AND a.sample_id=?)) LIMIT 1""",
                    (row["fraction_id"], row["fraction_id"], row["sample_id"], row["sample_id"]),
                ).fetchone()
                checks = {
                    "missing_sample_or_fraction": not row["sample_id"] and not row["fraction_id"],
                    "missing_compound": not row["compound_id"], "missing_content_value": row["value_normalized"] is None,
                    "missing_normalized_unit": not row["unit_normalized"],
                    "missing_quantification_method": not row["quantification_method"],
                    "missing_same_sample_activity": paired is None,
                }
                return [key for key, blocked in checks.items() if blocked]
            if purpose == "mixture_model" and entity_type == "assay":
                row = connection.execute("SELECT * FROM assays WHERE assay_id=?", (entity_id,)).fetchone()
                if row is None:
                    return ["assay_not_found"]
                paired = connection.execute(
                    """SELECT 1 FROM contents c WHERE
                       ((? IS NOT NULL AND c.fraction_id=?) OR (? IS NOT NULL AND c.sample_id=?)) LIMIT 1""",
                    (row["fraction_id"], row["fraction_id"], row["sample_id"], row["sample_id"]),
                ).fetchone()
                checks = {
                    "activity_object_not_mixture": row["activity_object"] not in MIXTURE_ACTIVITY_OBJECTS,
                    "missing_activity_value": row["value_normalized"] is None,
                    "missing_normalized_unit": not row["unit_normalized"], "missing_endpoint": not row["endpoint"],
                    "missing_assay_method": not row["assay_method"], "missing_same_sample_composition": paired is None,
                }
                return [key for key, blocked in checks.items() if blocked]
        return ["unsupported_entity_purpose_pair"]

    def recompute_admissions(self, *, import_run_id: str = "") -> dict[str, int]:
        """Re-evaluate deterministic prerequisites without overriding reviewed decisions."""
        updated = {"ms_library": 0, "compound_model": 0, "mixture_model": 0}
        with self.import_lock(), self.transaction() as connection:
            for row in connection.execute(
                """
                SELECT s.spectrum_id,s.precursor_mz,s.paper_id,c.inchikey,COUNT(f.fragment_id) AS fragment_count,s.import_run_id
                FROM spectra s LEFT JOIN compounds c ON c.compound_id=s.compound_id
                LEFT JOIN fragments f ON f.spectrum_id=s.spectrum_id GROUP BY s.spectrum_id
                """
            ).fetchall():
                blockers = []
                if not row["inchikey"]: blockers.append("missing_inchikey")
                if row["precursor_mz"] is None: blockers.append("missing_precursor_mz")
                if int(row["fragment_count"] or 0) < 1: blockers.append("missing_ms2_fragments")
                if not row["paper_id"]: blockers.append("missing_paper")
                reason = ",".join(blockers) if blockers else "awaiting_human_source_review"
                self._admission(connection, "spectrum", row["spectrum_id"], "ms_library", "hold", reason,
                                import_run_id or row["import_run_id"])
                updated["ms_library"] += 1
            for row in connection.execute(
                """SELECT a.*,c.inchikey FROM assays a LEFT JOIN compounds c ON c.compound_id=a.compound_id"""
            ).fetchall():
                pure_blockers = []
                if row["activity_object"] != "compound": pure_blockers.append("activity_object_not_compound")
                if not row["inchikey"]: pure_blockers.append("missing_inchikey")
                if row["value_normalized"] is None: pure_blockers.append("missing_activity_value")
                if not row["unit_normalized"]: pure_blockers.append("missing_normalized_unit")
                if not row["endpoint"]: pure_blockers.append("missing_endpoint")
                if not row["assay_method"]: pure_blockers.append("missing_assay_method")
                pure_reason = ",".join(pure_blockers) if pure_blockers else "awaiting_human_source_review"
                self._admission(connection, "assay", row["assay_id"], "compound_model", "hold", pure_reason,
                                import_run_id or row["import_run_id"])

                mixture_blockers = []
                if row["activity_object"] not in MIXTURE_ACTIVITY_OBJECTS:
                    mixture_blockers.append("activity_object_not_mixture")
                if row["value_normalized"] is None: mixture_blockers.append("missing_activity_value")
                if not row["unit_normalized"]: mixture_blockers.append("missing_normalized_unit")
                if not row["endpoint"]: mixture_blockers.append("missing_endpoint")
                if not row["assay_method"]: mixture_blockers.append("missing_assay_method")
                paired = connection.execute(
                    """SELECT 1 FROM contents c WHERE
                       ((? IS NOT NULL AND c.fraction_id=?) OR (? IS NOT NULL AND c.sample_id=?)) LIMIT 1""",
                    (row["fraction_id"], row["fraction_id"], row["sample_id"], row["sample_id"]),
                ).fetchone()
                if paired is None: mixture_blockers.append("missing_same_sample_composition")
                mixture_reason = ",".join(mixture_blockers) if mixture_blockers else "awaiting_human_source_review"
                self._admission(connection, "assay", row["assay_id"], "mixture_model", "hold", mixture_reason,
                                import_run_id or row["import_run_id"])
                updated["compound_model"] += 1
                updated["mixture_model"] += 1
            for row in connection.execute(
                """SELECT n.*,c.inchikey FROM contents n LEFT JOIN compounds c ON c.compound_id=n.compound_id"""
            ).fetchall():
                blockers = []
                if not row["sample_id"] and not row["fraction_id"]: blockers.append("missing_sample_or_fraction")
                if row["content_metric"] != "compound_content": blockers.append("aggregate_content_not_compound_composition")
                if not row["compound_id"]: blockers.append("missing_compound")
                if row["compound_id"] and not row["inchikey"]: blockers.append("missing_inchikey")
                if row["value_normalized"] is None: blockers.append("missing_content_value")
                if not row["unit_normalized"]: blockers.append("missing_normalized_unit")
                if not row["quantification_method"]: blockers.append("missing_quantification_method")
                paired = connection.execute(
                    """SELECT 1 FROM assays a WHERE a.activity_object IN ('sample','fraction','extract','material','combination') AND
                       ((? IS NOT NULL AND a.fraction_id=?) OR (? IS NOT NULL AND a.sample_id=?)) LIMIT 1""",
                    (row["fraction_id"], row["fraction_id"], row["sample_id"], row["sample_id"]),
                ).fetchone()
                if paired is None: blockers.append("missing_same_sample_activity")
                reason = ",".join(blockers) if blockers else "awaiting_human_source_review"
                self._admission(connection, "content", row["content_id"], "mixture_model", "hold", reason,
                                import_run_id or row["import_run_id"])
                updated["mixture_model"] += 1
        return updated

    def record_review(
        self,
        *,
        entity_type: str,
        entity_id: str,
        purpose: str,
        decision: str,
        reviewer: str,
        note: str = "",
    ) -> str:
        if purpose not in ADMISSION_PURPOSES:
            raise ValueError("invalid admission purpose")
        if decision not in REVIEW_DECISIONS:
            raise ValueError("invalid review decision")
        if not str(reviewer or "").strip():
            raise ValueError("reviewer is required")
        if decision == "accepted":
            blockers = self.admission_blockers(entity_type, entity_id, purpose)
            if blockers:
                raise ValueError("cannot admit evidence: " + ",".join(blockers))
        review_id = stable_uuid("review", entity_type, entity_id, purpose, utc_now())
        admission_decision = "admitted" if decision == "accepted" else decision
        with self.import_lock(), self.transaction() as connection:
            connection.execute(
                """
                INSERT INTO reviews(review_id, entity_type, entity_id, purpose, decision, reviewer, note, reviewed_at_utc)
                VALUES(?,?,?,?,?,?,?,?)
                """,
                (review_id, entity_type, entity_id, purpose, decision, reviewer, note, utc_now()),
            )
            connection.execute(
                """
                INSERT INTO admissions(entity_type, entity_id, purpose, decision, block_reason, review_id, updated_at_utc)
                VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(entity_type, entity_id, purpose) DO UPDATE SET
                    decision=excluded.decision, block_reason=excluded.block_reason,
                    review_id=excluded.review_id, updated_at_utc=excluded.updated_at_utc
                """,
                (entity_type, entity_id, purpose, admission_decision, "" if decision == "accepted" else note, review_id, utc_now()),
            )
        return review_id

    def resolve_compound_identity(
        self,
        *,
        compound_id: str,
        inchikey: str,
        canonical_name: str = "",
        smiles: str = "",
        formula: str = "",
        pubchem_cid: str = "",
    ) -> str:
        normalized_inchikey = str(inchikey or "").strip().upper()
        if not normalized_inchikey:
            raise ValueError("inchikey is required")
        canonical_id = stable_uuid("compound", "inchikey", normalized_inchikey)
        with self.transaction() as connection:
            source = connection.execute("SELECT * FROM compounds WHERE compound_id=?", (compound_id,)).fetchone()
            if source is None:
                raise ValueError("compound not found")
            existing = connection.execute("SELECT * FROM compounds WHERE compound_id=?", (canonical_id,)).fetchone()
            name = canonical_name.strip() or str(source["canonical_name"])
            if existing is None:
                connection.execute(
                    """
                    INSERT INTO compounds(compound_id,canonical_name,normalized_name,inchikey,smiles,formula,pubchem_cid,
                                          identity_status,import_run_id,created_at_utc,updated_at_utc)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (canonical_id, name, normalize_name(name), normalized_inchikey, smiles or source["smiles"],
                     formula or source["formula"], pubchem_cid or source["pubchem_cid"], "resolved_inchikey",
                     source["import_run_id"], source["created_at_utc"], utc_now()),
                )
            else:
                connection.execute(
                    """
                    UPDATE compounds SET canonical_name=?, normalized_name=?, smiles=CASE WHEN ?<>'' THEN ? ELSE smiles END,
                        formula=CASE WHEN ?<>'' THEN ? ELSE formula END,
                        pubchem_cid=CASE WHEN ?<>'' THEN ? ELSE pubchem_cid END,
                        identity_status='resolved_inchikey', updated_at_utc=? WHERE compound_id=?
                    """,
                    (name, normalize_name(name), smiles, smiles, formula, formula, pubchem_cid, pubchem_cid,
                     utc_now(), canonical_id),
                )
            if compound_id != canonical_id:
                for table in ("spectra", "assays", "contents"):
                    connection.execute(f"UPDATE {table} SET compound_id=? WHERE compound_id=?", (canonical_id, compound_id))
                connection.execute(
                    "UPDATE relations SET source_entity_id=? WHERE source_entity_type='compound' AND source_entity_id=?",
                    (canonical_id, compound_id),
                )
                connection.execute(
                    "UPDATE relations SET target_entity_id=? WHERE target_entity_type='compound' AND target_entity_id=?",
                    (canonical_id, compound_id),
                )
                aliases = connection.execute("SELECT alias,normalized_alias,source,created_at_utc FROM compound_aliases WHERE compound_id=?", (compound_id,)).fetchall()
                for alias in aliases:
                    connection.execute(
                        "INSERT OR IGNORE INTO compound_aliases(alias_id,compound_id,alias,normalized_alias,source,created_at_utc) VALUES(?,?,?,?,?,?)",
                        (stable_uuid("alias", alias["normalized_alias"], canonical_id), canonical_id, alias["alias"],
                         alias["normalized_alias"], alias["source"], alias["created_at_utc"]),
                    )
                connection.execute("DELETE FROM compound_aliases WHERE compound_id=?", (compound_id,))
                for admission in connection.execute("SELECT * FROM admissions WHERE entity_type='compound' AND entity_id=?", (compound_id,)).fetchall():
                    connection.execute(
                        """
                        INSERT OR IGNORE INTO admissions(entity_type,entity_id,purpose,decision,block_reason,review_id,import_run_id,updated_at_utc)
                        VALUES('compound',?,?,?,?,?,?,?)
                        """,
                        (canonical_id, admission["purpose"], admission["decision"], admission["block_reason"],
                         admission["review_id"], admission["import_run_id"], admission["updated_at_utc"]),
                    )
                connection.execute("DELETE FROM admissions WHERE entity_type='compound' AND entity_id=?", (compound_id,))
                connection.execute(
                    "INSERT OR REPLACE INTO entity_redirects(old_entity_id,canonical_entity_id,entity_type,reason,created_at_utc) VALUES(?,?,?,?,?)",
                    (compound_id, canonical_id, "compound", "resolved_to_inchikey", utc_now()),
                )
                connection.execute("DELETE FROM compounds WHERE compound_id=?", (compound_id,))
        self.recompute_admissions()
        return canonical_id

    def import_csv_evidence(
        self,
        *,
        ms_path: Path | None = None,
        activity_path: Path | None = None,
        content_path: Path | None = None,
        source_label: str = "legacy_csv_migration",
        create_backup: bool = True,
    ) -> EvidenceImportResult:
        paths = [path for path in (ms_path, activity_path, content_path) if path and path.is_file()]
        if not paths:
            raise ValueError("no evidence files supplied")
        source_hashes = {str(path.resolve()): file_sha256(path) for path in paths}
        import_key = json.dumps(source_hashes, sort_keys=True)
        import_run_id = stable_uuid("import", source_label, import_key)
        with self.connect() as connection:
            prior = connection.execute("SELECT status FROM import_runs WHERE import_run_id=?", (import_run_id,)).fetchone()
        if prior and prior[0] == "complete":
            summary = self.summary()["counts"]
            return EvidenceImportResult(
                import_run_id, "complete_idempotent", summary["papers"], summary["compounds"], summary["spectra"],
                summary["assays"], summary["contents"], summary["relations"], summary["provenance"],
                summary["admissions"], source_hashes,
            )
        if create_backup:
            self.backup("before_import")
        ms_rows = read_csv(ms_path) if ms_path else []
        activity_rows = read_csv(activity_path) if activity_path else []
        content_rows = read_csv(content_path) if content_path else []
        started = utc_now()
        with self.import_lock(), self.transaction() as connection:
            connection.execute(
                """
                INSERT INTO import_runs(import_run_id, source_label, status, started_at_utc, source_hashes_json)
                VALUES(?,?,?,?,?) ON CONFLICT(import_run_id) DO UPDATE SET
                    status=excluded.status, started_at_utc=excluded.started_at_utc,
                    source_hashes_json=excluded.source_hashes_json, error=''
                """,
                (import_run_id, source_label, "running", started, json.dumps(source_hashes, ensure_ascii=True, sort_keys=True)),
            )
            for source_path in paths:
                self._upsert_file(connection, source_path, source_label, import_run_id)
            for row in ms_rows:
                self._import_ms_row(connection, row, import_run_id)
            for row in activity_rows:
                self._import_activity_row(connection, row, import_run_id)
            for row in content_rows:
                self._import_content_row(connection, row, import_run_id)
            self._build_cross_evidence_relations(connection)
            connection.execute(
                "UPDATE import_runs SET status='complete', completed_at_utc=? WHERE import_run_id=?",
                (utc_now(), import_run_id),
            )
        summary = self.summary()["counts"]
        self.recompute_admissions(import_run_id=import_run_id)
        summary = self.summary()["counts"]
        return EvidenceImportResult(
            import_run_id, "complete", summary["papers"], summary["compounds"], summary["spectra"],
            summary["assays"], summary["contents"], summary["relations"], summary["provenance"],
            summary["admissions"], source_hashes,
        )

    def _upsert_file(self, connection: sqlite3.Connection, path: Path, source_label: str, import_run_id: str) -> str:
        digest = file_sha256(path)
        file_id = stable_uuid("file", digest)
        connection.execute(
            """
            INSERT INTO files(file_id, sha256, original_path, file_name, file_format, bytes, access_scope,
                              redistribution_allowed, import_run_id, created_at_utc)
            VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(sha256) DO UPDATE SET original_path=excluded.original_path
            """,
            (file_id, digest, str(path.resolve()), path.name, path.suffix.lower().lstrip("."), path.stat().st_size,
             "local_evidence", 0, import_run_id, utc_now()),
        )
        return file_id

    def _paper(self, connection: sqlite3.Connection, row: dict[str, str], import_run_id: str) -> tuple[str, str]:
        doi = normalize_doi(row.get("doi") or row.get("source_doi", ""))
        fallback = row.get("pmcid") or row.get("article_title") or row.get("paper_title") or row.get("source_file", "")
        paper_id = stable_uuid("paper", doi or fallback)
        connection.execute(
            """
            INSERT INTO papers(paper_id, doi, title, journal, year, pmcid, license_text, commercial_use_allowed,
                               import_run_id, created_at_utc)
            VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(paper_id) DO UPDATE SET
                title=CASE WHEN excluded.title<>'' THEN excluded.title ELSE papers.title END,
                journal=CASE WHEN excluded.journal<>'' THEN excluded.journal ELSE papers.journal END,
                year=CASE WHEN excluded.year<>'' THEN excluded.year ELSE papers.year END,
                license_text=CASE WHEN excluded.license_text<>'' THEN excluded.license_text ELSE papers.license_text END
            """,
            (paper_id, doi or None, row.get("article_title") or row.get("paper_title") or row.get("title", ""),
             row.get("journal", ""), row.get("year", ""), row.get("pmcid", ""), row.get("license", ""),
             _truth(row.get("commercial_use_allowed")), import_run_id, utc_now()),
        )
        return paper_id, doi

    def _compound(self, connection: sqlite3.Connection, row: dict[str, str], name: str, import_run_id: str) -> str:
        normalized = normalize_name(name)
        if not normalized:
            return ""
        inchikey = str(row.get("inchikey", "") or "").strip().upper()
        compound_id = stable_uuid("compound", "inchikey", inchikey) if inchikey else stable_uuid("compound", "name", normalized)
        connection.execute(
            """
            INSERT INTO compounds(compound_id, canonical_name, normalized_name, inchikey, smiles, formula, pubchem_cid,
                                  identity_status, import_run_id, created_at_utc, updated_at_utc)
            VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(compound_id) DO UPDATE SET
                inchikey=CASE WHEN excluded.inchikey<>'' THEN excluded.inchikey ELSE compounds.inchikey END,
                smiles=CASE WHEN excluded.smiles<>'' THEN excluded.smiles ELSE compounds.smiles END,
                formula=CASE WHEN excluded.formula<>'' THEN excluded.formula ELSE compounds.formula END,
                pubchem_cid=CASE WHEN excluded.pubchem_cid<>'' THEN excluded.pubchem_cid ELSE compounds.pubchem_cid END,
                identity_status=CASE WHEN excluded.inchikey<>'' THEN 'resolved_inchikey' ELSE compounds.identity_status END,
                updated_at_utc=excluded.updated_at_utc
            """,
            (compound_id, name.strip(), normalized, inchikey, row.get("smiles", ""), row.get("formula", ""),
             row.get("pubchem_cid", ""), "resolved_inchikey" if inchikey else "temporary_name_identity",
             import_run_id, utc_now(), utc_now()),
        )
        alias_id = stable_uuid("alias", normalized, compound_id)
        connection.execute(
            "INSERT OR IGNORE INTO compound_aliases(alias_id, compound_id, alias, normalized_alias, source, created_at_utc) VALUES(?,?,?,?,?,?)",
            (alias_id, compound_id, name.strip(), normalized, "literature", utc_now()),
        )
        return compound_id

    def _sample(self, connection: sqlite3.Connection, paper_id: str, label: str, import_run_id: str) -> str:
        key = normalize_name(label)
        if not key:
            return ""
        sample_id = stable_uuid("sample", paper_id, key)
        connection.execute(
            "INSERT OR IGNORE INTO samples(sample_id,paper_id,label,normalized_label,import_run_id,created_at_utc) VALUES(?,?,?,?,?,?)",
            (sample_id, paper_id, label, key, import_run_id, utc_now()),
        )
        return sample_id

    def _fraction(self, connection: sqlite3.Connection, paper_id: str, sample_id: str, label: str, import_run_id: str) -> str:
        key = normalize_name(label)
        if not key:
            return ""
        fraction_id = stable_uuid("fraction", paper_id, sample_id, key)
        connection.execute(
            "INSERT OR IGNORE INTO fractions(fraction_id,paper_id,sample_id,label,normalized_label,import_run_id,created_at_utc) VALUES(?,?,?,?,?,?,?)",
            (fraction_id, paper_id, sample_id or None, label, key, import_run_id, utc_now()),
        )
        return fraction_id

    def _provenance(
        self, connection: sqlite3.Connection, row: dict[str, str], entity_type: str, entity_id: str,
        paper_id: str, import_run_id: str,
    ) -> None:
        source_file = row.get("source_file", "")
        source_hash = row.get("source_sha256") or row.get("source_table_sha256") or row.get("xml_sha256", "")
        location = row.get("source_location") or row.get("table_id", "")
        raw = row.get("source_row_raw") or row.get("evidence_text") or row.get("source_cell_raw", "")
        provenance_id = stable_uuid("provenance", entity_type, entity_id, source_hash, location, raw)
        connection.execute(
            """
            INSERT OR IGNORE INTO provenance(provenance_id,entity_type,entity_id,paper_id,source_file,source_sha256,
                                             source_location,source_raw,extraction_method,extraction_model,
                                             access_scope,redistribution_allowed,import_run_id,created_at_utc)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (provenance_id, entity_type, entity_id, paper_id, source_file, source_hash, location, raw,
             row.get("extraction_method") or row.get("source_type", ""), row.get("extraction_model", ""),
             row.get("distribution_scope") or "license_bound", _truth(row.get("bundled_distribution_allowed")),
             import_run_id, utc_now()),
        )

    def _admission(
        self, connection: sqlite3.Connection, entity_type: str, entity_id: str, purpose: str,
        decision: str, reason: str, import_run_id: str,
    ) -> None:
        connection.execute(
            """
            INSERT INTO admissions(entity_type,entity_id,purpose,decision,block_reason,import_run_id,updated_at_utc)
            VALUES(?,?,?,?,?,?,?) ON CONFLICT(entity_type,entity_id,purpose) DO UPDATE SET
                decision=CASE WHEN admissions.review_id IS NULL THEN excluded.decision ELSE admissions.decision END,
                block_reason=CASE WHEN admissions.review_id IS NULL THEN excluded.block_reason ELSE admissions.block_reason END,
                updated_at_utc=excluded.updated_at_utc
            """,
            (entity_type, entity_id, purpose, decision, reason, import_run_id, utc_now()),
        )

    def _relation(
        self, connection: sqlite3.Connection, relation_type: str, source_type: str, source_id: str,
        target_type: str, target_id: str, paper_id: str, evidence_level: str, causal: bool, import_run_id: str,
    ) -> None:
        if not source_id or not target_id:
            return
        relation_id = stable_uuid("relation", relation_type, source_type, source_id, target_type, target_id, paper_id)
        connection.execute(
            """
            INSERT OR IGNORE INTO relations(relation_id,relation_type,source_entity_type,source_entity_id,
                                            target_entity_type,target_entity_id,paper_id,evidence_level,
                                            causal_claim_allowed,import_run_id,created_at_utc)
            VALUES(?,?,?,?,?,?,?,?,?,?,?)
            """,
            (relation_id, relation_type, source_type, source_id, target_type, target_id, paper_id,
             evidence_level, int(causal), import_run_id, utc_now()),
        )

    def _import_ms_row(self, connection: sqlite3.Connection, row: dict[str, str], import_run_id: str) -> None:
        paper_id, _doi = self._paper(connection, row, import_run_id)
        name = row.get("conservative_name") or row.get("compound_name") or row.get("compound_or_family", "")
        compound_id = self._compound(connection, row, name, import_run_id)
        precursor = _number(row.get("precursor_mz"))
        fragments = _mass_list(row.get("diagnostic_ms2") or row.get("fragments", ""))
        source_record_id = row.get("source_id", "")
        spectrum_id = stable_uuid(
            "spectrum", paper_id,
            source_record_id or row.get("source_location", "") or row.get("table_id", ""),
            "" if source_record_id else row.get("table_row_index", ""),
            "" if source_record_id else str(precursor or ""),
            "" if source_record_id else ";".join(str(value) for value in fragments),
            "" if source_record_id else (row.get("ion_mode") or row.get("polarity", "")),
        )
        connection.execute(
            """
            INSERT OR IGNORE INTO spectra(spectrum_id,paper_id,compound_id,precursor_mz,adduct,ion_mode,rt_min,
                                          collision_energy,instrument,spectrum_kind,standard_status,source_location,
                                          import_run_id,created_at_utc)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (spectrum_id, paper_id, compound_id or None, precursor, row.get("adduct", ""),
             row.get("ion_mode") or row.get("polarity", ""), _number(row.get("rt_min") or row.get("rt_or_elution_order")),
             row.get("collision_energy", ""), row.get("instrument", ""), "literature_fragment_evidence",
             row.get("confirmation_method") or "tentative_literature", row.get("source_location", ""), import_run_id, utc_now()),
        )
        for index, mass in enumerate(fragments, 1):
            fragment_id = stable_uuid("fragment", spectrum_id, str(index), str(mass))
            connection.execute(
                "INSERT OR IGNORE INTO fragments(fragment_id,spectrum_id,product_mz,ordinal,created_at_utc) VALUES(?,?,?,?,?)",
                (fragment_id, spectrum_id, mass, index, utc_now()),
            )
        self._relation(connection, "spectrum_supports_compound_identity", "spectrum", spectrum_id, "compound",
                       compound_id, paper_id, "literature_tentative", False, import_run_id)
        review_ready = bool(compound_id and precursor and fragments and paper_id)
        reason = "awaiting_human_source_review" if review_ready else "missing_compound_precursor_or_ms2"
        self._admission(connection, "spectrum", spectrum_id, "ms_library", "hold", reason, import_run_id)
        self._provenance(connection, row, "spectrum", spectrum_id, paper_id, import_run_id)

    def _import_activity_row(self, connection: sqlite3.Connection, row: dict[str, str], import_run_id: str) -> None:
        paper_id, _doi = self._paper(connection, row, import_run_id)
        activity_object = row.get("activity_object", "unknown")
        subject = row.get("activity_subject", "")
        compound_id = self._compound(connection, row, subject, import_run_id) if activity_object == "compound" else ""
        sample_id = self._sample(connection, paper_id, subject, import_run_id) if activity_object != "compound" else ""
        fraction_id = self._fraction(connection, paper_id, sample_id, subject, import_run_id) if activity_object == "fraction" else ""
        source_assay_id = row.get("assay_id", "")
        assay_id = stable_uuid(
            "assay", paper_id,
            source_assay_id or row.get("source_location", "") or row.get("table_id", ""),
            "" if source_assay_id else row.get("table_row_index", ""),
            "" if source_assay_id else row.get("table_column_index", ""),
            "" if source_assay_id else row.get("endpoint", ""),
            "" if source_assay_id else subject,
            "" if source_assay_id else row.get("assay_target", ""),
        )
        connection.execute(
            """
            INSERT OR IGNORE INTO assays(assay_id,paper_id,sample_id,fraction_id,compound_id,activity_object,subject,
                                         endpoint,endpoint_raw,value_raw,value_normalized,unit_raw,unit_normalized,
                                         value_relation,target_id,assay_target,assay_method,reaction_time,
                                         sample_concentration,positive_control,replicate_count,error_value,
                                         source_location,import_run_id,created_at_utc)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (assay_id, paper_id, sample_id or None, fraction_id or None, compound_id or None, activity_object, subject,
             row.get("endpoint", ""), row.get("endpoint_raw", ""), row.get("activity_value_raw", ""),
             _number(row.get("activity_value") or row.get("label_normalized")), row.get("activity_unit_raw", ""),
             row.get("activity_unit_normalized", ""), row.get("activity_relation", ""), row.get("target_id", ""),
             row.get("assay_target", ""), row.get("assay_method", ""), row.get("reaction_time", ""),
             row.get("sample_concentration", ""), row.get("positive_control", ""), row.get("replicate_count", ""),
             row.get("error_value", ""), row.get("source_location", ""), import_run_id, utc_now()),
        )
        if compound_id:
            self._relation(connection, "direct_compound_tested_in_assay", "compound", compound_id, "assay", assay_id,
                           paper_id, "direct_pure_compound_assay", True, import_run_id)
        elif fraction_id:
            self._relation(connection, "fraction_tested_in_assay", "fraction", fraction_id, "assay", assay_id,
                           paper_id, "direct_fraction_assay", False, import_run_id)
        elif sample_id:
            self._relation(connection, "sample_tested_in_assay", "sample", sample_id, "assay", assay_id,
                           paper_id, "direct_sample_assay", False, import_run_id)
        identity = connection.execute("SELECT inchikey FROM compounds WHERE compound_id=?", (compound_id,)).fetchone() if compound_id else None
        pure_ready = bool(
            identity and identity["inchikey"] and row.get("activity_unit_normalized") and row.get("assay_method")
            and row.get("endpoint") and row.get("activity_value")
        )
        reason = "awaiting_human_source_review" if pure_ready else "requires_inchikey_normalized_unit_value_endpoint_and_method"
        self._admission(connection, "assay", assay_id, "compound_model", "hold", reason, import_run_id)
        self._admission(connection, "assay", assay_id, "mixture_model", "hold", "assay_requires_same_sample_composition", import_run_id)
        self._provenance(connection, row, "assay", assay_id, paper_id, import_run_id)

    def _import_content_row(self, connection: sqlite3.Connection, row: dict[str, str], import_run_id: str) -> None:
        paper_id, _doi = self._paper(connection, row, import_run_id)
        sample_label = row.get("sample_label") or row.get("analyte_name", "")
        sample_id = self._sample(connection, paper_id, sample_label, import_run_id)
        fraction_id = self._fraction(connection, paper_id, sample_id, sample_label, import_run_id) if row.get("fraction_id") else ""
        analyte = row.get("analyte_name", "")
        compound_id = self._compound(connection, row, analyte, import_run_id) if row.get("content_metric") == "compound_content" else ""
        source_content_id = row.get("content_id", "")
        content_id = stable_uuid(
            "content", paper_id,
            source_content_id or row.get("source_location", "") or row.get("table_id", ""),
            "" if source_content_id else row.get("table_row_index", ""),
            "" if source_content_id else row.get("table_column_index", ""),
            "" if source_content_id else analyte,
            "" if source_content_id else sample_label,
        )
        connection.execute(
            """
            INSERT OR IGNORE INTO contents(content_id,paper_id,sample_id,fraction_id,compound_id,analyte_name,
                                           content_metric,value_raw,value_normalized,unit_raw,unit_normalized,
                                           quantification_method,replicate_count,error_value,source_location,
                                           import_run_id,created_at_utc)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (content_id, paper_id, sample_id or None, fraction_id or None, compound_id or None, analyte,
             row.get("content_metric", ""), row.get("content_value_raw", ""),
             _number(row.get("content_value") or row.get("label_normalized")), row.get("content_unit_raw", ""),
             row.get("content_unit_normalized", ""), row.get("quantification_method", ""),
             row.get("replicate_count", ""), row.get("error_value", ""), row.get("source_location", ""), import_run_id, utc_now()),
        )
        self._relation(connection, "compound_measured_in_sample", "compound", compound_id, "sample", sample_id,
                       paper_id, "explicit_content_measurement", False, import_run_id)
        ready = bool(sample_id and compound_id and row.get("content_unit_normalized") and row.get("quantification_method"))
        reason = "awaiting_human_source_review" if ready else "requires_sample_compound_normalized_unit_and_method"
        self._admission(connection, "content", content_id, "mixture_model", "hold", reason, import_run_id)
        self._provenance(connection, row, "content", content_id, paper_id, import_run_id)

    def _build_cross_evidence_relations(self, connection: sqlite3.Connection) -> None:
        rows = connection.execute(
            """
            SELECT DISTINCT a.assay_id, s.spectrum_id, a.paper_id, a.compound_id
            FROM assays a JOIN spectra s ON s.paper_id=a.paper_id AND s.compound_id=a.compound_id
            WHERE a.compound_id IS NOT NULL AND a.activity_object='compound'
            """
        ).fetchall()
        for row in rows:
            import_run_id = connection.execute("SELECT import_run_id FROM assays WHERE assay_id=?", (row["assay_id"],)).fetchone()[0]
            self._relation(connection, "same_compound_ms_and_direct_activity", "spectrum", row["spectrum_id"],
                           "assay", row["assay_id"], row["paper_id"], "same_paper_same_compound", False, import_run_id)


def _truth(value: str) -> int:
    return int(str(value or "").strip().lower() in {"1", "true", "yes", "y"})


def _number(value: str) -> float | None:
    try:
        return float(str(value or "").strip())
    except (TypeError, ValueError):
        return None


def _mass_list(value: str) -> list[float]:
    masses: list[float] = []
    for item in str(value or "").replace(",", ";").split(";"):
        number = _number(item)
        if number is not None and number > 0:
            masses.append(number)
    return masses


_SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS schema_migrations(
  version INTEGER PRIMARY KEY, applied_at_utc TEXT NOT NULL, description TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS import_runs(
  import_run_id TEXT PRIMARY KEY, source_label TEXT NOT NULL, status TEXT NOT NULL,
  started_at_utc TEXT NOT NULL, completed_at_utc TEXT, source_hashes_json TEXT NOT NULL,
  error TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS files(
  file_id TEXT PRIMARY KEY, sha256 TEXT NOT NULL UNIQUE, original_path TEXT NOT NULL, file_name TEXT NOT NULL,
  file_format TEXT NOT NULL, bytes INTEGER NOT NULL, access_scope TEXT NOT NULL,
  redistribution_allowed INTEGER NOT NULL DEFAULT 0 CHECK(redistribution_allowed IN (0,1)),
  import_run_id TEXT NOT NULL REFERENCES import_runs(import_run_id), created_at_utc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS papers(
  paper_id TEXT PRIMARY KEY, doi TEXT UNIQUE, title TEXT NOT NULL DEFAULT '', journal TEXT NOT NULL DEFAULT '',
  year TEXT NOT NULL DEFAULT '', pmcid TEXT NOT NULL DEFAULT '', license_text TEXT NOT NULL DEFAULT '',
  commercial_use_allowed INTEGER NOT NULL DEFAULT 0 CHECK(commercial_use_allowed IN (0,1)),
  import_run_id TEXT NOT NULL REFERENCES import_runs(import_run_id), created_at_utc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS samples(
  sample_id TEXT PRIMARY KEY, paper_id TEXT NOT NULL REFERENCES papers(paper_id), label TEXT NOT NULL,
  normalized_label TEXT NOT NULL, matrix TEXT NOT NULL DEFAULT '', plant TEXT NOT NULL DEFAULT '',
  plant_part TEXT NOT NULL DEFAULT '', import_run_id TEXT NOT NULL REFERENCES import_runs(import_run_id),
  created_at_utc TEXT NOT NULL, UNIQUE(paper_id, normalized_label)
);
CREATE TABLE IF NOT EXISTS fractions(
  fraction_id TEXT PRIMARY KEY, paper_id TEXT NOT NULL REFERENCES papers(paper_id),
  sample_id TEXT REFERENCES samples(sample_id), label TEXT NOT NULL, normalized_label TEXT NOT NULL,
  import_run_id TEXT NOT NULL REFERENCES import_runs(import_run_id), created_at_utc TEXT NOT NULL,
  UNIQUE(paper_id, sample_id, normalized_label)
);
CREATE TABLE IF NOT EXISTS compounds(
  compound_id TEXT PRIMARY KEY, canonical_name TEXT NOT NULL, normalized_name TEXT NOT NULL,
  inchikey TEXT, smiles TEXT NOT NULL DEFAULT '', formula TEXT NOT NULL DEFAULT '', pubchem_cid TEXT NOT NULL DEFAULT '',
  identity_status TEXT NOT NULL, import_run_id TEXT NOT NULL REFERENCES import_runs(import_run_id),
  created_at_utc TEXT NOT NULL, updated_at_utc TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS compounds_inchikey_unique ON compounds(inchikey) WHERE inchikey IS NOT NULL AND inchikey<>'';
CREATE INDEX IF NOT EXISTS compounds_normalized_name_idx ON compounds(normalized_name);
CREATE TABLE IF NOT EXISTS compound_aliases(
  alias_id TEXT PRIMARY KEY, compound_id TEXT NOT NULL REFERENCES compounds(compound_id), alias TEXT NOT NULL,
  normalized_alias TEXT NOT NULL, source TEXT NOT NULL, created_at_utc TEXT NOT NULL,
  UNIQUE(compound_id, normalized_alias)
);
CREATE TABLE IF NOT EXISTS entity_redirects(
  old_entity_id TEXT PRIMARY KEY, canonical_entity_id TEXT NOT NULL, entity_type TEXT NOT NULL,
  reason TEXT NOT NULL, created_at_utc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS spectra(
  spectrum_id TEXT PRIMARY KEY, paper_id TEXT NOT NULL REFERENCES papers(paper_id),
  compound_id TEXT REFERENCES compounds(compound_id), precursor_mz REAL, adduct TEXT NOT NULL DEFAULT '',
  ion_mode TEXT NOT NULL DEFAULT '', rt_min REAL, collision_energy TEXT NOT NULL DEFAULT '',
  instrument TEXT NOT NULL DEFAULT '', spectrum_kind TEXT NOT NULL, standard_status TEXT NOT NULL,
  source_location TEXT NOT NULL DEFAULT '', import_run_id TEXT NOT NULL REFERENCES import_runs(import_run_id),
  created_at_utc TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS spectra_precursor_idx ON spectra(precursor_mz, ion_mode);
CREATE TABLE IF NOT EXISTS fragments(
  fragment_id TEXT PRIMARY KEY, spectrum_id TEXT NOT NULL REFERENCES spectra(spectrum_id) ON DELETE CASCADE,
  product_mz REAL NOT NULL, intensity REAL, ordinal INTEGER NOT NULL, created_at_utc TEXT NOT NULL,
  UNIQUE(spectrum_id, ordinal, product_mz)
);
CREATE INDEX IF NOT EXISTS fragments_mass_idx ON fragments(product_mz);
CREATE TABLE IF NOT EXISTS assays(
  assay_id TEXT PRIMARY KEY, paper_id TEXT NOT NULL REFERENCES papers(paper_id), sample_id TEXT REFERENCES samples(sample_id),
  fraction_id TEXT REFERENCES fractions(fraction_id), compound_id TEXT REFERENCES compounds(compound_id),
  activity_object TEXT NOT NULL, subject TEXT NOT NULL DEFAULT '', endpoint TEXT NOT NULL, endpoint_raw TEXT NOT NULL DEFAULT '',
  value_raw TEXT NOT NULL DEFAULT '', value_normalized REAL, unit_raw TEXT NOT NULL DEFAULT '', unit_normalized TEXT NOT NULL DEFAULT '',
  value_relation TEXT NOT NULL DEFAULT '', target_id TEXT NOT NULL DEFAULT '', assay_target TEXT NOT NULL DEFAULT '',
  assay_method TEXT NOT NULL DEFAULT '', reaction_time TEXT NOT NULL DEFAULT '', sample_concentration TEXT NOT NULL DEFAULT '',
  positive_control TEXT NOT NULL DEFAULT '', replicate_count TEXT NOT NULL DEFAULT '', error_value TEXT NOT NULL DEFAULT '',
  source_location TEXT NOT NULL DEFAULT '', import_run_id TEXT NOT NULL REFERENCES import_runs(import_run_id), created_at_utc TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS assays_endpoint_idx ON assays(endpoint, activity_object);
CREATE TABLE IF NOT EXISTS contents(
  content_id TEXT PRIMARY KEY, paper_id TEXT NOT NULL REFERENCES papers(paper_id), sample_id TEXT REFERENCES samples(sample_id),
  fraction_id TEXT REFERENCES fractions(fraction_id), compound_id TEXT REFERENCES compounds(compound_id),
  analyte_name TEXT NOT NULL, content_metric TEXT NOT NULL, value_raw TEXT NOT NULL DEFAULT '', value_normalized REAL,
  unit_raw TEXT NOT NULL DEFAULT '', unit_normalized TEXT NOT NULL DEFAULT '', quantification_method TEXT NOT NULL DEFAULT '',
  replicate_count TEXT NOT NULL DEFAULT '', error_value TEXT NOT NULL DEFAULT '', source_location TEXT NOT NULL DEFAULT '',
  import_run_id TEXT NOT NULL REFERENCES import_runs(import_run_id), created_at_utc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS relations(
  relation_id TEXT PRIMARY KEY, relation_type TEXT NOT NULL, source_entity_type TEXT NOT NULL,
  source_entity_id TEXT NOT NULL, target_entity_type TEXT NOT NULL, target_entity_id TEXT NOT NULL,
  paper_id TEXT REFERENCES papers(paper_id), evidence_level TEXT NOT NULL,
  causal_claim_allowed INTEGER NOT NULL DEFAULT 0 CHECK(causal_claim_allowed IN (0,1)),
  import_run_id TEXT NOT NULL REFERENCES import_runs(import_run_id), created_at_utc TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS relations_source_idx ON relations(source_entity_type, source_entity_id);
CREATE INDEX IF NOT EXISTS relations_target_idx ON relations(target_entity_type, target_entity_id);
CREATE TABLE IF NOT EXISTS provenance(
  provenance_id TEXT PRIMARY KEY, entity_type TEXT NOT NULL, entity_id TEXT NOT NULL,
  paper_id TEXT REFERENCES papers(paper_id), source_file TEXT NOT NULL DEFAULT '', source_sha256 TEXT NOT NULL DEFAULT '',
  source_location TEXT NOT NULL DEFAULT '', source_raw TEXT NOT NULL DEFAULT '', extraction_method TEXT NOT NULL DEFAULT '',
  extraction_model TEXT NOT NULL DEFAULT '', access_scope TEXT NOT NULL, redistribution_allowed INTEGER NOT NULL DEFAULT 0,
  import_run_id TEXT NOT NULL REFERENCES import_runs(import_run_id), created_at_utc TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS provenance_entity_idx ON provenance(entity_type, entity_id);
CREATE TABLE IF NOT EXISTS reviews(
  review_id TEXT PRIMARY KEY, entity_type TEXT NOT NULL, entity_id TEXT NOT NULL, purpose TEXT NOT NULL,
  decision TEXT NOT NULL CHECK(decision IN ('accepted','rejected','hold')), reviewer TEXT NOT NULL,
  note TEXT NOT NULL DEFAULT '', reviewed_at_utc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS admissions(
  entity_type TEXT NOT NULL, entity_id TEXT NOT NULL, purpose TEXT NOT NULL,
  decision TEXT NOT NULL CHECK(decision IN ('admitted','rejected','hold')),
  block_reason TEXT NOT NULL DEFAULT '', review_id TEXT REFERENCES reviews(review_id),
  import_run_id TEXT REFERENCES import_runs(import_run_id), updated_at_utc TEXT NOT NULL,
  PRIMARY KEY(entity_type, entity_id, purpose)
);
"""
