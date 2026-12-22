#!/usr/bin/env python3
"""Install a license-filtered plant-phenolic MassBank MS/MS library."""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any


USER_AGENT = "PlantMS-Studio/0.11 public-library-installer"


def write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def fetch_json(url: str, retries: int = 3, timeout: int = 30) -> Any:
    last_error: Exception | None = None
    for attempt in range(retries):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except (OSError, urllib.error.URLError, json.JSONDecodeError) as exc:
            last_error = exc
            if attempt + 1 < retries:
                time.sleep(1.0 + attempt)
    raise RuntimeError(f"public_library_download_failed:{url}:{type(last_error).__name__}") from last_error


def first_subtag(rows: list[dict[str, Any]], name: str) -> str:
    wanted = name.upper()
    for row in rows or []:
        if str(row.get("subtag", "")).upper() == wanted:
            return str(row.get("value", "")).strip()
    return ""


def record_precursor(record: dict[str, Any]) -> tuple[float | None, str]:
    focused = (record.get("mass_spectrometry") or {}).get("focused_ion") or []
    text = first_subtag(focused, "PRECURSOR_M/Z")
    adduct = first_subtag(focused, "PRECURSOR_TYPE") or first_subtag(focused, "ION_TYPE")
    try:
        return float(text), adduct
    except (TypeError, ValueError):
        return None, adduct


def record_inchikey(record: dict[str, Any]) -> str:
    for item in (record.get("compound") or {}).get("link") or []:
        if str(item.get("database", "")).upper() == "INCHIKEY":
            return str(item.get("identifier", "")).strip()
    return ""


def normalized_license(value: str) -> str:
    return " ".join(str(value or "").upper().replace("-", " ").split())


def license_allowed(value: str, source: dict[str, Any]) -> bool:
    normalized = normalized_license(value)
    if any(token.upper() in normalized for token in source.get("excluded_license_tokens") or []):
        return False
    allowed = {normalized_license(item) for item in source.get("allowed_record_licenses") or []}
    return normalized in allowed


def record_ionization(record: dict[str, Any]) -> str:
    ms = (record.get("acquisition") or {}).get("mass_spectrometry") or {}
    return first_subtag(ms.get("subtags") or [], "IONIZATION").upper()


def record_collision_energy(record: dict[str, Any]) -> str:
    ms = (record.get("acquisition") or {}).get("mass_spectrometry") or {}
    return first_subtag(ms.get("subtags") or [], "COLLISION_ENERGY")


