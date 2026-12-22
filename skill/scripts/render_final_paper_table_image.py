#!/usr/bin/env python
"""Render a compact SCI-style LC-MS/MS identification table as PNG and CSV."""

from __future__ import annotations

import argparse
import csv
import math
import re
import textwrap
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont


ELEMENT_MASS = {
    "C": 12.0,
    "H": 1.00782503223,
    "N": 14.00307400443,
    "O": 15.99491461957,
    "P": 30.97376199842,
    "S": 31.9720711744,
}


FORMULA_BY_NAME = {
    "cyanidin-3-glucoside": "C21H21O11",
    "cyanidin hexoside isomer": "C21H21O11",
    "peonidin-3-glucoside": "C22H23O11",
    "peonidin hexoside isomer": "C22H23O11",
    "delphinidin-3-glucoside": "C21H21O12",
    "delphinidin hexoside isomer": "C21H21O12",
    "petunidin-3-glucoside": "C22H23O12",
    "petunidin hexoside isomer": "C22H23O12",
    "pelargonidin hexoside isomer": "C21H21O10",
    "cyanidin rutinoside/coumaroylhexoside isomer": "C27H31O15",
    "cyanidin rutinoside isomer": "C27H31O15",
    "kaempferol rutinoside isomer": "C27H31O15",
    "peonidin rutinoside isomer": "C28H33O15",
    "peonidin-3-rutinoside": "C28H33O15",
    "cyanidin dihexoside isomer": "C27H31O16",
    "cyanidin-3-sophoroside": "C27H31O16",
    "delphinidin rutinoside isomer": "C27H31O16",
    "delphinidin-3-rutinoside": "C27H31O16",
    "anthocyanin glycoside isomer / same-mz conflict": "C27H31O16",
    "myricetin hexoside": "C21H20O13",
    "myricetin glycoside isomer": "C21H20O13",
    "ellagic acid": "C14H6O8",
    "gallic acid": "C7H6O5",
    "vescalagin/castalagin-like isomer": "C41H26O26",
    "ellagitannin family": "C41H26O26",
}


PROTON_MASS = 1.007276466621


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "Section",
        "Peak",
        "RT (min)",
        "Chemical formula",
        "MW",
        "Exact mass (m/z)",
        "MS (m/z)",
        "MS2 (m/z)",
        "Error (ppm)",
        "Tentative identification",
        "lambda max (nm)",
        "Reference",
        "Feature ID",
    ]
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def formula_for_name(name: str) -> str:
    key = norm(name)
    for candidate, formula in FORMULA_BY_NAME.items():
        if norm(candidate) == key or norm(candidate) in key:
            return formula
    if "same mz conflict" in key or "611" in key:
        return "C27H31O16"
    return ""


def formula_mass(formula: str) -> float | None:
    if not formula:
        return None
    total = 0.0
    pos = 0
    for match in re.finditer(r"([A-Z][a-z]?)(\d*)", formula):
        if match.start() != pos:
            return None
        element, count = match.groups()
        if element not in ELEMENT_MASS:
            return None
        total += ELEMENT_MASS[element] * int(count or "1")
        pos = match.end()
    return total if pos == len(formula) else None


def get_float(row: dict[str, str], key: str) -> float:
    try:
        return float(row.get(key, "") or "nan")
    except ValueError:
        return math.nan


def first(row: dict[str, str], names: list[str]) -> str:
    lowered = {key.lower().strip(): key for key in row}
    for name in names:
        value = row.get(name)
        if value not in ("", None):
            return str(value).strip()
        key = lowered.get(name.lower())
        if key and row.get(key) not in ("", None):
            return str(row[key]).strip()
    return ""


def candidate_name(row: dict[str, str]) -> str:
    for key in (
        "refined_compound_name",
        "initial_annotation",
        "conservative_identification",
        "tentative_identification",
        "target_compound",
        "library_compound",
        "rule_annotation",
    ):
        value = (row.get(key) or "").strip()
        if value:
            value = re.sub(r"^library candidate:\s*", "", value, flags=re.I)
            return value.split("|")[0].strip()
    return ""


