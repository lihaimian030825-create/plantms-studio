#!/usr/bin/env python
"""Build unique DOI queues for targeted plant LC-MS/MS literature review."""

from __future__ import annotations

import argparse
import csv
import html
import json
import os
import re
import time
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable


CLASS_ORDER = ("anthocyanin", "phenolic_acid", "flavonoid")
CLASS_LABELS = {
    "flavonoid": "flavonoid",
    "anthocyanin": "anthocyanin",
    "phenolic_acid": "phenolic acid",
}
SEARCH_QUERIES = {
    "flavonoid": (
        "LC-MS/MS flavonoid plant",
        "UHPLC tandem mass spectrometry flavonoid glycosides",
        "QTOF MS flavonol flavone plant",
        "LC-HRMS flavanone isoflavone phytochemical",
    ),
    "anthocyanin": (
        "LC-MS/MS anthocyanin plant",
        "UHPLC tandem mass spectrometry anthocyanin glycosides",
        "QTOF MS anthocyanins berry fruit",
        "LC-HRMS cyanidin delphinidin malvidin",
        "LC-MS/MS cyanidin glycosides",
        "LC-MS/MS delphinidin glycosides",
        "LC-MS/MS pelargonidin glycosides",
        "LC-MS/MS peonidin petunidin glycosides",
        "LC-MS/MS malvidin grape wine",
        "UHPLC-MS anthocyanins blueberry blackberry",
        "tandem mass spectrometry anthocyanins black rice purple corn",
        "HPLC-MS anthocyanin pigments fruit vegetables",
        "mass spectrometry acylated anthocyanins plant",
        "anthocyanin tandem mass spectrometry wine grape",
        "anthocyanidin LC-MS plant pigments",
        "LC-MS anthocyanin metabolite profiling fruit",
        "HPLC-MS/MS anthocyanins flowers leaves",
    ),
    "phenolic_acid": (
        "LC-MS/MS phenolic acids plant",
        "UHPLC tandem mass spectrometry hydroxycinnamic acids",
        "QTOF MS chlorogenic caffeoylquinic acids",
        "LC-HRMS caffeic ferulic gallic acid plant",
    ),
}
CLASS_PATTERNS = {
    "flavonoid": re.compile(
        r"\bflavonoid|\bflavonol|\bflavone|\bflavanone|\bflavanol|\bisoflavon|"
        r"\bquercetin|\bkaempferol|\bluteolin|\bapigenin|\bmyricetin|\brutin",
        re.I,
    ),
    "anthocyanin": re.compile(
        r"\banthocyan|\bcyanidin|\bdelphinidin|\bpelargonidin|\bpeonidin|"
        r"\bpetunidin|\bmalvidin",
        re.I,
    ),
    "phenolic_acid": re.compile(
        r"\bphenolic acid|\bhydroxycinnam|\bhydroxybenzo|\bchlorogenic|"
        r"\bcaffeoylquinic|\bcaffeic acid|\bferulic acid|\bp[- ]?coumaric|"
        r"\bgallic acid|\bprotocatechuic|\bsinapic acid",
        re.I,
    ),
}
MS_PATTERN = re.compile(
    r"\b(?:lc|hplc|uplc|uhplc)[- /]?(?:esi[- /]?)?(?:hr)?ms(?:/ms|\^?n)?\b|"
    r"mass spectrom|\btandem mass|\bq[- ]?tof\b|\borbitrap\b|\bms/ms\b|\bms\^?n\b",
    re.I,
)
PREFERRED_JOURNALS = {
    "food chemistry": 50,
    "journal of agricultural and food chemistry": 45,
    "food research international": 40,
    "phytochemistry": 38,
    "journal of chromatography a": 36,
    "phytochemical analysis": 36,
    "analytical and bioanalytical chemistry": 32,
    "metabolites": 25,
}


def normalize_doi(value: str) -> str:
    text = str(value or "").strip().lower()
    text = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", text)
    return text.rstrip(".,; )]}")


def clean_text(value: Any) -> str:
    if isinstance(value, list):
        value = " ".join(str(part) for part in value if part)
    text = html.unescape(re.sub(r"<[^>]+>", " ", str(value or "")))
    return re.sub(r"\s+", " ", text).strip()


def publication_year(item: dict[str, Any]) -> str:
    for field in ("published-print", "published-online", "published", "issued"):
        value = item.get(field)
        parts = value.get("date-parts", []) if isinstance(value, dict) else []
        if parts and parts[0]:
            return str(parts[0][0])
    return ""


