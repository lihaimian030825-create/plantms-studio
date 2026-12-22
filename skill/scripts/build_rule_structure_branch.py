#!/usr/bin/env python3
"""Build an independent no-library class/fragment branch from current MS1/MS2."""

from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any


NEUTRAL_LOSSES = {
    "hexose_loss": 162.0528,
    "deoxyhexose_loss": 146.0579,
    "pentose_loss": 132.0423,
    "glucuronic_acid_loss": 176.0321,
    "rutinoside_loss": 308.1107,
    "sambubiose_like_loss": 294.0951,
}

DIAGNOSTIC_RULES: dict[str, list[tuple[float, str]]] = {
    "POS": [
        (271.061, "pelargonidin-related anthocyanin"),
        (287.055, "cyanidin-related anthocyanin"),
        (301.071, "peonidin-related anthocyanin"),
        (303.050, "delphinidin-related anthocyanin"),
        (317.066, "petunidin-related anthocyanin"),
        (331.081, "malvidin-related anthocyanin"),
    ],
    "NEG": [
        (301.035, "quercetin/ellagic-acid-related candidate family"),
        (285.040, "kaempferol/luteolin-related candidate family"),
        (315.051, "isorhamnetin-related candidate family"),
        (317.030, "myricetin-related candidate family"),
        (191.056, "caffeoylquinic/quinic-acid-related candidate family"),
        (179.035, "caffeic-acid-related candidate family"),
        (169.014, "gallic-acid-related candidate family"),
        (163.040, "coumaric-acid-related candidate family"),
        (153.019, "protocatechuic-acid-related candidate family"),
    ],
}


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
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


def number(value: str | None) -> float | None:
    if value in (None, ""):
        return None
    match = re.search(r"[-+]?\d+(?:\.\d+)?", str(value))
    return float(match.group()) if match else None


def fragments(row: dict[str, str]) -> list[float]:
    text = (
        row.get("top_ms2_fragments")
        or row.get("top3_ms2_fragments")
        or row.get("matched_fragments")
        or row.get("fragments")
        or ""
    )
    out: list[float] = []
    for token in re.split(r"[;,\s]+", text):
        if not token:
            continue
        value = number(token.split(":", 1)[0])
        if value is not None and value > 0:
            out.append(value)
    return sorted(set(out))


def feature_id(row: dict[str, str], index: int) -> str:
    return row.get("feature_id") or row.get("candidate_peak_id") or row.get("peak_id") or f"feature_{index + 1:05d}"


