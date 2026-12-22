from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path


def audit_release_layout(root: Path) -> dict[str, object]:
    """Reject known development/user-data payloads, without reading their data.

    Runtime resources (including reference spectra) remain allowed. This is a
    packaging boundary check, not a license, malware or secret-content audit.
    """
    root = Path(root).resolve()
    forbidden = {".git",".pytest_cache",".venv","venv","build","audit","tests",
                 "workspace","runs","knowledge_base","fulltext_repository",
                 "outputs","output","staging","downloads","config.json","credentials.json",".env"}
    violations: list[dict[str,str]] = []
    def unreadable(exc: OSError) -> None:
        violations.append(dict(path="<unreadable>",reason="unreadable_directory"))
    for directory,folders,files in os.walk(root,followlinks=False,onerror=unreadable):
        base = Path(directory)
        for name in list(folders)+files:
            path = base/name
            relative = path.relative_to(root)
            parts = tuple(part.casefold() for part in relative.parts)
            linked = path.is_symlink() or (hasattr(path,"is_junction") and path.is_junction())
            app_payload = len(parts)==1 or parts[:2]==("_internal","skill") and len(parts)==3
            raw_sample = name.casefold().endswith((".wiff",".wiff.scan",".mzml"))
            if linked or (app_payload and name.casefold() in forbidden) or raw_sample:
                violations.append(dict(path=relative.as_posix(),reason=("linked_payload" if linked else
                    "raw_sample_payload" if raw_sample else "development_or_user_data_payload")))
                if name in folders:
                    folders.remove(name)
    return dict(policy="runtime_only_release_v1",status="passed" if not violations else "blocked",violations=violations)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_release_manifest(root: Path, version: str) -> dict[str, object]:
    root = Path(root).resolve()
    manifest_path = root / "release-manifest.json"
    audit = audit_release_layout(root)
    if audit["status"] != "passed":
        raise ValueError(f"安装包包含开发文件、用户数据或链接，拒绝发布：{audit['violations']}")
    files = [path for path in root.rglob("*") if path.is_file() and path != manifest_path]
    rows = [
        {"path": path.relative_to(root).as_posix(), "bytes": path.stat().st_size, "sha256": sha256(path)}
        for path in sorted(files, key=lambda value: value.relative_to(root).as_posix().casefold())
    ]
    payload: dict[str, object] = {
        "schema_version": 1, "application": "PlantMS Studio", "version": version,
        "generated_utc": datetime.now(timezone.utc).isoformat(), "layout": "onedir",
        "third_party_ms_tools_included": False, "file_count": len(rows),
        "total_bytes": sum(int(row["bytes"]) for row in rows), "files": rows,
        "packaging_policy": audit,
    }
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=root, delete=False, suffix=".tmp") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        temporary = Path(handle.name)
    temporary.replace(manifest_path)
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("--version", required=True)
    args = parser.parse_args(argv)
    print(json.dumps(build_release_manifest(args.root, args.version), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
