from __future__ import annotations

import argparse
import json
from pathlib import Path

from .evidence_store import EvidenceStore
from .model_package import export_model_package


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="PlantMS EvidenceStore administration")
    parser.add_argument("--database", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("summary")
    commands.add_parser("audit")
    commands.add_parser("recompute-admissions")
    backup = commands.add_parser("backup")
    backup.add_argument("--reason", default="manual")
    restore = commands.add_parser("restore")
    restore.add_argument("backup_path", type=Path)
    migrate = commands.add_parser("migrate-csv")
    migrate.add_argument("--ms", type=Path)
    migrate.add_argument("--activity", type=Path)
    migrate.add_argument("--content", type=Path)
    migrate.add_argument("--source-label", default="legacy_csv_migration")
    package = commands.add_parser("export-model-package")
    package.add_argument("out_dir", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    store = EvidenceStore(args.database)
    if args.command == "summary":
        result = store.summary()
    elif args.command == "audit":
        result = store.integrity_audit()
    elif args.command == "recompute-admissions":
        result = {"status": "complete", "updated": store.recompute_admissions(), "summary": store.summary()}
    elif args.command == "backup":
        path = store.backup(args.reason)
        result = {"status": "complete", "backup": str(path or "")}
    elif args.command == "restore":
        safety_backup = store.restore(args.backup_path)
        result = {"status": "complete", "restored_from": str(args.backup_path), "safety_backup": str(safety_backup)}
    elif args.command == "migrate-csv":
        result = store.import_csv_evidence(
            ms_path=args.ms, activity_path=args.activity, content_path=args.content,
            source_label=args.source_label,
        ).to_dict()
        result["integrity_audit"] = store.integrity_audit()
    elif args.command == "export-model-package":
        result = export_model_package(store, args.out_dir)
    else:
        raise RuntimeError(args.command)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
