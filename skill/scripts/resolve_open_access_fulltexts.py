#!/usr/bin/env python
"""Resolve DOI queues to explicit open-access PDF URLs via Semantic Scholar."""

from __future__ import annotations

import argparse
import csv
import json
import re
import time
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any


API_URL = (
    "https://api.semanticscholar.org/graph/v1/paper/batch"
    "?fields=paperId,title,externalIds,openAccessPdf,isOpenAccess,url,venue,year"
)


def normalize_doi(value: str) -> str:
    text = str(value or "").strip().lower()
    text = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", text)
    return text.rstrip(".,; )]}")


def read_queue(path: Path) -> dict[str, dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        rows = list(csv.DictReader(handle))
    return {
        normalize_doi(row.get("doi", "")): row
        for row in rows
        if normalize_doi(row.get("doi", ""))
    }


def read_completed_dois(path: Path | None) -> set[str]:
    if not path or not path.exists():
        return set()
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return {
            normalize_doi(row.get("doi", ""))
            for row in csv.DictReader(handle)
            if row.get("status", "").startswith("complete_open_fulltext")
            and normalize_doi(row.get("doi", ""))
        }


def fetch_batch(dois: list[str], timeout: int) -> list[dict[str, Any] | None]:
    request = urllib.request.Request(
        API_URL,
        data=json.dumps({"ids": [f"DOI:{doi}" for doi in dois]}).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "User-Agent": "PlantMS-Studio/0.15 open-access-resolver",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as handle:
        return list(json.load(handle))


def resolve_rows(
    queue: dict[str, dict[str, str]],
    payload: list[dict[str, Any] | None],
    dois: list[str],
) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for requested_doi, item in zip(dois, payload, strict=False):
        item = item or {}
        external = item.get("externalIds") or {}
        resolved_doi = normalize_doi(external.get("DOI") or requested_doi)
        oa = item.get("openAccessPdf") or {}
        pdf_url = str(oa.get("url") or "").strip()
        is_open = bool(item.get("isOpenAccess")) and bool(pdf_url)
        source_row = queue.get(requested_doi, {})
        rows.append(
            {
                "doi": requested_doi,
                "resolved_doi": resolved_doi,
                "primary_category": source_row.get("primary_category", ""),
                "title": str(item.get("title") or source_row.get("title") or ""),
                "journal": str(item.get("venue") or source_row.get("journal") or ""),
                "year": str(item.get("year") or source_row.get("year") or ""),
                "semantic_scholar_paper_id": str(item.get("paperId") or ""),
                "semantic_scholar_url": str(item.get("url") or ""),
                "is_open_access": "true" if is_open else "false",
                "open_pdf_url": pdf_url if is_open else "",
                "open_pdf_status": str(oa.get("status") or ""),
                "open_pdf_license": str(oa.get("license") or ""),
                "status": "complete_open_pdf_resolved" if is_open else "blocked_no_explicit_open_pdf",
                "distribution_scope": "user_private_local_only",
            }
        )
    return rows


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    fields = list(rows[0]) if rows else ["doi", "status"]
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--queue", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--skip-resolution", type=Path)
    parser.add_argument("--batch-size", type=int, default=500)
    parser.add_argument("--timeout", type=int, default=60)
    parser.add_argument("--sleep-sec", type=float, default=0.2)
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    queue = read_queue(args.queue)
    completed = read_completed_dois(args.skip_resolution)
    pending = [doi for doi in sorted(queue) if doi not in completed]
    rows: list[dict[str, str]] = []
    errors: list[dict[str, str]] = []
    batch_size = min(500, max(1, args.batch_size))
    for offset in range(0, len(pending), batch_size):
        batch = pending[offset : offset + batch_size]
        try:
            payload = fetch_batch(batch, args.timeout)
            rows.extend(resolve_rows(queue, payload, batch))
        except Exception as exc:  # noqa: BLE001 - persisted in manifest.
            errors.append({"offset": str(offset), "count": str(len(batch)), "error": type(exc).__name__})
            rows.extend(
                {
                    "doi": doi,
                    "resolved_doi": "",
                    "primary_category": queue[doi].get("primary_category", ""),
                    "title": queue[doi].get("title", ""),
                    "journal": queue[doi].get("journal", ""),
                    "year": queue[doi].get("year", ""),
                    "semantic_scholar_paper_id": "",
                    "semantic_scholar_url": "",
                    "is_open_access": "false",
                    "open_pdf_url": "",
                    "open_pdf_status": "",
                    "open_pdf_license": "",
                    "status": f"blocked_resolution_error_{type(exc).__name__}",
                    "distribution_scope": "user_private_local_only",
                }
                for doi in batch
            )
        time.sleep(max(0.0, args.sleep_sec))

    path = args.out_dir / "open_access_resolution.csv"
    write_csv(path, rows)
    article_manifest = [
        {
            "queue_index": index,
            "doi": row["doi"],
            "title": row["title"],
            "journal": row["journal"],
            "year": row["year"],
            "final_url": row["semantic_scholar_url"],
            "primary_category": row["primary_category"],
            "supplementary_links": [
                {
                    "text": "Open-access full-text PDF",
                    "url": row["open_pdf_url"],
                    "filename": f"{row['doi'].replace('/', '_')}__fulltext.pdf",
                }
            ],
        }
        for index, row in enumerate(rows)
        if row["status"] == "complete_open_pdf_resolved"
    ]
    article_manifest_path = args.out_dir / "open_pdf_article_manifest.json"
    article_manifest_path.write_text(
        json.dumps(article_manifest, ensure_ascii=True, indent=2) + "\n",
        encoding="utf-8",
    )
    status_counts = Counter(row["status"] for row in rows)
    class_open_counts = Counter(
        row["primary_category"] for row in rows if row["status"] == "complete_open_pdf_resolved"
    )
    manifest = {
        "schema_version": 1,
        "status": "complete_open_access_resolution" if not errors else "usable_partial_resolution_errors",
        "queue_dois": len(queue),
        "skipped_existing_open_fulltext_dois": len(completed & set(queue)),
        "resolution_dois_requested": len(pending),
        "explicit_open_pdf_count": status_counts.get("complete_open_pdf_resolved", 0),
        "status_counts": dict(status_counts),
        "open_pdf_counts_by_primary_category": dict(class_open_counts),
        "errors": errors,
        "resolution_csv": str(path),
        "open_pdf_article_manifest": str(article_manifest_path),
        "hard_statement": "Only explicit openAccessPdf URLs are emitted; closed papers and missing URLs are not guessed.",
    }
    (args.out_dir / "open_access_resolution_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=True, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(manifest, ensure_ascii=True, indent=2))
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
