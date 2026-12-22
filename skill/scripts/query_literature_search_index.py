#!/usr/bin/env python
"""Retrieve literature MS candidates by precursor, MS2 fragments, polarity, and adduct."""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
from pathlib import Path


def clean(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def numbers(value: str) -> list[float]:
    parsed: list[float] = []
    for token in re.split(r"[;,|/\s]+", clean(value)):
        try:
            number = float(token)
        except ValueError:
            continue
        if number > 0:
            parsed.append(number)
    return sorted(set(parsed))


def normalize_polarity(value: str) -> str:
    text = clean(value).upper()
    if text in {"NEG", "NEGATIVE", "-"}:
        return "NEG"
    if text in {"POS", "POSITIVE", "+"}:
        return "POS"
    return text


def fragment_pairs(query: list[float], reference: list[float], tolerance: float) -> list[tuple[float, float]]:
    pairs: list[tuple[float, float]] = []
    used: set[int] = set()
    for observed in query:
        candidates = [
            (abs(observed - expected), index, expected)
            for index, expected in enumerate(reference)
            if index not in used and abs(observed - expected) <= tolerance
        ]
        if not candidates:
            continue
        _, index, expected = min(candidates)
        used.add(index)
        pairs.append((observed, expected))
    return pairs


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--precursor-mz", required=True, type=float)
    parser.add_argument("--ms2", required=True, help="Semicolon/comma/space separated product-ion m/z values.")
    parser.add_argument("--polarity", default="")
    parser.add_argument("--adduct", default="")
    parser.add_argument("--ppm", type=float, default=10.0)
    parser.add_argument("--abs-da", type=float, default=0.01)
    parser.add_argument("--fragment-tolerance-da", type=float, default=0.5)
    parser.add_argument("--top-k", type=int, default=20)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()

    if not args.db.is_file():
        raise SystemExit(f"blocked_missing_literature_search_index:{args.db}")
    if args.precursor_mz <= 0 or args.ppm <= 0 or args.abs_da <= 0 or args.fragment_tolerance_da <= 0:
        raise SystemExit("blocked_invalid_literature_search_query")
    query_fragments = [value for value in numbers(args.ms2) if value < args.precursor_mz]
    if not query_fragments:
        raise SystemExit("blocked_missing_lower_mass_query_ms2")

    precursor_tolerance = max(args.abs_da, args.precursor_mz * args.ppm / 1_000_000.0)
    polarity = normalize_polarity(args.polarity)
    with sqlite3.connect(args.db) as db:
        db.row_factory = sqlite3.Row
        candidates = db.execute(
            """
            SELECT e.*, GROUP_CONCAT(f.fragment_mz, ';') AS indexed_fragments
            FROM evidence e
            JOIN fragment_ions f ON f.evidence_id = e.evidence_id
            WHERE e.precursor_mz BETWEEN ? AND ?
            GROUP BY e.evidence_id
            LIMIT 10000
            """,
            (args.precursor_mz - precursor_tolerance, args.precursor_mz + precursor_tolerance),
        ).fetchall()

    results: list[dict[str, object]] = []
    for row in candidates:
        reference_polarity = normalize_polarity(row["ion_mode"])
        if polarity and reference_polarity and reference_polarity != polarity:
            continue
        if args.adduct and clean(row["adduct"]) and clean(row["adduct"]) != clean(args.adduct):
            continue
        reference_fragments = numbers(row["indexed_fragments"])
        pairs = fragment_pairs(query_fragments, reference_fragments, args.fragment_tolerance_da)
        if not pairs:
            continue
        query_coverage = len(pairs) / len(query_fragments)
        reference_coverage = len(pairs) / len(reference_fragments)
        fragment_f1 = 2 * query_coverage * reference_coverage / (query_coverage + reference_coverage)
        precursor_error_da = float(row["precursor_mz"]) - args.precursor_mz
        precursor_error_ppm = precursor_error_da / args.precursor_mz * 1_000_000.0
        precursor_score = max(0.0, 1.0 - abs(precursor_error_da) / precursor_tolerance)
        polarity_score = 1.0 if polarity and reference_polarity == polarity else 0.5
        score = 0.30 * precursor_score + 0.65 * fragment_f1 + 0.05 * polarity_score
        results.append(
            {
                "evidence_id": int(row["evidence_id"]),
                "compound_name": row["compound_name"],
                "doi": row["doi"],
                "precursor_mz": float(row["precursor_mz"]),
                "precursor_error_da": round(precursor_error_da, 8),
                "precursor_error_ppm": round(precursor_error_ppm, 4),
                "ion_mode": row["ion_mode"],
                "adduct": row["adduct"],
                "matched_ms2_pairs": [[left, right] for left, right in pairs],
                "matched_ms2_count": len(pairs),
                "query_ms2_coverage": round(query_coverage, 6),
                "reference_ms2_coverage": round(reference_coverage, 6),
                "score": round(score, 6),
                "source_location": row["source_location"],
                "source_file": row["source_file"],
                "extraction_model": row["extraction_model"],
                "distribution_scope": row["distribution_scope"],
            }
        )

    results.sort(
        key=lambda item: (
            -float(item["score"]),
            -int(item["matched_ms2_count"]),
            abs(float(item["precursor_error_ppm"])),
            str(item["doi"]),
        )
    )
    payload = {
        "status": "complete_literature_ms_index_query",
        "query": {
            "precursor_mz": args.precursor_mz,
            "ms2": query_fragments,
            "polarity": polarity,
            "adduct": clean(args.adduct),
            "precursor_tolerance_da": precursor_tolerance,
            "fragment_tolerance_da": args.fragment_tolerance_da,
        },
        "candidate_rows_in_precursor_window": len(candidates),
        "matched_rows": len(results),
        "returned_rows": min(len(results), max(1, args.top_k)),
        "results": results[: max(1, args.top_k)],
        "hard_statement": "A result is a literature-supported candidate, not a confirmed identity.",
    }
    rendered = json.dumps(payload, ensure_ascii=True, indent=2) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(rendered, encoding="utf-8")
    print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
