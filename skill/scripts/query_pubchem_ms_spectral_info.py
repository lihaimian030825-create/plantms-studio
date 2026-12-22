#!/usr/bin/env python
"""Summarize PubChem MS spectral information for qualitative candidates."""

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


def opener(proxy_url: str = ""):
    proxy = proxy_url or os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or ""
    handlers = []
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    return urllib.request.build_opener(*handlers)


def fetch_json(url: str, op, timeout: int = 30) -> dict:
    with op.open(url, timeout=timeout) as r:
        return json.load(r)


def clean_candidate_name(name: str) -> str:
    name = re.sub(r"^[A-Z]{1,3}\d+\s+", "", name or "").strip()
    name = name.split("|")[0].strip()
    name = name.split("/")[0].strip()
    name = re.sub(r"\s+isomer$", "", name, flags=re.I).strip()
    return name


def cid_for_name(name: str, op) -> str:
    q = urllib.parse.quote(name)
    url = f"https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/name/{q}/cids/JSON"
    data = fetch_json(url, op)
    cids = data.get("IdentifierList", {}).get("CID", [])
    return str(cids[0]) if cids else ""


def value_text(info: dict) -> str:
    val = info.get("Value", {})
    chunks = []
    for item in val.get("StringWithMarkup", []):
        if "String" in item:
            chunks.append(str(item["String"]))
    return "; ".join(chunks)


def find_mass_spectrometry(record: dict) -> dict | None:
    def walk(sec: dict):
        if sec.get("TOCHeading") == "Mass Spectrometry":
            return sec
        for child in sec.get("Section", []):
            found = walk(child)
            if found:
                return found
        return None

    return walk(record)


def summarize_ms(cid: str, op) -> dict[str, str]:
    url = f"https://pubchem.ncbi.nlm.nih.gov/rest/pug_view/data/compound/{cid}/JSON?heading=Mass+Spectrometry"
    data = fetch_json(url, op)
    ms = find_mass_spectrometry(data.get("Record", {}))
    if not ms:
        return {"pubchem_ms_status": "no_mass_spectrometry_section"}
    counts = {}
    urls = []
    instruments = []
    ion_modes = []
    accessions = []
    for section in ms.get("Section", []):
        head = section.get("TOCHeading", "")
        infos = section.get("Information", [])
        counts[head] = len({i.get("ReferenceNumber", idx) for idx, i in enumerate(infos)})
        for info in infos:
            if info.get("URL"):
                urls.append(info["URL"])
            name = info.get("Name", "")
            text = value_text(info)
            if name in {"Instrument Type", "Instrument"} and text:
                instruments.append(text)
            elif name == "Ionization Mode" and text:
                ion_modes.append(text)
            elif name in {"Accession ID", "Spectra ID", "SPLASH"} and text:
                accessions.append(text)
    active = [k for k, v in counts.items() if v]
    return {
        "pubchem_ms_status": "has_mass_spectrometry" if active else "mass_spectrometry_section_empty",
        "pubchem_ms_sections": "; ".join(active),
        "pubchem_ms_reference_counts": "; ".join(f"{k}:{v}" for k, v in counts.items() if v),
        "pubchem_ms_instruments": "; ".join(sorted(set(instruments))[:8]),
        "pubchem_ms_ion_modes": "; ".join(sorted(set(ion_modes))[:8]),
        "pubchem_ms_accessions": "; ".join(sorted(set(accessions))[:12]),
        "pubchem_ms_urls": "; ".join(dict.fromkeys(urls[:12])),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input-table", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--name-column", default="Candidate / annotation")
    ap.add_argument("--proxy-url", default="")
    ap.add_argument("--sleep-sec", type=float, default=0.2)
    args = ap.parse_args()

    op = opener(args.proxy_url)
    with args.input_table.open(newline="", encoding="utf-8-sig", errors="replace") as f:
        rows = list(csv.DictReader(f))
        fields = list(rows[0].keys()) if rows else []

    extra_fields = [
        "pubchem_query_name",
        "pubchem_cid",
        "pubchem_ms_status",
        "pubchem_ms_sections",
        "pubchem_ms_reference_counts",
        "pubchem_ms_instruments",
        "pubchem_ms_ion_modes",
        "pubchem_ms_accessions",
        "pubchem_ms_urls",
        "pubchem_error",
    ]
    cache: dict[str, dict[str, str]] = {}
    for row in rows:
        query = clean_candidate_name(row.get(args.name_column, ""))
        row["pubchem_query_name"] = query
        if not query:
            row["pubchem_error"] = "empty_query_name"
            continue
        if query in cache:
            row.update(cache[query])
            continue
        result: dict[str, str] = {}
        try:
            cid = cid_for_name(query, op)
            result["pubchem_cid"] = cid
            if cid:
                try:
                    result.update(summarize_ms(cid, op))
                except Exception as exc:
                    result["pubchem_ms_status"] = "no_mass_spectrometry_section"
                    result["pubchem_error"] = type(exc).__name__ + ": " + str(exc)[:200]
            else:
                result["pubchem_ms_status"] = "no_pubchem_cid"
        except Exception as exc:
            result["pubchem_ms_status"] = "pubchem_lookup_error"
            result["pubchem_error"] = type(exc).__name__ + ": " + str(exc)[:200]
        cache[query] = result
        row.update(result)
        time.sleep(args.sleep_sec)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    out_fields = fields + [f for f in extra_fields if f not in fields]
    with args.out.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=out_fields)
        w.writeheader()
        w.writerows(rows)
    print(f"Wrote {args.out} ({len(rows)} rows)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
