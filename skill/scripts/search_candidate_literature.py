#!/usr/bin/env python
"""Search CrossRef for candidate-specific LC-MS/MS literature without promoting identities."""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def read_json(path: Path | None) -> dict[str, Any]:
    if not path or not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def first(row: dict[str, str], names: list[str]) -> str:
    for name in names:
        if str(row.get(name, "")).strip():
            return str(row[name]).strip()
    return ""


def candidate_name(row: dict[str, str]) -> str:
    return first(row, ["assigned_conservative_name", "refined_compound_name", "initial_annotation"])


def searchable_name(value: str) -> bool:
    text = value.strip().lower()
    return bool(text) and not any(token in text for token in ["unknown feature", "unknown ms2-linked", "unidentified"])


def normalize_doi(value: str) -> str:
    text = value.strip().lower()
    text = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", text)
    return text.rstrip(".,; ")


def opener() -> urllib.request.OpenerDirector:
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or ""
    handlers = [urllib.request.ProxyHandler({"http": proxy, "https": proxy})] if proxy else []
    return urllib.request.build_opener(*handlers)


def fetch_crossref(query: str, rows: int, op: urllib.request.OpenerDirector, mailto: str) -> list[dict[str, Any]]:
    params = {"query.bibliographic": query, "rows": str(rows), "select": "DOI,title,container-title,published,author,URL,type"}
    if mailto:
        params["mailto"] = mailto
    url = "https://api.crossref.org/works?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers={"User-Agent": "PlantMS-Studio/0.6 (candidate literature evidence)"})
    with op.open(request, timeout=30) as handle:
        payload = json.load(handle)
    return list(payload.get("message", {}).get("items", []))


def year_of(item: dict[str, Any]) -> str:
    parts = item.get("published", {}).get("date-parts", [])
    return str(parts[0][0]) if parts and parts[0] else ""


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    fields = [
        "feature_id", "candidate_name", "plant", "plant_part", "query", "doi", "doi_url",
        "title", "journal", "year", "publisher_url", "source", "literature_match_status",
        "evidence_use", "chemical_evidence_extracted",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidates", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--route", type=Path)
    parser.add_argument("--online", action="store_true")
    parser.add_argument("--max-candidates", type=int, default=50)
    parser.add_argument("--results-per-candidate", type=int, default=3)
    parser.add_argument("--sleep-sec", type=float, default=0.25)
    parser.add_argument("--mailto", default=os.environ.get("CROSSREF_MAILTO", ""))
    args = parser.parse_args()

    route = read_json(args.route)
    plant = str(route.get("plant") or route.get("plant_code") or "").strip()
    plant_part = str(route.get("plant_part") or route.get("part") or "").strip()
    candidates = []
    seen_names: set[str] = set()
    for row in read_csv(args.candidates):
        name = candidate_name(row)
        key = name.lower()
        if not searchable_name(name) or key in seen_names:
            continue
        seen_names.add(key)
        candidates.append((row, name))
        if len(candidates) >= args.max_candidates:
            break

    results: list[dict[str, str]] = []
    errors: list[dict[str, str]] = []
    if args.online:
        op = opener()
        for row, name in candidates:
            query = " ".join(part for part in [name, plant, plant_part, "LC-MS/MS"] if part)
            try:
                items = fetch_crossref(query, args.results_per_candidate, op, args.mailto)
            except Exception as exc:
                errors.append({"candidate_name": name, "error": type(exc).__name__})
                continue
            seen_dois: set[str] = set()
            for item in items:
                doi = normalize_doi(str(item.get("DOI") or ""))
                if not doi or doi in seen_dois:
                    continue
                seen_dois.add(doi)
                title = " ".join(item.get("title") or [])
                journal = " ".join(item.get("container-title") or [])
                results.append(
                    {
                        "feature_id": first(row, ["feature_id", "id"]),
                        "candidate_name": name,
                        "plant": plant,
                        "plant_part": plant_part,
                        "query": query,
                        "doi": doi,
                        "doi_url": f"https://doi.org/{doi}",
                        "title": title,
                        "journal": journal,
                        "year": year_of(item),
                        "publisher_url": str(item.get("URL") or ""),
                        "source": "CrossRef",
                        "literature_match_status": "discovery_result_pending_chemical_evidence_extraction",
                        "evidence_use": "literature_discovery_only_not_identity_proof",
                        "chemical_evidence_extracted": "false",
                    }
                )
            time.sleep(max(args.sleep_sec, 0.0))

    args.out_dir.mkdir(parents=True, exist_ok=True)
    output = args.out_dir / "candidate_literature_matches.csv"
    write_csv(output, results)
    if not args.online:
        status = "not_used_optional_online_disabled"
    elif errors and not results:
        status = "blocked_external_source_unavailable"
    elif errors:
        status = "usable_partial_query_errors"
    else:
        status = "complete_literature_discovery"
    manifest = {
        "status": status,
        "online_enabled": args.online,
        "candidate_queries": len(candidates),
        "result_rows": len(results),
        "query_errors": errors,
        "hard_statement": "CrossRef discovery results are not chemical identity evidence until paper-specific LC-MS/MS fields are extracted.",
        "output": str(output),
    }
    (args.out_dir / "candidate_literature_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=True, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(manifest, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
