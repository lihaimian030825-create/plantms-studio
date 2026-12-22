#!/usr/bin/env python
"""Prepare local text inputs for bounded AI extraction from open full-text XML."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path


def clean(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "PlantMS-Studio/0.14 literature AI input"})
    with urllib.request.urlopen(request, timeout=60) as handle:
        return handle.read()


def prepare_one(row: dict[str, str], out_dir: Path) -> tuple[dict[str, str] | None, dict[str, str] | None]:
    pmcid = clean(row.get("pmcid", "")).upper()
    doi = clean(row.get("doi", ""))
    if not pmcid or not doi:
        return None, {"pmcid": pmcid, "doi": doi, "reason": "missing_pmcid_or_doi"}
    url = clean(row.get("fulltext_url", "")) or f"https://www.ebi.ac.uk/europepmc/webservices/rest/{pmcid}/fullTextXML"
    try:
        xml_bytes = fetch(url)
        root = ET.fromstring(xml_bytes)
        text = "\n".join(clean(value) for value in root.itertext() if clean(value))
        if not text:
            raise ValueError("empty_fulltext_xml")
        digest = hashlib.sha256(xml_bytes).hexdigest()
        target = out_dir / f"{pmcid}.txt"
        target.write_text(
            f"DOI: {doi}\nPMCID: {pmcid}\nTITLE: {clean(row.get('title', ''))}\n"
            f"SOURCE_URL: {url}\nXML_SHA256: {digest}\n\n{text}\n",
            encoding="utf-8",
        )
        return {"pmcid": pmcid, "doi": doi, "source_file": str(target), "source_url": url, "xml_sha256": digest}, None
    except Exception as exc:  # noqa: BLE001 - persisted as a per-article block.
        return None, {"pmcid": pmcid, "doi": doi, "reason": f"{type(exc).__name__}:{exc}"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--article-audit", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--only-zero-ms-rows", action="store_true")
    args = parser.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    rows = list(csv.DictReader(args.article_audit.open(newline="", encoding="utf-8-sig", errors="replace")))
    prepared: list[dict[str, str]] = []
    failures: list[dict[str, str]] = []
    selected = [row for row in rows if not args.only_zero_ms_rows or str(row.get("usable_ms_rows", "0")) == "0"]
    with ThreadPoolExecutor(max_workers=8) as executor:
        futures = [executor.submit(prepare_one, row, args.out_dir) for row in selected]
        for future in as_completed(futures):
            result, failure = future.result()
            if result:
                prepared.append(result)
            if failure:
                failures.append(failure)
    prepared.sort(key=lambda row: row.get("pmcid", ""))
    failures.sort(key=lambda row: row.get("pmcid", ""))
    fields = ["pmcid", "doi", "source_file", "source_url", "xml_sha256"]
    with (args.out_dir / "prepared_inputs.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(prepared)
    with (args.out_dir / "prepare_failures.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=["pmcid", "doi", "reason"])
        writer.writeheader()
        writer.writerows(failures)
    manifest = {
        "status": "complete_open_literature_ai_input_preparation",
        "requested_articles": len(rows),
        "prepared_text_inputs": len(prepared),
        "preparation_failures": len(failures),
        "only_zero_ms_rows": bool(args.only_zero_ms_rows),
        "input_manifest": str(args.article_audit),
        "prepared_inputs": str(args.out_dir / "prepared_inputs.csv"),
        "failures": str(args.out_dir / "prepare_failures.csv"),
        "hard_statement": "These files are local bounded-snippet inputs. AI output remains staged until deterministic admission.",
    }
    (args.out_dir / "prepare_manifest.json").write_text(json.dumps(manifest, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