def evaluate_record(record: dict[str, Any], source: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
    if record.get("deprecated"):
        return "deprecated", None
    acquisition = record.get("acquisition") or {}
    ms = acquisition.get("mass_spectrometry") or {}
    if str(ms.get("ms_type", "")).upper() != str(source.get("require_ms_type", "MS2")).upper():
        return "not_ms2", None
    required_ionization = str(source.get("require_ionization", "")).upper()
    ionization = record_ionization(record)
    if required_ionization and required_ionization not in ionization:
        return "ionization_not_supported", None
    license_value = str(record.get("license", "")).strip()
    if not license_allowed(license_value, source):
        return "license_not_commercially_compatible", None
    precursor, adduct = record_precursor(record)
    if precursor is None or not math.isfinite(precursor) or precursor <= 0:
        return "missing_precursor", None
    peak_values = ((record.get("peak") or {}).get("peak") or {}).get("values") or []
    peaks: list[tuple[float, float]] = []
    for item in peak_values:
        try:
            mz = float(item.get("mz"))
            intensity = float(item.get("rel") or item.get("intensity") or 0)
        except (TypeError, ValueError):
            continue
        if mz > 0 and intensity > 0:
            peaks.append((mz, intensity))
    if len(peaks) < int(source.get("minimum_fragment_peaks", 3)):
        return "too_few_fragments", None
    compound = record.get("compound") or {}
    names = [str(item).strip() for item in compound.get("names") or [] if str(item).strip()]
    if not names:
        return "missing_name", None
    polarity = str(ms.get("ion_mode", "")).upper()
    if polarity not in {"POSITIVE", "NEGATIVE"}:
        return "missing_polarity", None
    return "accepted", {
        "accession": str(record.get("accession", "")),
        "name": names[0],
        "aliases": names[1:],
        "formula": str(compound.get("formula", "")),
        "smiles": str(compound.get("smiles", "")),
        "inchi": str(compound.get("inchi", "")),
        "inchikey": record_inchikey(record),
        "classes": [str(item) for item in compound.get("classes") or []],
        "precursor_mz": precursor,
        "adduct": adduct,
        "polarity": polarity,
        "ionization": ionization,
        "collision_energy": record_collision_energy(record),
        "instrument": str(acquisition.get("instrument", "")),
        "instrument_type": str(acquisition.get("instrument_type", "")),
        "license": license_value,
        "authors": [str(item.get("name", "")).strip() for item in record.get("authors") or []],
        "splash": str((record.get("peak") or {}).get("splash", "")),
        "peaks": peaks,
    }


def mgf_text(records: list[dict[str, Any]], source: dict[str, Any], metadata: dict[str, Any]) -> str:
    lines: list[str] = []
    dataset_version = str(metadata.get("version") or metadata.get("datasetVersion") or "current")
    for row in records:
        lines.extend(
            [
                "BEGIN IONS",
                f"TITLE={row['name']}",
                f"NAME={row['name']}",
                f"PEPMASS={row['precursor_mz']:.8f}",
                f"IONMODE={row['polarity']}",
                f"ACCESSION={row['accession']}",
                f"SPECTRUMID={row['accession']}",
                f"FORMULA={row['formula']}",
                f"SMILES={row['smiles']}",
                f"INCHI={row['inchi']}",
                f"INCHIKEY={row['inchikey']}",
                f"ADDUCT={row['adduct']}",
                f"COLLISIONENERGY={row['collision_energy']}",
                f"INSTRUMENT={row['instrument']}",
                f"INSTRUMENTTYPE={row['instrument_type']}",
                f"COMPOUNDCLASS={';'.join(row['classes'])}",
                f"LICENSE={row['license']}",
                f"SOURCE=MassBank {dataset_version}",
                f"SOURCEURL={source['api_base']}/records/{row['accession']}",
                f"SPLASH={row['splash']}",
            ]
        )
        lines.extend(f"{mz:.8f} {intensity:.8f}" for mz, intensity in row["peaks"])
        lines.extend(["END IONS", ""])
    return "\n".join(lines)


def load_source(registry: Path, source_id: str) -> dict[str, Any]:
    payload = json.loads(registry.read_text(encoding="utf-8"))
    for source in payload.get("sources") or []:
        if source.get("source_id") == source_id:
            return source
    raise ValueError(f"unknown_public_library_source:{source_id}")


def compact_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
    return {
        key: metadata.get(key)
        for key in ("version", "timestamp", "git_commit", "gitCommitHash", "spectra_count", "compound_count")
        if metadata.get(key) not in (None, "")
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--library-dir", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--source-registry", type=Path, default=Path(__file__).resolve().parents[1] / "resources" / "public_spectral_library_sources.json")
    parser.add_argument("--source-id", default="massbank_plant_phenolics")
    parser.add_argument("--max-records", type=int, default=400)
    parser.add_argument("--max-candidates-per-query", type=int, default=600)
    parser.add_argument("--download-workers", type=int, default=6)
    parser.add_argument(
        "--seed-record-bundles",
        nargs="*",
        type=Path,
        default=[],
        help="Previously validated installer record bundles to reuse before downloading additional records.",
    )
    parser.add_argument("--expand-seed-compound-names", action="store_true")
    parser.add_argument("--max-candidates-per-name", type=int, default=30)
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    progress_path = args.out_dir / "public_library_install_progress.json"
    write_json_atomic(progress_path, {"status": "running", "phase": "metadata", "accepted_records": 0, "rejected_records": 0})
    source = load_source(args.source_registry, args.source_id)
    metadata = fetch_json(source["metadata_url"])
    accepted: list[dict[str, Any]] = []
    seen_accessions: set[str] = set()
    seen_splashes: set[str] = set()
    rejected: Counter[str] = Counter()
    for bundle_path in args.seed_record_bundles:
        try:
            bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            rejected["invalid_seed_record_bundle"] += 1
            continue
        for row in bundle.get("records") or []:
            accession = str(row.get("accession", ""))
            splash = str(row.get("splash", ""))
            if not accession or accession in seen_accessions or (splash and splash in seen_splashes):
                continue
            seen_accessions.add(accession)
            if splash:
                seen_splashes.add(splash)
            accepted.append(row)
            if len(accepted) >= args.max_records:
                break
        if len(accepted) >= args.max_records:
            break
    queries = list(source.get("queries") or [])
    write_json_atomic(progress_path, {"status": "running", "phase": "class_search", "accepted_records": len(accepted), "rejected_records": sum(rejected.values())})
    contributors = list(source.get("preferred_contributors") or []) + [""]
    candidate_pools: dict[str, list[tuple[str, str]]] = {query: [] for query in queries}
    for query in queries:
        query_seen: set[str] = set()
        for contributor in contributors:
            parameters = {"compound_class": query, "ms_type": "MS2"}
            if contributor:
                parameters["contributor"] = contributor
            url = source["api_base"] + "/records/search?" + urllib.parse.urlencode(parameters)
            results = fetch_json(url).get("data") or []
            for item in results[: args.max_candidates_per_query]:
                accession = str(item.get("accession", ""))
                if not accession or accession in query_seen:
                    continue
                query_seen.add(accession)
                candidate_pools[query].append((accession, contributor or "all"))

    compound_name_queries: list[str] = []
    if args.expand_seed_compound_names:
        compound_name_queries = sorted({str(row.get("name", "")).strip() for row in accepted if str(row.get("name", "")).strip()})

        def search_compound_name(name: str) -> tuple[str, list[dict[str, Any]]]:
            parameters = {"compound_name": name, "ms_type": "MS2"}
            url = source["api_base"] + "/records/search?" + urllib.parse.urlencode(parameters)
            try:
                return name, list((fetch_json(url).get("data") or [])[: args.max_candidates_per_name])
            except RuntimeError:
                return name, []

        search_workers = max(1, min(8, args.download_workers))
        write_json_atomic(progress_path, {"status": "running", "phase": "compound_name_search", "name_queries": len(compound_name_queries), "accepted_records": len(accepted), "rejected_records": sum(rejected.values())})
        with concurrent.futures.ThreadPoolExecutor(max_workers=search_workers) as executor:
            for name, results in executor.map(search_compound_name, compound_name_queries):
                pool_key = "compound_name:" + name
                candidate_pools[pool_key] = []
                query_seen: set[str] = set()
                for item in results:
                    accession = str(item.get("accession", ""))
                    if not accession or accession in query_seen:
                        continue
                    query_seen.add(accession)
                    candidate_pools[pool_key].append((accession, "all"))

    pool_keys = list(candidate_pools)
    pool_offsets = {query: 0 for query in pool_keys}
    candidate_order: list[tuple[str, str, str]] = []
    while True:
        progressed = False
        for query in pool_keys:
            pool = candidate_pools[query]
            offset = pool_offsets[query]
            while offset < len(pool) and pool[offset][0] in seen_accessions:
                offset += 1
            pool_offsets[query] = offset
            if offset >= len(pool):
                continue
            progressed = True
            accession, contributor = pool[offset]
            pool_offsets[query] += 1
            seen_accessions.add(accession)
            candidate_order.append((accession, contributor, query))
        if not progressed:
            break

    def download_candidate(item: tuple[str, str, str]) -> tuple[tuple[str, str, str], dict[str, Any] | None]:
        accession, _contributor, _query = item
        try:
            record = fetch_json(source["api_base"] + "/records/" + urllib.parse.quote(accession))
        except RuntimeError:
            return item, None
        return item, record

    workers = max(1, min(8, args.download_workers))
    batch_size = workers * 4
    processed_candidates = 0
    write_json_atomic(progress_path, {"status": "running", "phase": "record_download_and_validation", "candidate_records": len(candidate_order), "processed_candidates": 0, "accepted_records": len(accepted), "rejected_records": sum(rejected.values())})
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
        for start in range(0, len(candidate_order), batch_size):
            batch = candidate_order[start : start + batch_size]
            for (accession, contributor, query), record in executor.map(download_candidate, batch):
                processed_candidates += 1
                if record is None:
                    rejected["download_failed"] += 1
                    continue
                status, normalized = evaluate_record(record, source)
                if normalized is None:
                    rejected[status] += 1
                    continue
                splash = str(normalized.get("splash", ""))
                if splash and splash in seen_splashes:
                    rejected["duplicate_splash"] += 1
                    continue
                if splash:
                    seen_splashes.add(splash)
                normalized["query_class"] = query
                normalized["query_contributor"] = contributor
                accepted.append(normalized)
                if len(accepted) >= args.max_records:
                    break
            if len(accepted) >= args.max_records:
                break
            write_json_atomic(progress_path, {"status": "running", "phase": "record_download_and_validation", "candidate_records": len(candidate_order), "processed_candidates": processed_candidates, "accepted_records": len(accepted), "rejected_records": sum(rejected.values())})

    raw_bundle = args.out_dir / "massbank_plant_phenolics_source_records.json"
    raw_bundle.write_text(json.dumps({"source": source, "metadata": compact_metadata(metadata), "records": accepted}, ensure_ascii=False, indent=2), encoding="utf-8")
    generated_mgf = args.out_dir / "massbank_plant_phenolics.mgf"
    generated_mgf.write_text(mgf_text(accepted, source, metadata), encoding="utf-8", newline="\n")
    attribution = args.out_dir / "MASSBANK_ATTRIBUTION.txt"
    attribution.write_text(
        "MassBank plant-phenolic subset\n"
        f"Dataset: {source['dataset_url']}\n"
        f"Repository: {source['repository_url']}\n"
        f"DOI: {source['dataset_doi']}\n"
        "Only per-record CC BY/CC0 spectra were retained.\n\n"
        + "\n".join(f"{row['accession']}\t{row['name']}\t{row['license']}\t{'; '.join(row['authors'])}" for row in accepted)
        + "\n",
        encoding="utf-8",
    )

    version = str(metadata.get("version") or metadata.get("datasetVersion") or metadata.get("gitCommitHash") or "current")
    import_dir = args.out_dir / "catalog_import"
    command = [
        sys.executable,
        str(Path(__file__).resolve().with_name("manage_spectral_library.py")),
        "--library-dir", str(args.library_dir),
        "--out-dir", str(import_dir),
        "--import-files", str(generated_mgf),
        "--source-name", source["display_name"],
        "--version", version,
        "--license-note", "per_record_CC_BY_or_CC0_commercial_with_attribution",
        "--source-url", source["dataset_url"],
        "--source-manifest", str(raw_bundle),
        "--attribution-file", str(attribution),
    ]
    imported = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
    import_manifest_path = import_dir / "spectral_library_import_manifest.json"
    import_manifest = json.loads(import_manifest_path.read_text(encoding="utf-8")) if import_manifest_path.exists() else {}
    status = "complete_public_library_install" if accepted and imported.returncode == 0 else "blocked_public_library_install"
    manifest = {
        "status": status,
        "source_id": args.source_id,
        "dataset_metadata": compact_metadata(metadata),
        "queries": queries,
        "compound_name_query_count": len(compound_name_queries),
        "accepted_records": len(accepted),
        "seed_record_bundles": [str(path) for path in args.seed_record_bundles],
        "rejected_records": dict(sorted(rejected.items())),
        "license_policy": source.get("allowed_use"),
        "raw_source_bundle": str(raw_bundle),
        "generated_mgf": str(generated_mgf),
        "attribution_file": str(attribution),
        "catalog_import": import_manifest,
        "returncode": imported.returncode,
        "hard_statement": "Only per-record commercially compatible licenses were retained; a catalog entry becomes evidence only after feature-linked matching.",
    }
    (args.out_dir / "public_library_install_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    write_json_atomic(progress_path, {"status": status, "phase": "complete" if status == "complete_public_library_install" else "blocked", "candidate_records": len(candidate_order), "processed_candidates": processed_candidates, "accepted_records": len(accepted), "rejected_records": sum(rejected.values())})
    print(json.dumps(manifest, ensure_ascii=True, indent=2))
    return 0 if status == "complete_public_library_install" else 2


if __name__ == "__main__":
    raise SystemExit(main())
