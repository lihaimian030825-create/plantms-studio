#!/usr/bin/env python
"""Download PubChem 2D structure PNGs for qualitative candidates."""

from __future__ import annotations

import argparse
import csv
import os
import re
import time
import urllib.request
from pathlib import Path


def safe_name(text: str, fallback: str) -> str:
    text = re.sub(r"[^A-Za-z0-9_.-]+", "_", text or "").strip("_")
    return text[:90] or fallback


def opener(proxy_url: str = ""):
    proxy = proxy_url or os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or ""
    handlers = []
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    return urllib.request.build_opener(*handlers)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input-table", required=True, type=Path)
    ap.add_argument("--out-dir", required=True, type=Path)
    ap.add_argument("--name-column", default="Candidate / annotation")
    ap.add_argument("--cid-column", default="pubchem_cid")
    ap.add_argument("--proxy-url", default="")
    ap.add_argument("--sleep-sec", type=float, default=0.1)
    args = ap.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    op = opener(args.proxy_url)
    with args.input_table.open(newline="", encoding="utf-8-sig", errors="replace") as f:
        rows = list(csv.DictReader(f))
        fields = list(rows[0].keys()) if rows else []

    out_rows = []
    for i, row in enumerate(rows, 1):
        cid = (row.get(args.cid_column) or "").strip()
        name = row.get(args.name_column) or f"candidate_{i}"
        out = dict(row)
        out["structure_status"] = ""
        out["structure_png"] = ""
        out["structure_note"] = ""
        if not cid:
            out["structure_status"] = "no_pubchem_cid"
            out["structure_note"] = "No exact PubChem CID available; do not draw a definite structure."
            out_rows.append(out)
            continue
        png = args.out_dir / f"{i:03d}_{safe_name(name, str(i))}_CID{cid}.png"
        url = f"https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/cid/{cid}/PNG?image_size=large"
        try:
            with op.open(url, timeout=30) as r:
                data = r.read()
            if not data.startswith(b"\x89PNG"):
                raise ValueError("response is not PNG")
            png.write_bytes(data)
            out["structure_status"] = "downloaded"
            out["structure_png"] = str(png)
            if "isomer" in name.lower() or "/" in name:
                out["structure_note"] = "Representative PubChem structure only; exact isomer/position remains unresolved."
        except Exception as exc:
            out["structure_status"] = "download_failed"
            out["structure_note"] = type(exc).__name__ + ": " + str(exc)[:200]
        out_rows.append(out)
        time.sleep(args.sleep_sec)

    manifest = args.out_dir / "structure_image_manifest.csv"
    out_fields = fields + ["structure_status", "structure_png", "structure_note"]
    with manifest.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=out_fields)
        writer.writeheader()
        writer.writerows(out_rows)
    print(f"Wrote {manifest} ({len(out_rows)} rows)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
