#!/usr/bin/env python
"""Build an auditable plant LC-MS/MS literature metadata corpus from CrossRef."""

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
from pathlib import Path
from typing import Any


FOOD_CHEMISTRY_JOURNALS = {"food chemistry", "food chemistry: x"}
DEFAULT_TOPICS = [
    "LC-MS phenolic compounds flavonoids anthocyanins",
    "UHPLC QTOF plant metabolite profiling",
    "mass spectrometry fruit phytochemicals polyphenols",
    "LC-HRMS food bioactive compounds",
    "tandem mass spectrometry flavonoid glycosides phenolic acids",
    "Orbitrap metabolomics berries plant secondary metabolites",
]
GENERAL_JOURNALS = [
    "Journal of Agricultural and Food Chemistry",
    "Food Research International",
    "Phytochemical Analysis",
    "Journal of Chromatography A",
    "Journal of Chromatography B",
    "Analytical and Bioanalytical Chemistry",
    "Metabolites",
]
MS_PATTERNS = {
    "lc_ms": r"\b(?:lc|hplc|uplc|uhplc)[- /]?(?:hr)?ms(?:/ms)?\b",
    "mass_spectrometry": r"mass spectrom",
    "qtof": r"\bq[- ]?tof\b",
    "orbitrap": r"\borbitrap\b",
    "tandem_ms": r"tandem mass",
    "metabolomics": r"\bmetabolom",
    "metabolite_profiling": r"metabolite profil",
}
CHEMISTRY_PATTERNS = {
    "phenolics": r"\bphenol",
    "flavonoids": r"\bflavonoid|\bflavonol|\bflavan",
    "anthocyanins": r"\banthocyan",
    "polyphenols": r"\bpolyphenol",
    "proanthocyanidins": r"\bproanthocyan|\bprocyanidin",
    "plant_metabolites": r"plant metabol|secondary metabol|phytochemical",
    "fruit_berry": r"\bfruit|\bberry|berries|peel|leaf|flower",
    "food_compounds": r"food compound|bioactive compound|chemical profil",
}


def normalize_doi(value: str) -> str:
    text = str(value or "").strip().lower()
    text = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", text)
    return text.rstrip(".,; ")


def normalize_title(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).strip()


def first_text(value: Any) -> str:
    if isinstance(value, list):
        text = " ".join(str(item) for item in value if item).strip()
    else:
        text = str(value or "").strip()
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text))).strip()


def published_year(item: dict[str, Any]) -> str:
    for field in ("published-print", "published-online", "published", "issued"):
        parts = item.get(field, {}).get("date-parts", []) if isinstance(item.get(field), dict) else []
        if parts and parts[0]:
            return str(parts[0][0])
    return ""


def author_text(item: dict[str, Any]) -> str:
    names = []
    for author in item.get("author", []) or []:
        family = str(author.get("family") or "").strip()
        given = str(author.get("given") or "").strip()
        name = ", ".join(part for part in (family, given) if part)
        if name:
            names.append(name)
    return "; ".join(names)


def matched_terms(text: str, patterns: dict[str, str]) -> list[str]:
    lowered = text.lower()
    return [name for name, pattern in patterns.items() if re.search(pattern, lowered, flags=re.I)]


def relevance(item: dict[str, Any]) -> tuple[int, list[str], list[str]]:
    title = first_text(item.get("title"))
    abstract = re.sub(r"<[^>]+>", " ", str(item.get("abstract") or ""))
    text = f"{title} {abstract}"
    ms_terms = matched_terms(text, MS_PATTERNS)
    chemistry_terms = matched_terms(text, CHEMISTRY_PATTERNS)
    score = 2 * len(ms_terms) + len(chemistry_terms)
    return score, ms_terms, chemistry_terms


def opener() -> urllib.request.OpenerDirector:
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or ""
    handlers = [urllib.request.ProxyHandler({"http": proxy, "https": proxy})] if proxy else []
    return urllib.request.build_opener(*handlers)


def fetch_crossref(
    op: urllib.request.OpenerDirector,
    *,
    query: str,
    journal: str,
    rows: int,
    mailto: str,
) -> list[dict[str, Any]]:
    params = {
        "query.bibliographic": query,
        "query.container-title": journal,
        "rows": str(rows),
        "select": "DOI,title,container-title,published,author,URL,type,abstract,publisher",
    }
    if mailto:
        params["mailto"] = mailto
    url = "https://api.crossref.org/works?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "PlantMS-Studio/0.13 literature corpus builder"},
    )
    with op.open(request, timeout=30) as handle:
        payload = json.load(handle)
    return list(payload.get("message", {}).get("items", []))