def top_fragments(text: str, limit: int = 6) -> str:
    peaks: list[tuple[float, float]] = []
    for mz_s, intensity_s in re.findall(r"([0-9]+(?:\.[0-9]+)?):([0-9]+(?:\.[0-9]+)?)", text or ""):
        try:
            peaks.append((float(mz_s), float(intensity_s)))
        except ValueError:
            pass
    if peaks:
        peaks.sort(key=lambda item: item[1], reverse=True)
        return "/".join(f"{mz:.4f}" for mz, _ in peaks[:limit])
    values: list[float] = []
    for mz_s in re.findall(r"[0-9]+(?:\.[0-9]+)?", text or ""):
        try:
            values.append(float(mz_s))
        except ValueError:
            pass
    return "/".join(f"{mz:.4f}" for mz in values[:limit])


def ppm_error(observed: float, expected: float | None, fallback: str = "") -> str:
    if fallback:
        try:
            return f"{float(fallback):.2f}"
        except ValueError:
            pass
    if expected and not math.isnan(observed):
        return f"{((observed - expected) / expected * 1_000_000):.2f}"
    return ""


def make_output_row(row: dict[str, str], section: str, peak: int, name_override: str | None = None) -> dict[str, Any]:
    name = name_override or candidate_name(row)
    formula = row.get("chemical_formula") or formula_for_name(name)
    mw = formula_mass(formula)
    mz_text = first(row, ["mz", "precursor_mz", "candidate_mz", "MS (m/z)"])
    try:
        mz = float(mz_text or "nan")
    except ValueError:
        mz = math.nan
    adduct = first(row, ["adduct"])
    exact_mz = mw
    if mw is not None:
        if adduct == "[M-H]-":
            exact_mz = mw - PROTON_MASS
        elif adduct == "[M+H]+":
            exact_mz = mw + PROTON_MASS
    reference = "This study"
    if row.get("library_compound") or row.get("library_cosine"):
        reference += "; library"
    if (row.get("peakview_manual_decision") or "").strip():
        reference += "; manual review"
    return {
        "Section": section,
        "Peak": str(peak),
        "RT (min)": first(row, ["rt_min", "candidate_rt_min", "RT (min)", "RT"]),
        "Chemical formula": formula,
        "MW": "" if mw is None else f"{mw:.4f}",
        "Exact mass (m/z)": "" if exact_mz is None else f"{exact_mz:.6f}",
        "MS (m/z)": "" if math.isnan(mz) else f"{mz:.6f}",
        "MS2 (m/z)": top_fragments(first(row, ["ms2_fragments", "top_ms2_fragments", "top3_ms2_fragments", "MS2 (m/z)"])),
        "Error (ppm)": ppm_error(mz, exact_mz, row.get("rule_mass_error_ppm", "")),
        "Tentative identification": name,
        "lambda max (nm)": "-",
        "Reference": reference,
        "Feature ID": row.get("feature_id", ""),
    }