def author_text(item: dict[str, Any]) -> str:
    names = []
    for author in item.get("author", []) or []:
        family = clean_text(author.get("family"))
        given = clean_text(author.get("given"))
        if family or given:
            names.append(", ".join(part for part in (family, given) if part))
    return "; ".join(names)


def fetch_crossref(
    opener: urllib.request.OpenerDirector,
    query: str,
    rows: int,
    mailto: str,
) -> list[dict[str, Any]]:
    params = {
        "query.bibliographic": query,
        "filter": "type:journal-article",
        "rows": str(min(max(rows, 20), 1000)),
        "sort": "relevance",
        "order": "desc",
        "select": "DOI,title,container-title,published,author,URL,type,abstract,publisher,link",
    }
    if mailto:
        params["mailto"] = mailto
    request = urllib.request.Request(
        "https://api.crossref.org/works?" + urllib.parse.urlencode(params),
        headers={"User-Agent": "PlantMS-Studio/0.15 targeted-literature-queue"},
    )
    with opener.open(request, timeout=45) as handle:
        payload = json.load(handle)
    return list(payload.get("message", {}).get("items", []))


def read_excluded_dois(paths: Iterable[Path]) -> set[str]:
    dois: set[str] = set()
    for path in paths:
        if not path.exists():
            continue
        if path.suffix.lower() == ".csv":
            with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
                for row in csv.DictReader(handle):
                    doi = normalize_doi(row.get("doi") or row.get("source_doi") or "")
                    if doi:
                        dois.add(doi)
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for match in re.findall(r"10\.\d{4,9}/[-._;()/:a-z0-9]+", text, flags=re.I):
            doi = normalize_doi(match)
            if doi:
                dois.add(doi)
    return dois


def read_seed_candidates(paths: Iterable[Path]) -> dict[str, dict[str, Any]]:
    candidates: dict[str, dict[str, Any]] = {}
    for path in paths:
        if not path.exists():
            continue
        with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
            for row in csv.DictReader(handle):
                doi = normalize_doi(row.get("doi") or "")
                primary = str(row.get("primary_category") or "").strip()
                if not doi or primary not in CLASS_LABELS:
                    continue
                eligible = {
                    value for value in str(row.get("eligible_categories") or primary).split(";")
                    if value in CLASS_LABELS
                }
                if not eligible:
                    eligible = {primary}
                hits = {
                    "flavonoid": int(row.get("flavonoid_hits") or (1 if "flavonoid" in eligible else 0)),
                    "anthocyanin": int(row.get("anthocyanin_hits") or (1 if "anthocyanin" in eligible else 0)),
                    "phenolic_acid": int(row.get("phenolic_acid_hits") or (1 if "phenolic_acid" in eligible else 0)),
                }
                candidates[doi] = {
                    "doi": doi,
                    "doi_url": row.get("doi_url") or f"https://doi.org/{doi}",
                    "title": row.get("title") or "",
                    "journal": row.get("journal") or "",
                    "year": row.get("year") or "",
                    "authors": row.get("authors") or "",
                    "publisher": row.get("publisher") or "",
                    "publisher_url": row.get("publisher_url") or "",
                    "query_classes": set(eligible),
                    "search_queries": {
                        value.strip() for value in str(row.get("search_queries") or "seed_queue").split(";")
                        if value.strip()
                    },
                    "class_hits": hits,
                    "ms_hits": int(row.get("ms_hits") or 1),
                    "selection_tier": row.get("selection_tier") or "metadata_ms_and_class",
                    "selection_score": int(row.get("selection_score") or 0),
                }
    return candidates


def class_hits(text: str) -> dict[str, int]:
    return {name: len(pattern.findall(text)) for name, pattern in CLASS_PATTERNS.items()}


def journal_priority(journal: str) -> int:
    normalized = re.sub(r"[^a-z0-9]+", " ", journal.lower()).strip()
    return PREFERRED_JOURNALS.get(normalized, 0)