def fetch_crossref_doi(op: urllib.request.OpenerDirector, doi: str, mailto: str) -> dict[str, Any]:
    params = {"mailto": mailto} if mailto else {}
    url = "https://api.crossref.org/works/" + urllib.parse.quote(doi, safe="")
    if params:
        url += "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "PlantMS-Studio/0.13 literature corpus builder"},
    )
    with op.open(request, timeout=30) as handle:
        payload = json.load(handle)
    return dict(payload.get("message", {}))


def read_csv(path: Path | None) -> list[dict[str, str]]:
    if not path or not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict[str, str]], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--minimum-papers", type=int, default=500)
    parser.add_argument("--food-chemistry-target", type=int, default=500)
    parser.add_argument(
        "--extra-food-chemistry-query",
        action="append",
        default=[],
        help="Additional CrossRef queries restricted to the Food Chemistry journal; repeatable.",
    )
    parser.add_argument(
        "--include-all-food-chemistry",
        action="store_true",
        help="Keep all DOI-bearing Food Chemistry records returned by the journal-restricted queries.",
    )
    parser.add_argument("--rows-per-query", type=int, default=1000)
    parser.add_argument("--sleep-sec", type=float, default=0.15)
    parser.add_argument("--mailto", default=os.environ.get("CROSSREF_MAILTO", ""))
    parser.add_argument("--seed-evidence", type=Path)
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    op = opener()
    records: dict[str, dict[str, str]] = {}
    title_keys: dict[str, str] = {}
    query_audit: list[dict[str, str]] = []
    errors: list[dict[str, str]] = []

    search_plan = [("Food Chemistry", topic, "food_chemistry_priority") for topic in DEFAULT_TOPICS]
    search_plan.extend(
        ("Food Chemistry", topic, "food_chemistry_priority")
        for topic in args.extra_food_chemistry_query
        if str(topic).strip()
    )
    search_plan.extend(
        (journal, topic, "general_lcms_journal")
        for journal in GENERAL_JOURNALS
        for topic in DEFAULT_TOPICS[:4]
    )

    for journal, query, source_priority in search_plan:
        food_count = sum(row["is_food_chemistry"] == "true" for row in records.values())
        if len(records) >= args.minimum_papers and food_count >= args.food_chemistry_target:
            break
        try:
            items = fetch_crossref(
                op,
                query=query,
                journal=journal,
                rows=max(20, min(args.rows_per_query, 1000)),
                mailto=args.mailto,
            )
        except Exception as exc:  # noqa: BLE001 - persisted in the query audit.
            errors.append({"journal": journal, "query": query, "error": type(exc).__name__})
            continue
        accepted = 0
        for item in items:
            actual_journal = first_text(item.get("container-title"))
            if normalize_title(actual_journal) != normalize_title(journal):
                continue
            score, ms_terms, chemistry_terms = relevance(item)
            is_fc = normalize_title(actual_journal) in {normalize_title(value) for value in FOOD_CHEMISTRY_JOURNALS}
            if not (args.include_all_food_chemistry and is_fc) and (not ms_terms or not chemistry_terms):
                continue
            doi = normalize_doi(str(item.get("DOI") or ""))
            title = first_text(item.get("title"))
            title_key = normalize_title(title)
            if not doi and not title_key:
                continue
            key = f"doi:{doi}" if doi else f"title:{title_key}"
            existing_key = title_keys.get(title_key) if title_key else ""
            if existing_key and existing_key in records:
                key = existing_key
            row = {
                "paper_id": f"lit_{len(records) + 1:05d}",
                "doi": doi,
                "doi_url": f"https://doi.org/{doi}" if doi else "",
                "title": title,
                "journal": actual_journal,
                "year": published_year(item),
                "authors": author_text(item),
                "publisher": str(item.get("publisher") or ""),
                "publisher_url": str(item.get("URL") or ""),
                "source": "CrossRef",
                "source_priority": source_priority,
                "is_food_chemistry": "true" if is_fc else "false",
                "search_query": query,
                "relevance_score": str(score),
                "ms_terms": ";".join(ms_terms),
                "chemistry_terms": ";".join(chemistry_terms),
                "chemical_evidence_status": "metadata_only_pending_full_text_extraction",
                "identity_use": "discovery_and_candidate_prioritization_only",
            }
            if key not in records or int(row["relevance_score"]) > int(records[key]["relevance_score"]):
                if key in records:
                    row["paper_id"] = records[key]["paper_id"]
                records[key] = row
                if title_key:
                    title_keys[title_key] = key
                accepted += 1
        query_audit.append(
            {
                "journal": journal,
                "query": query,
                "source_priority": source_priority,
                "returned_rows": str(len(items)),
                "accepted_or_updated_rows": str(accepted),
                "unique_total_after_query": str(len(records)),
            }
        )
        print(
            json.dumps(
                {
                    "journal": journal,
                    "query": query,
                    "returned": len(items),
                    "accepted_or_updated": accepted,
                    "unique_total": len(records),
                    "food_chemistry_total": sum(
                        row["is_food_chemistry"] == "true" for row in records.values()
                    ),
                },
                ensure_ascii=True,
            ),
            flush=True,
        )
        time.sleep(max(0.0, args.sleep_sec))

    seed_dois = sorted(
        {
            normalize_doi(str(row.get("source_doi") or row.get("doi") or ""))
            for row in read_csv(args.seed_evidence)
            if normalize_doi(str(row.get("source_doi") or row.get("doi") or ""))
        }
    )
    seed_added = 0
    seed_errors: list[dict[str, str]] = []
    for doi in seed_dois:
        key = f"doi:{doi}"
        if key in records:
            records[key]["chemical_evidence_status"] = "structured_ms_fields_available"
            records[key]["identity_use"] = "feature_linked_literature_support_not_confirmation"
            continue
        try:
            item = fetch_crossref_doi(op, doi, args.mailto)
            score, ms_terms, chemistry_terms = relevance(item)
            actual_journal = first_text(item.get("container-title"))
            records[key] = {
                "paper_id": f"lit_{len(records) + 1:05d}",
                "doi": doi,
                "doi_url": f"https://doi.org/{doi}",
                "title": first_text(item.get("title")),
                "journal": actual_journal,
                "year": published_year(item),
                "authors": author_text(item),
                "publisher": str(item.get("publisher") or ""),
                "publisher_url": str(item.get("URL") or ""),
                "source": "CrossRef",
                "source_priority": "structured_ms_evidence_seed",
                "is_food_chemistry": (
                    "true"
                    if normalize_title(actual_journal) in {normalize_title(value) for value in FOOD_CHEMISTRY_JOURNALS}
                    else "false"
                ),
                "search_query": "structured_ms_evidence_seed",
                "relevance_score": str(score),
                "ms_terms": ";".join(ms_terms),
                "chemistry_terms": ";".join(chemistry_terms),
                "chemical_evidence_status": "structured_ms_fields_available",
                "identity_use": "feature_linked_literature_support_not_confirmation",
            }
            seed_added += 1
        except Exception as exc:  # noqa: BLE001 - persisted in the manifest.
            seed_errors.append({"doi": doi, "error": type(exc).__name__})
        time.sleep(max(0.0, args.sleep_sec))

    rows = sorted(
        records.values(),
        key=lambda row: (
            row["is_food_chemistry"] != "true",
            -int(row["relevance_score"] or 0),
            -(int(row["year"]) if row["year"].isdigit() else 0),
            row["title"].lower(),
        ),
    )
    for index, row in enumerate(rows, start=1):
        row["paper_id"] = f"lit_{index:05d}"

    corpus_path = args.out_dir / "plant_lcms_literature_corpus.csv"
    audit_path = args.out_dir / "literature_query_audit.csv"
    fields = [
        "paper_id", "doi", "doi_url", "title", "journal", "year", "authors", "publisher",
        "publisher_url", "source", "source_priority", "is_food_chemistry", "search_query",
        "relevance_score", "ms_terms", "chemistry_terms", "chemical_evidence_status", "identity_use",
    ]
    write_csv(corpus_path, rows, fields)
    write_csv(
        audit_path,
        query_audit,
        ["journal", "query", "source_priority", "returned_rows", "accepted_or_updated_rows", "unique_total_after_query"],
    )
    food_count = sum(row["is_food_chemistry"] == "true" for row in rows)
    manifest = {
        "schema_version": 1,
        "status": "complete" if len(rows) >= args.minimum_papers else "usable_partial_below_minimum",
        "minimum_papers": args.minimum_papers,
        "paper_count": len(rows),
        "food_chemistry_count": food_count,
        "other_journal_count": len(rows) - food_count,
        "query_count": len(query_audit),
        "query_errors": errors,
        "seed_evidence_doi_count": len(seed_dois),
        "seed_evidence_added_count": seed_added,
        "seed_evidence_errors": seed_errors,
        "corpus": str(corpus_path),
        "query_audit": str(audit_path),
        "hard_statement": (
            "Metadata discovery is not MS identity evidence. A paper becomes feature-linked evidence only "
            "after precursor, polarity, adduct, and fragment fields are extracted and matched."
        ),
    }
    manifest_path = args.out_dir / "literature_corpus_manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=True, indent=2))
    return 0 if len(rows) >= args.minimum_papers else 2


if __name__ == "__main__":
    raise SystemExit(main())