def select_final_table_rows(final_rows: list[dict[str, str]], max_rows: int) -> list[dict[str, Any]]:
    section_names = {
        "manuscript_main_tentative": "Manuscript-main tentative candidates",
        "supplementary_review": "Supplementary / high-priority review candidates",
        "do_not_report": "Do-not-report / insufficient evidence",
    }
    def safe_rt(row: dict[str, str]) -> float:
        try:
            return float(first(row, ["rt_min", "candidate_rt_min"]) or "999999")
        except ValueError:
            return 999999.0

    def evidence_score(row: dict[str, str]) -> tuple[int, float]:
        text = " ".join(
            first(row, [field])
            for field in [
                "manuscript_tier",
                "human_like_reporting_category",
                "human_like_call",
                "assigned_name_level",
                "human_like_name_level",
                "initial_annotation",
                "refined_compound_name",
                "diagnostic_fragment_hits",
                "peak_review_status",
                "same_peak_status",
                "paper_gap_summary",
            ]
        ).lower()
        score = 0
        if "high_priority" in text:
            score += 80
        if "tentative_compound" in text or "tentative_target" in text:
            score += 70
        if "credible_real_peak" in text:
            score += 55
        if "strict_ms1_ms2_same_peak_pass" in text:
            score += 50
        if "eic_pass" in text or "peak_pass" in text:
            score += 45
        if first(row, ["refined_compound_name"]):
            score += 40
        if first(row, ["diagnostic_fragment_hits"]):
            score += 35
        if first(row, ["library_match_name"]) or first(row, ["library_cosine"]):
            score += 25
        if first(row, ["sirius_formula"]):
            score += 20
        if "do_not_report" in text or "do_not_report_yet" in text:
            score -= 80
        return (-score, safe_rt(row))

    main_rows = [row for row in final_rows if first(row, ["final_reporting_category"]) == "manuscript_main_tentative"]
    supplementary_rows = [row for row in final_rows if first(row, ["final_reporting_category"]) == "supplementary_review"]
    do_not_rows = [row for row in final_rows if first(row, ["final_reporting_category"]) == "do_not_report"]

    main_limit = min(9, max_rows)
    review_limit = max_rows - min(len(main_rows), main_limit)
    def take_diverse(rows: list[dict[str, str]], limit: int, per_name_limit: int = 3) -> list[dict[str, str]]:
        picked: list[dict[str, str]] = []
        name_counts: dict[str, int] = {}
        for row in sorted(rows, key=evidence_score):
            name_key = norm(candidate_name(row)) or norm(first(row, ["initial_annotation"])) or "unknown"
            if name_counts.get(name_key, 0) >= per_name_limit:
                continue
            picked.append(row)
            name_counts[name_key] = name_counts.get(name_key, 0) + 1
            if len(picked) >= limit:
                break
        if len(picked) < limit:
            seen_ids = {id(row) for row in picked}
            for row in sorted(rows, key=evidence_score):
                if id(row) in seen_ids:
                    continue
                picked.append(row)
                if len(picked) >= limit:
                    break
        return picked

    selected = take_diverse(main_rows, main_limit, per_name_limit=4)
    selected.extend(take_diverse(supplementary_rows, review_limit, per_name_limit=3))
    if len(selected) < max_rows:
        selected.extend(sorted(do_not_rows, key=evidence_score)[: max_rows - len(selected)])

    out: list[dict[str, Any]] = []
    for peak, row in enumerate(selected[:max_rows], start=1):
        category = first(row, ["final_reporting_category"]) or "supplementary_review"
        out.append(make_output_row(row, section_names.get(category, category), peak))
    return out


def select_rows(evidence: list[dict[str, str]], peak_gate: list[dict[str, str]], supplemental_limit: int) -> list[dict[str, Any]]:
    by_feature = {row.get("feature_id", ""): row for row in evidence}
    peak_by_feature = {row.get("feature_id", ""): row for row in peak_gate}
    main = [row for row in evidence if row.get("peakview_adjusted_bucket") == "manuscript_main_tentative_limited"]
    main.sort(key=lambda row: get_float(row, "rt_min"))

    def supp_score(row: dict[str, str]) -> tuple[int, float]:
        gate = peak_by_feature.get(row.get("feature_id", ""), {})
        name = norm(candidate_name(row))
        score = 0
        if re.search(r"cyanidin|delphinidin|peonidin|petunidin|pelargonidin|kaempferol|quercetin|isorhamnetin|anthocyanin", name):
            score += 50
        if "same_mz" in gate.get("isomer_status", ""):
            score += 20
        if "coelution" in gate.get("coelution_status", ""):
            score += 10
        if row.get("peakview_manual_decision"):
            score += 40
        return (-score, get_float(row, "rt_min"))

    manual_or_611 = [
        row for row in evidence
        if row.get("peakview_adjusted_bucket") == "supplementary_high_priority_review"
        and (row.get("peakview_manual_decision") or abs(get_float(row, "mz") - 611.160661) < 0.01)
    ]
    priority = [
        row for row in evidence
        if row.get("peakview_adjusted_bucket") == "supplementary_high_priority_review"
        and re.search(r"cyanidin|delphinidin|peonidin|petunidin|pelargonidin|kaempferol|quercetin|isorhamnetin|anthocyanin", norm(candidate_name(row)))
    ]
    selected: list[dict[str, str]] = []
    seen: set[str] = set()
    for row in sorted(manual_or_611, key=lambda r: get_float(r, "rt_min")):
        fid = row.get("feature_id", "")
        if fid and fid not in seen:
            selected.append(row)
            seen.add(fid)
    for row in sorted(priority, key=supp_score):
        fid = row.get("feature_id", "")
        if fid and fid not in seen:
            selected.append(row)
            seen.add(fid)
        if len(selected) >= supplemental_limit:
            break
    selected = selected[:supplemental_limit]
    selected.sort(key=lambda row: get_float(row, "rt_min"))

    out: list[dict[str, Any]] = []
    peak = 1
    for row in main:
        out.append(make_output_row(row, "Manuscript-main tentative candidates", peak))
        peak += 1
    for row in selected:
        name = candidate_name(row)
        if abs(get_float(row, "mz") - 611.160661) < 0.01 and "rutinoside" in norm(name) or "sophoroside" in norm(name) or "dihexoside" in norm(name):
            # Keep the disputed 611 cluster conservative.
            if abs(get_float(row, "mz") - 611.160661) < 0.01:
                name = "anthocyanin glycoside isomer / same-mz conflict"
        out.append(make_output_row(row, "Supplementary / high-priority review candidates", peak, name_override=name))
        peak += 1
    return out


