#!/usr/bin/env python
"""Download DOI-linked literature supplements from audited article-page manifests."""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import mimetypes
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from build_private_literature_ms_library import ensure_private_output_path


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._")[:210] or "supplement"


def atomic_json(path: Path, payload: Any) -> None:
    temp = path.with_suffix(path.suffix + f".{os.getpid()}.{time.time_ns()}.tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    last_error: OSError | None = None
    for attempt in range(6):
        try:
            temp.replace(path)
            return
        except OSError as exc:
            last_error = exc
            time.sleep(0.1 * (attempt + 1))
    temp.unlink(missing_ok=True)
    if last_error is not None:
        raise last_error


def load_article_rows(paths: list[Path]) -> list[dict[str, Any]]:
    rows: dict[int, dict[str, Any]] = {}
    for path in sorted(paths):
        try:
            payload = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(payload, list):
            continue
        for row in payload:
            if not isinstance(row, dict) or not isinstance(row.get("queue_index"), int):
                continue
            current = rows.get(row["queue_index"])
            if current is None or len(row.get("supplementary_links", [])) >= len(current.get("supplementary_links", [])):
                rows[row["queue_index"]] = row
    return [rows[index] for index in sorted(rows)]


def build_queue(article_rows: list[dict[str, Any]], out_dir: Path) -> list[dict[str, Any]]:
    queue: list[dict[str, Any]] = []
    seen: set[str] = set()
    for article in article_rows:
        for offset, link in enumerate(article.get("supplementary_links", []), 1):
            if not isinstance(link, dict):
                continue
            url = str(link.get("url", "")).strip()
            if not url or url in seen:
                continue
            seen.add(url)
            source_name = str(link.get("filename", "") or url.rsplit("/", 1)[-1].split("?", 1)[0])
            suffix = Path(source_name).suffix.lower()
            if not suffix or len(suffix) > 8:
                suffix = mimetypes.guess_extension(mimetypes.guess_type(url)[0] or "") or ".bin"
            local_name = safe_name(f"{article.get('doi', '')}__{offset:02d}__{Path(source_name).stem}") + suffix
            queue.append(
                {
                    "queue_index": article.get("queue_index"),
                    "doi": article.get("doi", ""),
                    "primary_category": article.get("primary_category", ""),
                    "paper_title": article.get("title", ""),
                    "journal": article.get("journal", ""),
                    "article_url": article.get("final_url", ""),
                    "source_url": url,
                    "source_text": link.get("text", ""),
                    "local_path": str(out_dir / local_name),
                    "distribution_scope": "user_private_local_only",
                    "bundled_distribution_allowed": False,
                }
            )
    return queue


def download_one(row: dict[str, Any], timeout: int, attempts: int) -> dict[str, Any]:
    result = dict(row)
    path = Path(result["local_path"])
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file() and path.stat().st_size > 0:
        result.update(status="complete_cached", size_bytes=path.stat().st_size, sha256=sha256(path), content_type="")
        return result
    normalized_url = urllib.parse.quote(
        str(result["source_url"]),
        safe=":/?&=%#[]@!$'()*+,;",
    )
    request = urllib.request.Request(
        normalized_url,
        headers={"User-Agent": "PlantMS-LiteratureSupplementAudit/1.0"},
    )
    last_error = ""
    for attempt in range(1, attempts + 1):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                payload = response.read()
                content_type = response.headers.get_content_type()
            if not payload:
                raise RuntimeError("empty_response")
            head = payload[:4096].lower()
            if b"captcha" in head or b"access denied" in head or b"challenge-platform" in head:
                raise RuntimeError("access_challenge_response")
            temp = path.with_suffix(path.suffix + ".part")
            temp.write_bytes(payload)
            temp.replace(path)
            result.update(
                status="complete_downloaded",
                size_bytes=len(payload),
                sha256=hashlib.sha256(payload).hexdigest(),
                content_type=content_type,
                attempts=attempt,
            )
            return result
        except (OSError, urllib.error.URLError, RuntimeError, ValueError, http.client.HTTPException) as exc:
            last_error = f"{type(exc).__name__}:{exc}"[:240]
            if attempt < attempts:
                time.sleep(min(2 ** (attempt - 1), 4))
    result.update(status="blocked_download_failed", size_bytes=0, sha256="", content_type="", attempts=attempts, reason=last_error)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--article-manifests", nargs="+", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--timeout", type=int, default=60)
    parser.add_argument("--attempts", type=int, default=3)
    args = parser.parse_args()

    ensure_private_output_path(args.out_dir)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    article_rows = load_article_rows(args.article_manifests)
    queue = build_queue(article_rows, args.out_dir)
    manifest_path = args.out_dir.parent / "supplementary_download_manifest.json"
    results: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=max(1, min(args.workers, 12))) as executor:
        futures = {executor.submit(download_one, row, args.timeout, args.attempts): row for row in queue}
        for future in as_completed(futures):
            results.append(future.result())
            results.sort(key=lambda row: (int(row.get("queue_index", 0)), str(row.get("source_url", ""))))
            atomic_json(
                manifest_path,
                {
                    "schema_version": 1,
                    "status": "in_progress",
                    "article_rows_audited": len(article_rows),
                    "attachments_discovered": len(queue),
                    "files": results,
                },
            )
    completed = [row for row in results if str(row.get("status", "")).startswith("complete")]
    payload = {
        "schema_version": 1,
        "status": "complete_supplement_download" if len(completed) == len(queue) else "usable_partial_supplement_download_blocks",
        "article_rows_audited": len(article_rows),
        "attachments_discovered": len(queue),
        "attachments_downloaded_or_cached": len(completed),
        "attachments_blocked": len(queue) - len(completed),
        "total_bytes": sum(int(row.get("size_bytes", 0)) for row in completed),
        "distribution_scope": "user_private_local_only",
        "bundled_distribution_allowed": False,
        "files": results,
    }
    atomic_json(manifest_path, payload)
    print(json.dumps({key: value for key, value in payload.items() if key != "files"}, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
