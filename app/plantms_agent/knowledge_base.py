from __future__ import annotations

import csv
import hashlib
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any


TARGET_FIELDS = [
    "source_id",
    "source_file",
    "knowledge_category",
    "compound_name",
    "compound_class",
    "precursor_mz",
    "adduct",
    "polarity",
    "fragments",
    "rt_min",
    "wavelength_nm",
    "plant",
    "plant_part",
    "evidence_use",
    "evidence_type",
    "usefulness_score",
    "notes",
]

EVIDENCE_FIELDS = [
    "source_id",
    "source_file",
    "knowledge_category",
    "plant",
    "plant_part",
    "compound_name",
    "compound_class",
    "evidence_type",
    "precursor_mz",
    "adduct",
    "polarity",
    "fragments",
    "rt_min",
    "wavelength_nm",
    "usefulness_score",
    "useful_filter_reason",
    "evidence_text",
]

REJECTED_FIELDS = [
    "source_id",
    "source_file",
    "plant",
    "plant_part",
    "usefulness_score",
    "reject_reason",
    "segment_text",
]


NAME_HINTS = [
    "quercetin",
    "kaempferol",
    "isorhamnetin",
    "rutin",
    "chlorogenic acid",
    "caffeoylquinic acid",
    "procyanidin",
    "catechin",
    "epicatechin",
    "naringin",
    "hesperidin",
    "limonin",
    "nomilin",
    "cyanidin",
    "pelargonidin",
    "malvidin",
    "flavonoid",
    "phenolic acid",
    "anthocyanin",
    "flavonol",
    "flavanol",
    "hydroxycinnamic acid",
    "coumarin",
    "carotenoid",
    "chlorophyll",
]

PLANT_RULE_PACKAGES = {
    "citron": "citrus_citron_literature_rules",
    "citrus": "citrus_citron_literature_rules",
    "citrus_medica": "citrus_citron_literature_rules",
    "xiangyuan": "citrus_citron_literature_rules",
    "sea_buckthorn": "sea_buckthorn_literature_rules",
    "seabuckthorn": "sea_buckthorn_literature_rules",
    "hippophae": "sea_buckthorn_literature_rules",
    "blue_honeysuckle": "blue_honeysuckle_literature_rules",
    "haskap": "blue_honeysuckle_literature_rules",
    "physalis": "physalis_literature_rules",
    "mulberry": "mulberry_literature_rules",
    "jaboticaba": "jaboticaba_literature_rules",
    "cranberry": "cranberry_literature_rules",
}

ROUTE_TARGET_FIELDS = [
    "target_id",
    "compound",
    "compound_or_family",
    "target_mz",
    "target_rt_min",
    "target_diagnostic_fragments",
    "adduct",
    "polarity",
    "plant",
    "plant_part",
    "target_source_layer",
    "target_source_file",
    "evidence_use",
    "source_note",
]


@dataclass(frozen=True)
class LiteratureIngestResult:
    source_count: int
    target_count: int
    evidence_count: int
    rejected_count: int
    source_json: Path
    target_csv: Path
    evidence_csv: Path
    rejected_csv: Path
    warnings: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_count": self.source_count,
            "target_count": self.target_count,
            "evidence_count": self.evidence_count,
            "rejected_count": self.rejected_count,
            "source_json": str(self.source_json),
            "target_csv": str(self.target_csv),
            "evidence_csv": str(self.evidence_csv),
            "rejected_csv": str(self.rejected_csv),
            "warnings": self.warnings,
        }