def load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    candidates = [
        r"C:\Windows\Fonts\timesbd.ttf" if bold else r"C:\Windows\Fonts\times.ttf",
        r"C:\Windows\Fonts\simsunb.ttf" if bold else r"C:\Windows\Fonts\simsun.ttc",
        r"C:\Windows\Fonts\arialbd.ttf" if bold else r"C:\Windows\Fonts\arial.ttf",
    ]
    for path in candidates:
        if path and Path(path).exists():
            return ImageFont.truetype(path, size=size)
    return ImageFont.load_default()


def wrap_cell(text: str, width_chars: int) -> str:
    text = str(text or "")
    if not text:
        return ""
    parts = []
    for line in text.splitlines():
        parts.extend(textwrap.wrap(line, width=width_chars, break_long_words=False) or [""])
    return "\n".join(parts)


def render_png(rows: list[dict[str, Any]], output: Path, title: str, subtitle: str, note: str) -> None:
    columns = [
        ("Peak", "Peak", 60, 6),
        ("RT (min)", "RT (min)", 92, 9),
        ("Chemical\nformula", "Chemical formula", 135, 12),
        ("MW", "MW", 105, 10),
        ("Exact mass\n(m/z)", "Exact mass (m/z)", 145, 13),
        ("MS (m/z)", "MS (m/z)", 140, 12),
        ("MS2 (m/z)", "MS2 (m/z)", 430, 48),
        ("Error (ppm)", "Error (ppm)", 120, 12),
        ("Tentative identification", "Tentative identification", 310, 30),
        ("lambda max\n(nm)", "lambda max (nm)", 115, 10),
        ("Reference", "Reference", 210, 20),
    ]
    margin_x = 55
    margin_y = 35
    font_title = load_font(34, bold=True)
    font_subtitle = load_font(22)
    font_header = load_font(18, bold=True)
    font_body = load_font(16)
    font_section = load_font(21, bold=True)
    font_note = load_font(14)
    line_h = 18
    header_h = 66

    table_width = sum(width for _, _, width, _ in columns)
    sections: list[tuple[str, list[dict[str, Any]]]] = []
    for row in rows:
        section = row["Section"]
        if not sections or sections[-1][0] != section:
            sections.append((section, []))
        sections[-1][1].append(row)

    row_heights: dict[tuple[str, int], int] = {}
    total_h = margin_y + 70 + 12 + header_h + 12
    for section, section_rows in sections:
        total_h += 32
        for idx, row in enumerate(section_rows):
            max_lines = 1
            for _, key, _, wrap_width in columns:
                wrapped = wrap_cell(row.get(key, ""), wrap_width)
                max_lines = max(max_lines, wrapped.count("\n") + 1)
            height = max(30, max_lines * line_h + 8)
            row_heights[(section, idx)] = height
            total_h += height
    total_h += 65

    img = Image.new("RGB", (table_width + margin_x * 2, total_h), "white")
    draw = ImageDraw.Draw(img)
    y = margin_y
    draw.text((margin_x, y), title, fill="black", font=font_title)
    y += 38
    draw.text((margin_x, y), subtitle, fill="black", font=font_subtitle)
    y += 34
    draw.line((margin_x, y, margin_x + table_width, y), fill="black", width=3)
    y += 6

    x = margin_x
    for header, _, width, _ in columns:
        bbox = draw.multiline_textbbox((0, 0), header, font=font_header, spacing=3)
        draw.multiline_text(
            (x + width / 2 - (bbox[2] - bbox[0]) / 2, y + 9),
            header,
            fill="black",
            font=font_header,
            spacing=3,
            align="center",
        )
        x += width
    y += header_h
    draw.line((margin_x, y, margin_x + table_width, y), fill="black", width=3)

    for section, section_rows in sections:
        y += 8
        draw.text((margin_x + 28, y), section, fill="black", font=font_section)
        y += 28
        for idx, row in enumerate(section_rows):
            height = row_heights[(section, idx)]
            x = margin_x
            for _, key, width, wrap_width in columns:
                wrapped = wrap_cell(row.get(key, ""), wrap_width)
                align_center = key in {"Peak", "RT (min)", "Chemical formula", "MW", "Exact mass (m/z)", "MS (m/z)", "Error (ppm)", "lambda max (nm)"}
                if align_center:
                    bbox = draw.multiline_textbbox((0, 0), wrapped, font=font_body, spacing=2)
                    tx = x + width / 2 - (bbox[2] - bbox[0]) / 2
                else:
                    tx = x + 6
                draw.multiline_text((tx, y + 3), wrapped, fill="black", font=font_body, spacing=2, align="center" if align_center else "left")
                x += width
            y += height
    draw.line((margin_x, y, margin_x + table_width, y), fill="black", width=3)
    y += 10
    for line in textwrap.wrap(note, width=180):
        draw.text((margin_x, y), line, fill="black", font=font_note)
        y += 16
    output.parent.mkdir(parents=True, exist_ok=True)
    img.save(output, "PNG")


