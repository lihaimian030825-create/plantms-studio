#!/usr/bin/env python
"""Build or query a local PubChem SQLite cache for candidate annotation.

The cache stores project-relevant CIDs, names, synonyms, selected properties,
and optional Mass Spectrometry section summaries. It is not a full PubChem
mirror unless the user imports bulk PubChem files separately.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sqlite3
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


PROPERTY_FIELDS = ["MolecularFormula", "ExactMass", "MonoisotopicMass", "CanonicalSMILES", "IsomericSMILES", "IUPACName", "Title"]


def clean_name(value: str) -> str:
    text = str(value or "").strip()
    text = re.sub(r"^[A-Z]{1,4}\d+\s+", "", text)
    text = text.split("|")[0].split("/")[0].strip()
    text = re.sub(r"\s+isomer$", "", text, flags=re.I).strip()
    return text


def queryable_exact_name(value: str) -> bool:
    text = clean_name(value).lower()
    if not text or text in {"-", "unknown"}:
        return False
    blocked = (
        "unknown feature",
        "unknown ms2-linked",
        "unidentified",
        "broad family",
        "compound class",
        "candidate",
        "isomer",
        "-like",
        " glycoside",
        " hexoside",
        " pentoside",
        " rutinoside",
        " c-hexoside",
    )
    return not any(token in text for token in blocked)


def opener(proxy_url: str = ""):
    proxy = proxy_url or os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or ""
    handlers = [urllib.request.ProxyHandler({"http": proxy, "https": proxy})] if proxy else []
    return urllib.request.build_opener(*handlers)


def fetch_json(url: str, op, timeout: int = 30) -> dict[str, Any]:
    with op.open(url, timeout=timeout) as handle:
        return json.load(handle)


def init_db(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.execute(
        """
        create table if not exists compounds (
          cid text primary key,
          title text,
          molecular_formula text,
          exact_mass text,
          monoisotopic_mass text,
          canonical_smiles text,
          isomeric_smiles text,
          iupac_name text,
          synonyms_json text,
          mass_spectrometry_json text,
          last_query_utc text,
          source text
        )
        """
    )
    con.execute(
        """
        create table if not exists name_index (
          query_name text primary key,
          cid text,
          match_status text,
          last_query_utc text,
          source text
        )
        """
    )
    con.execute("create index if not exists idx_compound_title on compounds(title)")
    return con


def cached_name(con: sqlite3.Connection, name: str) -> str:
    row = con.execute("select cid from name_index where lower(query_name)=lower(?)", (name,)).fetchone()
    return str(row[0]) if row and row[0] else ""


def cid_for_name(name: str, con: sqlite3.Connection, op, online: bool, sleep_sec: float) -> tuple[str, str]:
    cached = cached_name(con, name)
    if cached:
        return cached, "cached_name"
    if not online:
        return "", "offline_name_not_cached"
    q = urllib.parse.quote(name)
    url = f"https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/name/{q}/cids/JSON"
    try:
        data = fetch_json(url, op)
        cids = data.get("IdentifierList", {}).get("CID", [])
        cid = str(cids[0]) if cids else ""
        status = "online_name_resolved" if cid else "online_name_no_cid"
    except Exception as exc:
        cid = ""
        status = f"online_name_error:{type(exc).__name__}"
    now = datetime.now(timezone.utc).isoformat()
    con.execute(
        "insert or replace into name_index(query_name,cid,match_status,last_query_utc,source) values(?,?,?,?,?)",
        (name, cid, status, now, "pubchem_pug_rest"),
    )
    con.commit()
    time.sleep(sleep_sec)
    return cid, status


def summarize_ms(record: dict[str, Any]) -> dict[str, Any]:
    def walk(sec: dict[str, Any]) -> dict[str, Any] | None:
        if sec.get("TOCHeading") == "Mass Spectrometry":
            return sec
        for child in sec.get("Section", []):
            found = walk(child)
            if found:
                return found
        return None

    ms = walk(record)
    if not ms:
        return {"pubchem_ms_status": "no_mass_spectrometry_section"}
    sections = []
    urls = []
    for section in ms.get("Section", []):
        heading = section.get("TOCHeading", "")
        infos = section.get("Information", [])
        if infos:
            sections.append({"heading": heading, "count": len(infos)})
        for info in infos:
            if info.get("URL"):
                urls.append(info["URL"])
    return {
        "pubchem_ms_status": "has_mass_spectrometry" if sections else "mass_spectrometry_section_empty",
        "sections": sections,
        "urls": list(dict.fromkeys(urls))[:20],
    }


def fetch_compound(cid: str, con: sqlite3.Connection, op, online: bool, include_ms: bool, sleep_sec: float) -> tuple[dict[str, str], str]:
    cached = con.execute("select * from compounds where cid=?", (cid,)).fetchone()
    if cached:
        columns = [item[1] for item in con.execute("pragma table_info(compounds)").fetchall()]
        return dict(zip(columns, cached)), "cached_compound"
    if not online:
        return {}, "offline_cid_not_cached"
    properties = ",".join(PROPERTY_FIELDS)
    prop_url = f"https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/cid/{cid}/property/{properties}/JSON"
    synonyms_url = f"https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/cid/{cid}/synonyms/JSON"
    prop_data = fetch_json(prop_url, op)
    prop = (prop_data.get("PropertyTable", {}).get("Properties") or [{}])[0]
    try:
        syn_data = fetch_json(synonyms_url, op)
        synonyms = (syn_data.get("InformationList", {}).get("Information") or [{}])[0].get("Synonym", [])[:80]
    except Exception:
        synonyms = []
    ms_summary: dict[str, Any] = {"pubchem_ms_status": "not_requested"}
    if include_ms:
        try:
            view_url = f"https://pubchem.ncbi.nlm.nih.gov/rest/pug_view/data/compound/{cid}/JSON?heading=Mass+Spectrometry"
            view_data = fetch_json(view_url, op)
            ms_summary = summarize_ms(view_data.get("Record", {}))
        except Exception as exc:
            ms_summary = {"pubchem_ms_status": f"pubchem_ms_error:{type(exc).__name__}"}
    now = datetime.now(timezone.utc).isoformat()
    row = {
        "cid": cid,
        "title": str(prop.get("Title", "")),
        "molecular_formula": str(prop.get("MolecularFormula", "")),
        "exact_mass": str(prop.get("ExactMass", "")),
        "monoisotopic_mass": str(prop.get("MonoisotopicMass", "")),
        "canonical_smiles": str(prop.get("CanonicalSMILES", "")),
        "isomeric_smiles": str(prop.get("IsomericSMILES", "")),
        "iupac_name": str(prop.get("IUPACName", "")),
        "synonyms_json": json.dumps(synonyms, ensure_ascii=False),
        "mass_spectrometry_json": json.dumps(ms_summary, ensure_ascii=False),
        "last_query_utc": now,
        "source": "pubchem_pug_rest",
    }
    con.execute(
        """
        insert or replace into compounds(
          cid,title,molecular_formula,exact_mass,monoisotopic_mass,canonical_smiles,isomeric_smiles,iupac_name,
          synonyms_json,mass_spectrometry_json,last_query_utc,source
        ) values(:cid,:title,:molecular_formula,:exact_mass,:monoisotopic_mass,:canonical_smiles,:isomeric_smiles,:iupac_name,
          :synonyms_json,:mass_spectrometry_json,:last_query_utc,:source)
        """,
        row,
    )
    con.commit()
    time.sleep(sleep_sec)
    return row, "online_compound_cached"


def read_input_rows(path: Path, name_column: str, cid_column: str) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        rows = list(csv.DictReader(handle))
    out = []
    for row in rows:
        raw_name = row.get(name_column, "")
        name = clean_name(raw_name) if queryable_exact_name(raw_name) else ""
        cid = str(row.get(cid_column, "")).strip() if cid_column else ""
        if name or cid:
            out.append(
                {
                    "query_name": name,
                    "input_cid": cid,
                    "feature_id": str(row.get("feature_id") or row.get("id") or ""),
                    "input_formula": str(
                        row.get("target_formula_candidate")
                        or row.get("sirius_formula_candidate")
                        or row.get("formula")
                        or ""
                    ),
                }
            )
    return out


def export_rows(rows: list[dict[str, str]], path: Path) -> None:
    fields: list[str] = []
    for row in rows:
        for key in row:
            if key not in fields:
                fields.append(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-table", type=Path)
    parser.add_argument("--cache-db", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--name-column", default="assigned_conservative_name")
    parser.add_argument("--cid-column", default="pubchem_cid")
    parser.add_argument("--online", action="store_true", help="Allow PubChem PUG-REST requests for missing cache entries.")
    parser.add_argument("--include-ms", action="store_true", help="Cache PubChem PUG-View Mass Spectrometry section summaries.")
    parser.add_argument("--sleep-sec", type=float, default=0.2)
    parser.add_argument("--max-rows", type=int, default=0)
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    con = init_db(args.cache_db)
    op = opener()
    inputs = read_input_rows(args.input_table, args.name_column, args.cid_column) if args.input_table else []
    if args.max_rows > 0:
        inputs = inputs[: args.max_rows]
    output_rows: list[dict[str, str]] = []
    status_counts: dict[str, int] = {}
    for item in inputs:
        query_name = item["query_name"]
        cid = item["input_cid"]
        name_status = "input_cid"
        if not cid and query_name:
            cid, name_status = cid_for_name(query_name, con, op, args.online, args.sleep_sec)
        compound, compound_status = fetch_compound(cid, con, op, args.online, args.include_ms, args.sleep_sec) if cid else ({}, "no_cid")
        ms = json.loads(compound.get("mass_spectrometry_json") or "{}") if compound else {}
        status_key = f"{name_status}|{compound_status}|{ms.get('pubchem_ms_status', '')}"
        status_counts[status_key] = status_counts.get(status_key, 0) + 1
        output_rows.append(
            {
                "query_name": query_name,
                "feature_id": item.get("feature_id", ""),
                "input_formula": item.get("input_formula", ""),
                "pubchem_cid": cid,
                "pubchem_url": f"https://pubchem.ncbi.nlm.nih.gov/compound/{cid}" if cid else "",
                "name_lookup_status": name_status,
                "compound_cache_status": compound_status,
                "pubchem_title": compound.get("title", ""),
                "pubchem_formula": compound.get("molecular_formula", ""),
                "pubchem_exact_mass": compound.get("exact_mass", ""),
                "pubchem_monoisotopic_mass": compound.get("monoisotopic_mass", ""),
                "pubchem_ms_status": str(ms.get("pubchem_ms_status", "")),
                "pubchem_ms_sections": ";".join(f"{s.get('heading')}:{s.get('count')}" for s in ms.get("sections", [])),
                "pubchem_local_cache_db": str(args.cache_db),
            }
        )
    export_rows(output_rows, args.out_dir / "pubchem_local_cache_hits.csv")
    manifest = {
        "status": "complete_pubchem_local_cache",
        "cache_db": str(args.cache_db),
        "input_table": str(args.input_table) if args.input_table else "",
        "online_enabled": args.online,
        "include_ms": args.include_ms,
        "input_rows": len(inputs),
        "query_policy": "exact_named_or_input_cid_only_unknown_and_family_names_skipped",
        "output_rows": len(output_rows),
        "status_counts": status_counts,
        "scope": "project_cache_not_full_pubchem_mirror",
    }
    (args.out_dir / "pubchem_local_cache_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