def candidate_from_item(item: dict[str, Any], query_class: str, query: str) -> dict[str, Any] | None:
    doi = normalize_doi(item.get("DOI") or "")
    title = clean_text(item.get("title"))
    abstract = clean_text(item.get("abstract"))
    if not doi or not title:
        return None
    text = f"{title} {abstract}"
    hits = class_hits(text)
    ms_hits = len(MS_PATTERN.findall(text))
    if hits[query_class] == 0 or ms_hits == 0:
        return None
    journal = clean_text(item.get("container-title"))
    year = publication_year(item)
    title_hits = class_hits(title)
    title_ms_hits = len(MS_PATTERN.findall(title))
    evidence_tier = (
        "title_ms_and_class"
        if title_hits[query_class] and title_ms_hits
        else "metadata_ms_and_class"
    )
    score = (
        journal_priority(journal)
        + min(30, hits[query_class] * 8)
        + min(20, ms_hits * 5)
        + (20 if evidence_tier == "title_ms_and_class" else 0)
        + (5 if year.isdigit() and int(year) >= 2018 else 0)
    )
    return {
        "doi": doi,
        "doi_url": f"https://doi.org/{doi}",
        "title": title,
        "journal": journal,
        "year": year,
        "authors": author_text(item),
        "publisher": clean_text(item.get("publisher")),
        "publisher_url": clean_text(item.get("URL")),
        "query_classes": {query_class},
        "search_queries": {query},
        "class_hits": hits,
        "ms_hits": ms_hits,
        "selection_tier": evidence_tier,
        "selection_score": score,
    }