def main() -> int:
    parser = argparse.ArgumentParser(description="Render final paper table image.")
    parser.add_argument("--evidence-matrix", type=Path)
    parser.add_argument("--peak-gate", type=Path)
    parser.add_argument("--final-table", type=Path, help="Final all_rows_with_final_reporting_category.csv from split_final_reporting_tables.py.")
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--supplemental-limit", type=int, default=8)
    parser.add_argument("--max-rows", type=int, default=120)
    args = parser.parse_args()

    if args.final_table:
        rows = select_final_table_rows(read_csv(args.final_table), args.max_rows)
        csv_name = "final_reporting_table_image_source.csv"
        png_name = "final_reporting_table.png"
        subtitle = "Detection and tentative identification by LC-MS/MS after final evidence gating."
    elif args.evidence_matrix and args.peak_gate:
        evidence = read_csv(args.evidence_matrix)
        peak_gate = read_csv(args.peak_gate)
        rows = select_rows(evidence, peak_gate, args.supplemental_limit)
        csv_name = "sea_buckthorn_pos_final_compact_table.csv"
        png_name = "sea_buckthorn_pos_final_compact_table.png"
        subtitle = "Detection and tentative identification by HPLC-ESI-QTOF-MS/MS of POS peak-level candidates in sea buckthorn fruit non-flower sample."
    else:
        raise SystemExit("blocked_missing_input: provide --final-table or both --evidence-matrix and --peak-gate")
    args.out_dir.mkdir(parents=True, exist_ok=True)
    csv_out = args.out_dir / csv_name
    png_out = args.out_dir / png_name
    write_csv(csv_out, rows)
    render_png(
        rows,
        png_out,
        "Table 1",
        subtitle,
        "Note: All identifications are tentative without authentic standards. No blank/QC/PDA-DAD files were supplied, so lambda max and background/stability filtering are unavailable. PeakView/EIC, plant-tissue plausibility, coelution/isomer gates, and SIRIUS formula-only evidence were used where available. Same-m/z or multi-RT conflicts are reported conservatively as isomer/family-level candidates.",
    )
    print(png_out)
    print(csv_out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