class LiteratureKnowledgeBase:
    def __init__(self, root_dir: Path) -> None:
        self.root_dir = root_dir
        self.root_dir.mkdir(parents=True, exist_ok=True)
        self.source_json = self.root_dir / "literature_sources.json"
        self.target_csv = self.root_dir / "literature_targets.csv"
        self.evidence_csv = self.root_dir / "literature_useful_evidence.csv"
        self.rejected_csv = self.root_dir / "literature_rejected_segments.csv"

    def ingest_files(self, files: list[str], plant: str = "", plant_part: str = "") -> LiteratureIngestResult:
        sources = self._read_sources()
        targets = self._read_targets()
        evidence = self._read_evidence()
        rejected = self._read_rejected()
        warnings: list[str] = []
        new_target_count = 0
        new_evidence_count = 0
        new_rejected_count = 0

        for raw_path in files:
            path = Path(raw_path)
            if not path.exists():
                warnings.append(f"missing_file:{path}")
                continue
            text, file_warnings = self._extract_text(path)
            warnings.extend(file_warnings)
            source_id = self._source_id(path)
            sources[source_id] = {
                "source_id": source_id,
                "source_file": str(path),
                "file_name": path.name,
                "size_bytes": path.stat().st_size,
                "ingested_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "plant": plant,
                "plant_part": plant_part,
                "text_chars": len(text),
            }
            extracted_evidence, rejected_segments = self._extract_useful_and_rejected(source_id, path, text, plant, plant_part)
            for row in extracted_evidence:
                key = self._evidence_key(row)
                if key not in evidence:
                    evidence[key] = row
                    new_evidence_count += 1
            for row in rejected_segments:
                key = self._rejected_key(row)
                if key not in rejected:
                    rejected[key] = row
                    new_rejected_count += 1
            for row in self._targets_from_evidence(extracted_evidence):
                key = self._target_key(row)
                if key not in targets:
                    targets[key] = row
                    new_target_count += 1

        self.source_json.write_text(json.dumps(list(sources.values()), indent=2, ensure_ascii=False), encoding="utf-8")
        self._write_targets(list(targets.values()))
        self._write_evidence(list(evidence.values()))
        self._write_rejected(list(rejected.values()))
        return LiteratureIngestResult(
            len(sources),
            new_target_count,
            new_evidence_count,
            new_rejected_count,
            self.source_json,
            self.target_csv,
            self.evidence_csv,
            self.rejected_csv,
            warnings,
        )

    def ingest_target_csv(
        self,
        files: list[str],
        *,
        plant: str = "",
        plant_part: str = "",
        polarity: str = "",
        category: str = "historical_manual_target",
    ) -> LiteratureIngestResult:
        sources = self._read_sources()
        targets = self._read_targets()
        evidence = self._read_evidence()
        rejected = self._read_rejected()
        warnings: list[str] = []
        new_target_count = 0

        for raw_path in files:
            path = Path(raw_path)
            if not path.exists():
                warnings.append(f"missing_file:{path}")
                continue
            source_id = self._source_id(path)
            sources[source_id] = {
                "source_id": source_id,
                "source_file": str(path),
                "file_name": path.name,
                "size_bytes": path.stat().st_size,
                "ingested_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "plant": plant,
                "plant_part": plant_part,
                "text_chars": 0,
                "source_kind": category,
            }
            with path.open("r", newline="", encoding="utf-8-sig", errors="replace") as handle:
                for idx, row in enumerate(csv.DictReader(handle), start=1):
                    target = self._target_from_csv_row(row, source_id, path, idx, plant, plant_part, polarity, category)
                    if not target.get("precursor_mz") or not target.get("compound_name"):
                        warnings.append(f"skipped_row_without_name_or_mz:{path.name}:{idx}")
                        continue
                    key = self._target_key(target)
                    if key not in targets:
                        targets[key] = target
                        new_target_count += 1

        self.source_json.write_text(json.dumps(list(sources.values()), indent=2, ensure_ascii=False), encoding="utf-8")
        self._write_targets(list(targets.values()))
        self._write_evidence(list(evidence.values()))
        self._write_rejected(list(rejected.values()))
        return LiteratureIngestResult(
            len(sources),
            new_target_count,
            0,
            0,
            self.source_json,
            self.target_csv,
            self.evidence_csv,
            self.rejected_csv,
            warnings,
        )

    def summary(self) -> dict[str, Any]:
        return {
            "source_count": len(self._read_sources()),
            "target_count": len(self._read_targets()),
            "evidence_count": len(self._read_evidence()),
            "rejected_count": len(self._read_rejected()),
            "source_json": str(self.source_json),
            "target_csv": str(self.target_csv),
            "evidence_csv": str(self.evidence_csv),
            "rejected_csv": str(self.rejected_csv),
        }

    def export_targets_for_route(
        self,
        plant: str,
        plant_part: str,
        polarity: str,
        out_dir: Path,
        *,
        skill_target_csv: Path | None = None,
    ) -> tuple[Path | None, dict[str, Any]]:
        rows = self.select_targets_for_route(
            plant=plant,
            plant_part=plant_part,
            polarity=polarity,
            skill_target_csv=skill_target_csv,
        )
        summary = {
            "plant": plant,
            "plant_part": plant_part,
            "polarity": polarity,
            "target_count": len(rows),
            "skill_target_csv": str(skill_target_csv) if skill_target_csv else "",
            "status": "complete_route_targets_selected" if rows else "no_route_targets_selected",
        }
        if not rows:
            return None, summary
        out_dir.mkdir(parents=True, exist_ok=True)
        out_csv = out_dir / "auto_route_knowledge_targets.csv"
        with out_csv.open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.DictWriter(handle, fieldnames=ROUTE_TARGET_FIELDS, extrasaction="ignore")
            writer.writeheader()
            for row in rows:
                writer.writerow({field: row.get(field, "") for field in ROUTE_TARGET_FIELDS})
        summary["target_csv"] = str(out_csv)
        (out_dir / "auto_route_knowledge_targets_summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return out_csv, summary

    def select_targets_for_route(
        self,
        plant: str,
        plant_part: str,
        polarity: str,
        *,
        skill_target_csv: Path | None = None,
    ) -> list[dict[str, str]]:
        plant_key = self._norm_route_value(plant)
        part_key = self._norm_route_value(plant_part)
        polarity_key = str(polarity or "").strip().upper()
        rows: list[dict[str, str]] = []
        seen: set[str] = set()
        for source_row in self._skill_reference_targets(skill_target_csv):
            if not self._skill_target_matches(source_row, plant_key, part_key, polarity_key):
                continue
            target = self._route_row_from_skill_reference(source_row, plant_key, part_key, polarity_key)
            key = self._route_target_key(target)
            if key not in seen:
                rows.append(target)
                seen.add(key)
        for source_row in self._read_targets().values():
            if not self._kb_target_matches(source_row, plant_key, part_key, polarity_key):
                continue
            target = self._route_row_from_kb_target(source_row, plant_key, part_key, polarity_key)
            key = self._route_target_key(target)
            if key not in seen:
                rows.append(target)
                seen.add(key)
        rows.sort(key=lambda item: (item.get("target_source_layer", ""), item.get("compound", ""), item.get("target_mz", "")))
        return rows

    def category_summary(self) -> list[dict[str, str]]:
        rows: list[dict[str, str]] = []
        evidence = list(self._read_evidence().values())
        targets = list(self._read_targets().values())
        sources = list(self._read_sources().values())
        rejected = list(self._read_rejected().values())
        rows.append({"type": "总览", "name": "文献来源", "count": str(len(sources)), "use": "只记录来源，不直接证明样品中存在"})
        rows.append({"type": "总览", "name": "有用证据片段", "count": str(len(evidence)), "use": "可转成回搜目标或注释证据"})
        rows.append({"type": "总览", "name": "筛掉片段", "count": str(len(rejected)), "use": "保留审计，防止误把无关文字当证据"})
        for field, label, use in [
            ("knowledge_category", "证据等级", "决定后续回搜用途"),
            ("compound_class", "化合物类别", "用于分类筛选和波长匹配"),
            ("evidence_type", "证据类型", "区分 MS1、MS2、RT、DAD/UV"),
            ("wavelength_nm", "波长", "用于 DAD/PDA 靶向模式"),
        ]:
            counts: dict[str, int] = {}
            for item in evidence:
                value = item.get(field, "") or "未分类"
                for part in str(value).split(";"):
                    name = part.strip() or "未分类"
                    counts[name] = counts.get(name, 0) + 1
            for name, count in sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))[:20]:
                rows.append({"type": label, "name": name, "count": str(count), "use": use})
        if targets:
            rows.append({"type": "总览", "name": "可回搜靶标", "count": str(len(targets)), "use": "只作为 target，不等于当前样品确认"})
        return rows

    def recent_evidence(self, limit: int = 80) -> list[dict[str, str]]:
        rows = list(self._read_evidence().values())
        rows.sort(
            key=lambda item: (
                int(item.get("usefulness_score", "0") or 0),
                item.get("compound_class", ""),
                item.get("compound_name", ""),
            ),
            reverse=True,
        )
        return rows[:limit]

    def _extract_text(self, path: Path) -> tuple[str, list[str]]:
        suffix = path.suffix.lower()
        warnings: list[str] = []
        if suffix in {".txt", ".md", ".csv", ".tsv"}:
            return path.read_text(encoding="utf-8", errors="ignore"), warnings
        if suffix == ".pdf":
            try:
                import pypdf  # type: ignore

                reader = pypdf.PdfReader(str(path))
                return "\n".join(page.extract_text() or "" for page in reader.pages), warnings
            except Exception as exc:  # noqa: BLE001 - surfaced to UI as an ingest warning.
                warnings.append(f"pdf_text_extract_failed:{path.name}:{type(exc).__name__}")
                return "", warnings
        warnings.append(f"unsupported_literature_format:{path.name}")
        return "", warnings

    def _extract_targets(self, source_id: str, path: Path, text: str, plant: str, plant_part: str) -> list[dict[str, str]]:
        return self._targets_from_evidence(self._extract_useful_evidence(source_id, path, text, plant, plant_part))

    def _extract_useful_evidence(self, source_id: str, path: Path, text: str, plant: str, plant_part: str) -> list[dict[str, str]]:
        return self._extract_useful_and_rejected(source_id, path, text, plant, plant_part)[0]

    def _extract_useful_and_rejected(
        self, source_id: str, path: Path, text: str, plant: str, plant_part: str
    ) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
        rows: list[dict[str, str]] = []
        rejected: list[dict[str, str]] = []
        for line in self._candidate_segments(text):
            clean = " ".join(line.strip().split())
            if not clean:
                continue
            score, reason = self._usefulness(clean)
            if score < 2:
                rejected.append(
                    {
                        "source_id": source_id,
                        "source_file": str(path),
                        "plant": plant,
                        "plant_part": plant_part,
                        "usefulness_score": str(score),
                        "reject_reason": reason or "no_actionable_compound_ms_uv_rt_evidence",
                        "segment_text": clean[:800],
                    }
                )
                continue
            mz_values = re.findall(r"(?i)(?:m/z|mz|precursor|parent ion)[^\d]{0,12}(\d{2,4}\.\d{2,6})", clean)
            name = self._guess_compound_name(clean)
            compound_class = self._classify_compound(clean, name)
            fragments = ";".join(re.findall(r"(?i)(?:fragment|fragments|product ions?|MS/MS)[^\d]{0,20}((?:\d{2,4}\.\d{1,5}[,;\s]*){1,8})", clean))
            adduct = self._guess_adduct(clean)
            polarity = self._guess_polarity(clean)
            rt_min = self._guess_rt(clean)
            wavelength_nm = self._guess_wavelength(clean)
            evidence_type = self._guess_evidence_type(clean, bool(mz_values), bool(fragments), bool(wavelength_nm), bool(rt_min))
            knowledge_category = self._knowledge_category(bool(mz_values), bool(fragments), bool(wavelength_nm), bool(rt_min), compound_class)
            precursor_values = mz_values or [""]
            for mz in precursor_values:
                rows.append(
                    {
                        "source_id": source_id,
                        "source_file": str(path),
                        "knowledge_category": knowledge_category,
                        "plant": plant,
                        "plant_part": plant_part,
                        "compound_name": name,
                        "compound_class": compound_class,
                        "evidence_type": evidence_type,
                        "precursor_mz": mz,
                        "adduct": adduct,
                        "polarity": polarity,
                        "fragments": fragments,
                        "rt_min": rt_min,
                        "wavelength_nm": wavelength_nm,
                        "usefulness_score": str(score),
                        "useful_filter_reason": reason,
                        "evidence_text": clean[:800],
                    }
                )
        return rows, rejected

    def _targets_from_evidence(self, evidence_rows: list[dict[str, str]]) -> list[dict[str, str]]:
        rows: list[dict[str, str]] = []
        for item in evidence_rows:
            if not item.get("precursor_mz"):
                continue
            rows.append(
                {
                    "source_id": item.get("source_id", ""),
                    "source_file": item.get("source_file", ""),
                    "knowledge_category": item.get("knowledge_category", ""),
                    "compound_name": item.get("compound_name", ""),
                    "compound_class": item.get("compound_class", ""),
                    "precursor_mz": item.get("precursor_mz", ""),
                    "adduct": item.get("adduct", ""),
                    "polarity": item.get("polarity", ""),
                    "fragments": item.get("fragments", ""),
                    "rt_min": item.get("rt_min", ""),
                    "wavelength_nm": item.get("wavelength_nm", ""),
                    "plant": item.get("plant", ""),
                    "plant_part": item.get("plant_part", ""),
                    "evidence_use": "backsearch_target_only",
                    "evidence_type": item.get("evidence_type", ""),
                    "usefulness_score": item.get("usefulness_score", ""),
                    "notes": "auto_extracted_review_required_not_proof_of_current_sample",
                }
            )
        return rows

    def _target_from_csv_row(
        self,
        row: dict[str, str],
        source_id: str,
        path: Path,
        index: int,
        plant: str,
        plant_part: str,
        polarity: str,
        category: str,
    ) -> dict[str, str]:
        compound_name = self._first_csv(row, ["compound", "compound_name", "name", "annotation", "reference_name", "paper_compound"])
        precursor_mz = self._first_csv(row, ["target_mz", "target_precursor_mz", "precursor_mz", "expected_mz", "reference_observed_mz"])
        fragments = self._first_csv(row, ["target_diagnostic_fragments", "diagnostic_fragments", "diagnostic_ms2", "fragments", "reference_ms2"])
        return {
            "source_id": self._first_csv(row, ["target_id", "id", "source_id"]) or f"{source_id}_{index:04d}",
            "source_file": str(path),
            "knowledge_category": category,
            "compound_name": compound_name,
            "compound_class": self._first_csv(row, ["compound_class", "class", "compound_or_family"]),
            "precursor_mz": precursor_mz,
            "adduct": self._first_csv(row, ["adduct", "precursor_type"]) or ("[M-H]-" if polarity == "NEG" else "[M+H]+" if polarity == "POS" else ""),
            "polarity": self._first_csv(row, ["polarity", "ion_mode"]) or polarity,
            "fragments": fragments,
            "rt_min": self._first_csv(row, ["target_rt_min", "target_rt", "rt_min", "reference_rt", "retention_time"]),
            "wavelength_nm": self._first_csv(row, ["wavelength_nm", "lambda_max", "dad_pda_lambda_max"]),
            "plant": self._first_csv(row, ["plant"]) or plant,
            "plant_part": self._first_csv(row, ["plant_part", "part"]) or plant_part,
            "evidence_use": "backsearch_target_only",
            "evidence_type": "historical_target_ms1_ms2_rt" if fragments else "historical_target_ms1_rt",
            "usefulness_score": "8" if fragments else "5",
            "notes": self._first_csv(row, ["source_note", "notes"]) or "historical target imported for automatic raw back-search; not proof of current sample",
        }

    def _first_csv(self, row: dict[str, str], names: list[str]) -> str:
        lowered = {str(key).lower().strip(): key for key in row}
        for name in names:
            value = row.get(name)
            if value not in ("", None):
                return str(value).strip()
            key = lowered.get(name.lower())
            if key is not None and row.get(key) not in ("", None):
                return str(row[key]).strip()
        return ""

    def _candidate_segments(self, text: str) -> list[str]:
        segments: list[str] = []
        for line in re.split(r"[\n\r]+", text):
            clean_line = " ".join(line.strip().split())
            if len(clean_line) >= 12:
                segments.append(clean_line)
            for part in re.split(r"(?<=[.;。；])\s+", clean_line):
                clean_part = " ".join(part.strip().split())
                if len(clean_part) >= 12 and clean_part not in segments:
                    segments.append(clean_part)
        return segments

    def _usefulness(self, line: str) -> tuple[int, str]:
        lowered = line.lower()
        score = 0
        reasons: list[str] = []
        if any(hint in lowered for hint in NAME_HINTS):
            score += 2
            reasons.append("compound_or_class_name")
        if re.search(r"(?i)(?:m/z|mz|precursor|parent ion)[^\d]{0,12}\d{2,4}\.\d{2,6}", line):
            score += 3
            reasons.append("precursor_mz")
        if re.search(r"(?i)(?:fragment|fragments|product ions?|MS/MS)", line):
            score += 2
            reasons.append("ms2_fragment_context")
        if re.search(r"\b\d{3}\s*nm\b", lowered):
            score += 1
            reasons.append("dad_uv_wavelength")
        if re.search(r"(?i)\bRT\b|retention time", line):
            score += 1
            reasons.append("retention_time")
        if re.search(r"\[[^\]]+\][+-]", line):
            score += 1
            reasons.append("adduct")
        return score, ";".join(reasons)

    def _guess_compound_name(self, line: str) -> str:
        lowered = line.lower()
        for hint in NAME_HINTS:
            if hint in lowered:
                return hint
        before_mz = re.split(r"(?i)m/z|mz|precursor|parent ion", line, maxsplit=1)[0].strip(" -:;,.")
        words = before_mz.split()
        return " ".join(words[-5:]) if words else "unknown literature target"

    def _guess_adduct(self, line: str) -> str:
        match = re.search(r"\[[^\]]+\][+-]", line)
        return match.group(0) if match else ""

    def _guess_polarity(self, line: str) -> str:
        lowered = line.lower()
        if "negative" in lowered or "neg" in lowered or "[m-h]-" in lowered:
            return "NEG"
        if "positive" in lowered or "pos" in lowered or "[m+h]+" in lowered:
            return "POS"
        return ""

    def _classify_compound(self, line: str, name: str) -> str:
        lowered = f"{line} {name}".lower()
        checks = [
            ("anthocyanin", ["anthocyanin", "cyanidin", "pelargonidin", "malvidin"]),
            ("flavonol", ["flavonol", "quercetin", "kaempferol", "isorhamnetin", "rutin"]),
            ("flavanol_tannin", ["flavanol", "catechin", "epicatechin", "procyanidin", "tannin"]),
            ("hydroxycinnamic_acid", ["chlorogenic", "caffeoyl", "feruloyl", "coumaroyl", "caffeic acid"]),
            ("flavanone_flavone", ["naringin", "hesperidin", "flavanone", "flavone"]),
            ("limonoid", ["limonin", "nomilin", "limonoid"]),
            ("coumarin", ["coumarin"]),
            ("carotenoid", ["carotenoid", "carotene", "lutein", "zeaxanthin"]),
            ("chlorophyll", ["chlorophyll", "pheophytin"]),
            ("phenolic", ["phenolic", "polyphenol"]),
        ]
        for label, needles in checks:
            if any(needle in lowered for needle in needles):
                return label
        return "unclassified"

    def _knowledge_category(
        self, has_mz: bool, has_fragments: bool, has_wavelength: bool, has_rt: bool, compound_class: str
    ) -> str:
        if has_mz and has_fragments and has_rt:
            return "ms1_ms2_rt_backsearch_target"
        if has_mz and has_fragments:
            return "ms1_ms2_backsearch_target"
        if has_mz:
            return "ms1_only_backsearch_target"
        if has_wavelength and compound_class != "unclassified":
            return "dad_uv_class_screening_hint"
        if compound_class != "unclassified":
            return "compound_class_context"
        return "low_specificity_context"

    def _guess_rt(self, line: str) -> str:
        match = re.search(r"(?i)(?:RT|retention time)[^\d]{0,12}(\d{1,3}\.\d{1,4})", line)
        return match.group(1) if match else ""

    def _guess_wavelength(self, line: str) -> str:
        values = re.findall(r"\b(\d{3})\s*nm\b", line.lower())
        return ";".join(values[:4])

    def _guess_evidence_type(self, line: str, has_mz: bool, has_fragments: bool, has_wavelength: bool, has_rt: bool) -> str:
        types: list[str] = []
        if has_mz:
            types.append("ms1_target")
        if has_fragments:
            types.append("ms2_fragment")
        if has_wavelength:
            types.append("dad_uv")
        if has_rt:
            types.append("rt_anchor")
        if not types:
            types.append("compound_class_context")
        return ";".join(types)

    def _read_sources(self) -> dict[str, dict[str, Any]]:
        if not self.source_json.exists():
            return {}
        data = json.loads(self.source_json.read_text(encoding="utf-8"))
        return {str(item["source_id"]): item for item in data}

    def _read_targets(self) -> dict[str, dict[str, str]]:
        if not self.target_csv.exists():
            return {}
        with self.target_csv.open("r", newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            return {self._target_key(row): {field: row.get(field, "") for field in TARGET_FIELDS} for row in reader}

    def _read_evidence(self) -> dict[str, dict[str, str]]:
        if not self.evidence_csv.exists():
            return {}
        with self.evidence_csv.open("r", newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            return {self._evidence_key(row): {field: row.get(field, "") for field in EVIDENCE_FIELDS} for row in reader}

    def _read_rejected(self) -> dict[str, dict[str, str]]:
        if not self.rejected_csv.exists():
            return {}
        with self.rejected_csv.open("r", newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            return {self._rejected_key(row): {field: row.get(field, "") for field in REJECTED_FIELDS} for row in reader}

    def _write_targets(self, rows: list[dict[str, str]]) -> None:
        with self.target_csv.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=TARGET_FIELDS)
            writer.writeheader()
            for row in sorted(rows, key=lambda item: (item.get("plant", ""), item.get("compound_name", ""), item.get("precursor_mz", ""))):
                writer.writerow({field: row.get(field, "") for field in TARGET_FIELDS})

    def _write_evidence(self, rows: list[dict[str, str]]) -> None:
        with self.evidence_csv.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=EVIDENCE_FIELDS)
            writer.writeheader()
            for row in sorted(rows, key=lambda item: (item.get("plant", ""), item.get("compound_class", ""), item.get("compound_name", ""))):
                writer.writerow({field: row.get(field, "") for field in EVIDENCE_FIELDS})

    def _write_rejected(self, rows: list[dict[str, str]]) -> None:
        with self.rejected_csv.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=REJECTED_FIELDS)
            writer.writeheader()
            for row in sorted(rows, key=lambda item: (item.get("source_file", ""), item.get("segment_text", ""))):
                writer.writerow({field: row.get(field, "") for field in REJECTED_FIELDS})

    def _skill_reference_targets(self, path: Path | None) -> list[dict[str, str]]:
        if not path or not path.exists():
            return []
        with path.open("r", newline="", encoding="utf-8-sig", errors="replace") as handle:
            return list(csv.DictReader(handle))

    def _skill_target_matches(self, row: dict[str, str], plant: str, plant_part: str, polarity: str) -> bool:
        package = str(row.get("plant_rule_package", "")).strip()
        expected_package = PLANT_RULE_PACKAGES.get(plant, "")
        if expected_package and package != expected_package:
            return False
        if not expected_package and package:
            return False
        if not self._route_field_matches(row.get("plant_part", ""), plant_part):
            return False
        ion_mode = str(row.get("ion_mode", "") or row.get("polarity", "")).strip().upper()
        return not ion_mode or not polarity or ion_mode == polarity

    def _kb_target_matches(self, row: dict[str, str], plant: str, plant_part: str, polarity: str) -> bool:
        if not self._route_field_matches(row.get("plant", ""), plant):
            return False
        if not self._route_field_matches(row.get("plant_part", ""), plant_part):
            return False
        row_polarity = str(row.get("polarity", "")).strip().upper()
        return not row_polarity or not polarity or row_polarity == polarity

    def _route_row_from_skill_reference(
        self, row: dict[str, str], plant: str, plant_part: str, polarity: str
    ) -> dict[str, str]:
        name = row.get("possible_exact_name", "") or row.get("conservative_name", "") or row.get("compound_class", "")
        family = row.get("conservative_name", "") or name
        return {
            "target_id": self._stable_target_id("skill", row.get("source_id", ""), name, row.get("precursor_mz", "")),
            "compound": name,
            "compound_or_family": family,
            "target_mz": row.get("precursor_mz", ""),
            "target_rt_min": "",
            "target_diagnostic_fragments": row.get("diagnostic_ms2", ""),
            "adduct": row.get("adduct", ""),
            "polarity": row.get("ion_mode", "") or polarity,
            "plant": plant,
            "plant_part": plant_part,
            "target_source_layer": "skill_literature_reference",
            "target_source_file": "plant_literature_targets.csv",
            "evidence_use": row.get("evidence_use", "") or "backsearch_target_only",
            "source_note": row.get("notes", "") or row.get("evidence_basis", ""),
        }

    def _route_row_from_kb_target(self, row: dict[str, str], plant: str, plant_part: str, polarity: str) -> dict[str, str]:
        name = row.get("compound_name", "") or row.get("compound_class", "") or "unknown literature target"
        return {
            "target_id": self._stable_target_id("kb", row.get("source_id", ""), name, row.get("precursor_mz", "")),
            "compound": name,
            "compound_or_family": row.get("compound_class", "") or name,
            "target_mz": row.get("precursor_mz", ""),
            "target_rt_min": row.get("rt_min", ""),
            "target_diagnostic_fragments": row.get("fragments", ""),
            "adduct": row.get("adduct", ""),
            "polarity": row.get("polarity", "") or polarity,
            "plant": row.get("plant", "") or plant,
            "plant_part": row.get("plant_part", "") or plant_part,
            "target_source_layer": row.get("knowledge_category", "") or "user_literature_or_history_kb",
            "target_source_file": row.get("source_file", ""),
            "evidence_use": row.get("evidence_use", "") or "backsearch_target_only",
            "source_note": row.get("notes", ""),
        }

    def _route_target_key(self, row: dict[str, str]) -> str:
        return "|".join(
            [
                row.get("compound", "").lower(),
                row.get("compound_or_family", "").lower(),
                row.get("target_mz", ""),
                row.get("adduct", ""),
                row.get("polarity", ""),
            ]
        )

    def _stable_target_id(self, prefix: str, source_id: str, name: str, mz: str) -> str:
        digest = hashlib.sha1(f"{prefix}|{source_id}|{name}|{mz}".encode("utf-8", errors="ignore")).hexdigest()[:10]
        return f"{prefix}_{digest}"

    def _norm_route_value(self, value: str) -> str:
        return re.sub(r"[^a-z0-9]+", "_", str(value or "").strip().lower()).strip("_")

    def _route_field_matches(self, stored_value: str, requested_value: str) -> bool:
        stored = str(stored_value or "").strip()
        requested = self._norm_route_value(requested_value)
        if not stored or not requested:
            return True
        parts = {self._norm_route_value(part) for part in re.split(r"[|;,]", stored) if part.strip()}
        return requested in parts

    def _source_id(self, path: Path) -> str:
        digest = hashlib.sha1()
        digest.update(str(path.resolve()).encode("utf-8", errors="ignore"))
        digest.update(str(path.stat().st_size).encode("ascii"))
        return digest.hexdigest()[:12]

    def _target_key(self, row: dict[str, Any]) -> str:
        return "|".join(
            [
                str(row.get("source_id", "")),
                str(row.get("compound_name", "")).lower(),
                str(row.get("precursor_mz", "")),
                str(row.get("adduct", "")),
                str(row.get("polarity", "")),
            ]
        )

    def _evidence_key(self, row: dict[str, Any]) -> str:
        return "|".join(
            [
                str(row.get("source_id", "")),
                str(row.get("compound_name", "")).lower(),
                str(row.get("compound_class", "")),
                str(row.get("precursor_mz", "")),
                str(row.get("evidence_text", ""))[:120],
            ]
        )

    def _rejected_key(self, row: dict[str, Any]) -> str:
        return "|".join(
            [
                str(row.get("source_id", "")),
                str(row.get("usefulness_score", "")),
                str(row.get("segment_text", ""))[:160],
            ]
        )