def merge_candidate(existing: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    existing["query_classes"].update(incoming["query_classes"])
    existing["search_queries"].update(incoming["search_queries"])
    for name, value in incoming["class_hits"].items():
        existing["class_hits"][name] = max(existing["class_hits"].get(name, 0), value)
    if incoming["selection_score"] > existing["selection_score"]:
        preserved_classes = existing["query_classes"]
        preserved_queries = existing["search_queries"]
        existing.update(incoming)
        existing["query_classes"] = preserved_classes
        existing["search_queries"] = preserved_queries
    return existing


def eligible_classes(candidate: dict[str, Any]) -> set[str]:
    return {
        name
        for name in CLASS_LABELS
        if candidate["class_hits"].get(name, 0) > 0 and name in candidate["query_classes"]
    }


def allocate_quotas(
    candidates: Iterable[dict[str, Any]],
    quotas: dict[str, int],
) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    queues = {name: [] for name in quotas}
    assigned: set[str] = set()
    pool = list(candidates)
    scarcity = {
        name: sum(name in eligible_classes(candidate) for candidate in pool)
        for name in quotas
    }
    class_sequence = sorted(quotas, key=lambda name: (scarcity[name], CLASS_ORDER.index(name)))
    for name in class_sequence:
        ranked = sorted(
            (
                candidate
                for candidate in pool
                if candidate["doi"] not in assigned and name in eligible_classes(candidate)
            ),
            key=lambda candidate: (
                -candidate["class_hits"].get(name, 0),
                -candidate["selection_score"],
                candidate["doi"],
            ),
        )
        for candidate in ranked[: quotas[name]]:
            row = dict(candidate)
            row["primary_category"] = name
            row["eligible_categories"] = sorted(eligible_classes(candidate))
            queues[name].append(row)
            assigned.add(candidate["doi"])
    unassigned = [candidate for candidate in pool if candidate["doi"] not in assigned]
    return queues, unassigned


def serialize_row(row: dict[str, Any], queue_index: int) -> dict[str, str]:
    return {
        "queue_index": str(queue_index),
        "primary_category": row["primary_category"],
        "eligible_categories": ";".join(row["eligible_categories"]),
        "doi": row["doi"],
        "doi_url": row["doi_url"],
        "title": row["title"],
        "journal": row["journal"],
        "year": row["year"],
        "authors": row["authors"],
        "publisher": row["publisher"],
        "publisher_url": row["publisher_url"],
        "selection_tier": row["selection_tier"],
        "selection_score": str(row["selection_score"]),
        "ms_hits": str(row["ms_hits"]),
        "flavonoid_hits": str(row["class_hits"].get("flavonoid", 0)),
        "anthocyanin_hits": str(row["class_hits"].get("anthocyanin", 0)),
        "phenolic_acid_hits": str(row["class_hits"].get("phenolic_acid", 0)),
        "search_queries": "; ".join(sorted(row["search_queries"])),
        "chemical_evidence_status": "metadata_only_pending_full_text_extraction",
        "identity_use": "discovery_and_candidate_prioritization_only",
    }


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = list(rows[0]) if rows else ["queue_index", "primary_category", "doi"]
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--per-class", type=int, default=200)
    parser.add_argument("--rows-per-query", type=int, default=1000)
    parser.add_argument("--sleep-sec", type=float, default=0.2)
    parser.add_argument("--mailto", default=os.environ.get("CROSSREF_MAILTO", ""))
    parser.add_argument("--exclude-dois", action="append", default=[], type=Path)
    parser.add_argument("--seed-queue", action="append", default=[], type=Path)
    parser.add_argument("--category", action="append", choices=sorted(CLASS_LABELS))
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or ""
    handlers = [urllib.request.ProxyHandler({"http": proxy, "https": proxy})] if proxy else []
    op = urllib.request.build_opener(*handlers)
    excluded = read_excluded_dois(args.exclude_dois)
    candidates = read_seed_candidates(args.seed_queue)
    audit: list[dict[str, str]] = []
    errors: list[dict[str, str]] = []

    selected_categories = set(args.category or CLASS_LABELS)
    for category, queries in SEARCH_QUERIES.items():
        if category not in selected_categories:
            continue
        for query in queries:
            try:
                items = fetch_crossref(op, query, args.rows_per_query, args.mailto)
            except Exception as exc:  # noqa: BLE001 - error is persisted in the audit.
                errors.append({"category": category, "query": query, "error": type(exc).__name__})
                continue
            accepted = 0
            excluded_count = 0
            for item in items:
                candidate = candidate_from_item(item, category, query)
                if not candidate:
                    continue
                if candidate["doi"] in excluded:
                    excluded_count += 1
                    continue
                if candidate["doi"] in candidates:
                    merge_candidate(candidates[candidate["doi"]], candidate)
                else:
                    candidates[candidate["doi"]] = candidate
                accepted += 1
            audit.append(
                {
                    "category": category,
                    "query": query,
                    "returned_rows": str(len(items)),
                    "eligible_rows": str(accepted),
                    "excluded_existing_dois": str(excluded_count),
                    "unique_candidate_total": str(len(candidates)),
                }
            )
            print(json.dumps(audit[-1], ensure_ascii=True), flush=True)
            time.sleep(max(0.0, args.sleep_sec))

    quotas = {name: args.per_class for name in CLASS_LABELS}
    queues, unassigned = allocate_quotas(candidates.values(), quotas)
    combined: list[dict[str, str]] = []
    queue_paths: dict[str, str] = {}
    for category in ("flavonoid", "anthocyanin", "phenolic_acid"):
        rows = [serialize_row(row, index) for index, row in enumerate(queues[category])]
        path = args.out_dir / f"{category}_papers_{args.per_class}.csv"
        write_csv(path, rows)
        queue_paths[category] = str(path)
        combined.extend(rows)
    write_csv(args.out_dir / "targeted_papers_combined.csv", combined)
    write_csv(args.out_dir / "literature_query_audit.csv", audit)

    counts = {name: len(rows) for name, rows in queues.items()}
    duplicate_count = len(combined) - len({row["doi"] for row in combined})
    status = "complete" if all(counts[name] == quotas[name] for name in quotas) and duplicate_count == 0 else "usable_partial_below_quota"
    manifest = {
        "schema_version": 1,
        "status": status,
        "requested_per_class": args.per_class,
        "requested_total": args.per_class * len(quotas),
        "selected_counts": counts,
        "selected_total": len(combined),
        "selected_unique_dois": len({row["doi"] for row in combined}),
        "cross_category_duplicate_dois": duplicate_count,
        "excluded_existing_dois": len(excluded),
        "candidate_pool": len(candidates),
        "unassigned_candidates": len(unassigned),
        "query_count": len(audit),
        "query_errors": errors,
        "selection_tiers": dict(Counter(row["selection_tier"] for row in combined)),
        "journal_counts": dict(Counter(row["journal"] for row in combined).most_common()),
        "queue_paths": queue_paths,
        "combined_queue": str(args.out_dir / "targeted_papers_combined.csv"),
        "hard_statement": (
            "These are DOI-deduplicated metadata review queues, not admitted MS evidence. "
            "Each paper must still supply compound name, numeric precursor MS1, lower-mass MS2 product ions, and DOI."
        ),
    }
    (args.out_dir / "targeted_queue_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=True, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(manifest, ensure_ascii=True, indent=2))
    return 0 if status == "complete" else 2


if __name__ == "__main__":
    raise SystemExit(main())