def analyze(row: dict[str, str], index: int, polarity: str, tolerance: float) -> dict[str, str]:
    precursor = number(row.get("precursor_mz") or row.get("candidate_mz") or row.get("mz"))
    product_ions = fragments(row)
    diagnostic_hits: list[str] = []
    candidate_classes: list[str] = []
    for expected, label in DIAGNOSTIC_RULES.get(polarity, []):
        observed = next((value for value in product_ions if abs(value - expected) <= tolerance), None)
        if observed is not None:
            diagnostic_hits.append(f"{observed:.4f}~{expected:.4f}:{label}")
            candidate_classes.append(label)

    loss_hits: list[str] = []
    if precursor is not None:
        for product in product_ions:
            loss = precursor - product
            for label, expected in NEUTRAL_LOSSES.items():
                if abs(loss - expected) <= tolerance:
                    loss_hits.append(f"{loss:.4f}~{expected:.4f}:{label}")

    loss_labels = {item.rsplit(":", 1)[-1] for item in loss_hits}
    independent_evidence_count = len(diagnostic_hits) + len(loss_labels)
    if len(diagnostic_hits) >= 1 and loss_hits:
        status = "multi_evidence_class_or_isomer_support"
    elif diagnostic_hits or loss_hits:
        status = "single_evidence_class_support"
    else:
        status = "insufficient_fragment_structure_evidence"
    # Prefer a chemically coherent conjugate/tannin family over concatenating
    # every diagnostic-ion label. A neutral loss changes the interpretation of
    # an aglycone ion: m/z 179 + hexose loss is a caffeoyl conjugate candidate,
    # not free caffeic acid; high-mass 301/275 ions are tannin evidence, not a
    # license to call the feature quercetin.
    diag_text = " ".join(candidate_classes)
    neutral_loss_masses = {label: value for label, value in NEUTRAL_LOSSES.items()}
    def direct_loss(fragment: float, labels: set[str]) -> bool:
        return any(
            abs((precursor - fragment) - neutral_loss_masses[label]) <= tolerance
            for label in labels
            if label in neutral_loss_masses
        )

    has_hexose = bool(loss_labels & {"hexose_loss", "glucuronic_acid_loss", "deoxyhexose_loss"})
    direct_quercetin_glycoside = any(direct_loss(value, {"hexose_loss", "deoxyhexose_loss", "glucuronic_acid_loss"}) for value in product_ions if abs(value - 301.035) <= tolerance)
    direct_ellagic_conjugate = any(direct_loss(value, {"pentose_loss", "hexose_loss", "deoxyhexose_loss", "glucuronic_acid_loss"}) for value in product_ions if abs(value - 301.035) <= tolerance)
    direct_caffeoylquinic = any(direct_loss(value, {"hexose_loss"}) for value in product_ions if abs(value - 191.056) <= tolerance)
    direct_coumaroylquinic = any(direct_loss(value, {"deoxyhexose_loss", "pentose_loss"}) for value in product_ions if abs(value - 191.056) <= tolerance)
    direct_caffeoyl = any(direct_loss(value, {"hexose_loss"}) for value in product_ions if abs(value - 179.035) <= tolerance)
    direct_coumaroyl = any(direct_loss(value, {"hexose_loss"}) for value in product_ions if abs(value - 163.040) <= tolerance)
    if polarity == "NEG" and precursor is not None:
        if abs(precursor - 191.056) <= tolerance and any(abs(value - 191.056) <= tolerance for value in product_ions):
            candidate = "quinic acid / small organic acid family"
        elif direct_quercetin_glycoside:
            candidate = "quercetin glycoside / flavonol glycoside family"
        elif direct_ellagic_conjugate:
            candidate = "ellagic acid conjugate family / isomer"
        elif "caffeoylquinic/quinic-acid-related candidate family" in diag_text and direct_caffeoylquinic:
            candidate = "caffeoylquinic acid family / isomer"
        elif "caffeoylquinic/quinic-acid-related candidate family" in diag_text and direct_coumaroylquinic:
            candidate = "coumaroylquinic acid family / isomer"
        elif "caffeic-acid-related candidate family" in diag_text and direct_caffeoyl:
            candidate = "caffeoyl glycoside / conjugate family"
        elif "coumaric-acid-related candidate family" in diag_text and direct_coumaroyl:
            candidate = "coumaroyl glycoside / conjugate family"
        elif "gallic-acid-related candidate family" in diag_text and precursor > 300 and direct_loss(169.014, {"hexose_loss", "deoxyhexose_loss", "pentose_loss"}):
            candidate = "galloyl glycoside / hydrolyzable tannin family"
        elif "gallic-acid-related candidate family" in diag_text and precursor >= 500:
            candidate = "hydrolyzable tannin / galloyl-HHDP-glucose-like family"
        elif precursor >= 400 and any(token in diag_text for token in ("quercetin/ellagic", "gallic-acid", "kaempferol/luteolin")):
            candidate = "ellagitannin / hydrolyzable tannin family"
        elif "quercetin/ellagic-acid-related candidate family" in diag_text:
            candidate = "quercetin/ellagic-acid-related candidate family"
        else:
            candidate = "; ".join(dict.fromkeys(candidate_classes))
    else:
        candidate = "; ".join(dict.fromkeys(candidate_classes))
    if not candidate and loss_hits:
        candidate = "glycoside or conjugate class candidate"
    return {
        "feature_id": feature_id(row, index),
        "precursor_mz": "" if precursor is None else f"{precursor:.6f}",
        "polarity": polarity,
        "fragment_count": str(len(product_ions)),
        "diagnostic_fragment_hits": ";".join(diagnostic_hits),
        "neutral_loss_hits": ";".join(sorted(set(loss_hits))),
        "structure_branch_candidate_class": candidate,
        "structure_branch_rule_status": status,
        "structure_branch_independent_evidence_count": str(independent_evidence_count),
        "structure_branch_exact_name_allowed": "no",
        "structure_branch_interpretation": "independent_rule_branch_class_support_not_exact_identity",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--features", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--polarity", required=True, choices=["POS", "NEG"])
    parser.add_argument("--fragment-tolerance-da", type=float, default=0.05)
    args = parser.parse_args()
    rows = [analyze(row, index, args.polarity, args.fragment_tolerance_da) for index, row in enumerate(read_csv(args.features))]
    output = args.out_dir / "independent_rule_structure_branch.csv"
    write_csv(output, rows)
    counts = Counter(row["structure_branch_rule_status"] for row in rows)
    summary = {
        "status": "complete_independent_rule_structure_branch",
        "input_features": len(rows),
        "status_counts": dict(counts),
        "output": str(output),
        "hard_statement": "This branch does not read literature/manual names and cannot assign exact identities.",
    }
    (args.out_dir / "independent_rule_structure_branch_summary.json").write_text(json.dumps(summary, ensure_ascii=True, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
