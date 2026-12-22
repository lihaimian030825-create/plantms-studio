from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import math
import re
from pathlib import Path
from typing import Any


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def to_float(value: str | None, default: float = 0.0) -> float:
    if value in (None, "", "NA", "nan", "None"):
        return default
    try:
        return float(str(value).split()[0])
    except ValueError:
        return default


def parse_fragments(text: str | None, top_n: int, min_relative: float) -> list[tuple[float, float]]:
    if not text:
        return []
    fragments: list[tuple[float, float]] = []
    for token in re.split(r"[;\s]+", text.strip()):
        if ":" not in token:
            continue
        mz_text, intensity_text = token.split(":", 1)
        mz = to_float(mz_text, math.nan)
        intensity = to_float(intensity_text, math.nan)
        if math.isfinite(mz) and math.isfinite(intensity) and intensity > 0:
            fragments.append((mz, intensity))
    if not fragments:
        return []
    max_intensity = max(intensity for _, intensity in fragments)
    kept = [(mz, intensity) for mz, intensity in fragments if intensity / max_intensity >= min_relative]
    return sorted(kept, key=lambda item: item[1], reverse=True)[:top_n]


def feature_id(row: dict[str, str], index: int) -> str:
    for key in ("feature_id", "Feature ID", "Sample Feature ID", "peak_id", "Peak", "network_id"):
        if row.get(key):
            return row[key]
    return f"MLF{index:05d}"


def precursor_mz(row: dict[str, str]) -> float:
    for key in ("precursor_mz", "feature_mz", "representative_mz", "MS actual", "Precursor m/z"):
        value = to_float(row.get(key), math.nan)
        if math.isfinite(value):
            return value
    return 0.0


def row_area(row: dict[str, str]) -> float:
    return max(to_float(row.get("cluster_max_area")), to_float(row.get("area")), to_float(row.get("max_area")))


def result_score(value: Any) -> float:
    if hasattr(value, "dtype") and getattr(value.dtype, "names", None):
        for name in ("score", "Spec2Vec_score", "ms2ds_score"):
            if name in value.dtype.names:
                return float(value[name])
    if hasattr(value, "item"):
        item = value.item()
        if isinstance(item, tuple):
            return float(item[0])
        try:
            return float(item)
        except (TypeError, ValueError):
            pass
    if isinstance(value, tuple):
        return float(value[0])
    return float(value)


def package_status() -> dict[str, Any]:
    status = {}
    for package in ("matchms", "spec2vec", "ms2deepscore", "gensim"):
        status[package] = "available" if importlib.util.find_spec(package) else "missing"
    return status


def build_spectrum(mz_intensity: list[tuple[float, float]], precursor: float, ion_mode: str | None = None) -> Any:
    import numpy as np
    from matchms import Spectrum

    ordered = sorted(mz_intensity, key=lambda item: item[0])
    max_intensity = max((intensity for _, intensity in ordered), default=1.0) or 1.0
    metadata = {"precursor_mz": precursor}
    if ion_mode:
        metadata["ionmode"] = ion_mode
    return Spectrum(
        mz=np.array([mz for mz, _ in ordered], dtype=float),
        intensities=np.array([intensity / max_intensity for _, intensity in ordered], dtype=float),
        metadata=metadata,
    )


def load_spec2vec(model_path: str | None, weights_path: str | None, intensity_power: float) -> Any | None:
    if not model_path:
        return None
    model_file = Path(model_path)
    if not model_file.exists():
        raise FileNotFoundError(f"Spec2Vec model not found: {model_file}")
    from spec2vec import Spec2Vec

    if weights_path:
        weights_file = Path(weights_path)
        if not weights_file.exists():
            raise FileNotFoundError(f"Spec2Vec weights not found: {weights_file}")
        from spec2vec.serialization import import_model

        model = import_model(model_file, weights_file)
    else:
        from gensim.models import Word2Vec

        model = Word2Vec.load(str(model_file))
    return Spec2Vec(model=model, intensity_weighting_power=intensity_power, progress_bar=False)


def load_ms2deepscore(model_path: str | None) -> Any | None:
    if not model_path:
        return None
    model_file = Path(model_path)
    if not model_file.exists():
        raise FileNotFoundError(f"MS2DeepScore model not found: {model_file}")
    from ms2deepscore import MS2DeepScore
    from ms2deepscore.models import load_model

    return MS2DeepScore(load_model(str(model_file)), progress_bar=False)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build optional Spec2Vec/MS2DeepScore evidence for MS2 feature similarity. "
        "This layer is for prioritization/review only, not final identification."
    )
    parser.add_argument("--features", required=True, help="Feature CSV with top_ms2_fragments")
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--top-n", type=int, default=300)
    parser.add_argument("--top-fragments", type=int, default=30)
    parser.add_argument("--min-relative", type=float, default=0.01)
    parser.add_argument("--min-score", type=float, default=0.70)
    parser.add_argument("--top-pairs-per-feature", type=int, default=5)
    parser.add_argument("--spec2vec-model")
    parser.add_argument("--spec2vec-weights")
    parser.add_argument("--spec2vec-intensity-power", type=float, default=0.5)
    parser.add_argument("--ms2deepscore-model")
    parser.add_argument("--ion-mode", choices=["positive", "negative"])
    parser.add_argument("--preflight-only", action="store_true")
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    preflight: dict[str, Any] = {
        "purpose": "Spec2Vec/MS2DeepScore auxiliary similarity layer; not identification proof.",
        "package_status": package_status(),
        "spec2vec_model": args.spec2vec_model or "",
        "spec2vec_weights": args.spec2vec_weights or "",
        "ms2deepscore_model": args.ms2deepscore_model or "",
        "spec2vec_enabled": bool(args.spec2vec_model),
        "ms2deepscore_enabled": bool(args.ms2deepscore_model),
        "limitations": [],
    }
    if not args.spec2vec_model:
        preflight["limitations"].append("Spec2Vec package may be installed, but no trained Word2Vec model was supplied.")
    if not args.ms2deepscore_model:
        preflight["limitations"].append("MS2DeepScore package may be installed, but no trained SiameseSpectralModel file was supplied.")
    if args.ms2deepscore_model and not args.ion_mode:
        preflight["limitations"].append("MS2DeepScore model was supplied, but --ion-mode positive/negative is required.")
        preflight["status"] = "blocked_missing_ion_mode"
        (out_dir / "ml_similarity_preflight.json").write_text(json.dumps(preflight, ensure_ascii=True, indent=2), encoding="utf-8")
        write_csv(
            out_dir / "ml_similarity_edges.csv",
            [],
            [
                "source_feature_id",
                "target_feature_id",
                "source_precursor_mz",
                "target_precursor_mz",
                "score",
                "score_type",
                "evidence_use",
                "note",
            ],
        )
        print(json.dumps(preflight, ensure_ascii=True, indent=2))
        return 0
    if args.preflight_only or (not args.spec2vec_model and not args.ms2deepscore_model):
        preflight["status"] = "preflight_only_no_ml_scores"
        (out_dir / "ml_similarity_preflight.json").write_text(json.dumps(preflight, ensure_ascii=True, indent=2), encoding="utf-8")
        write_csv(
            out_dir / "ml_similarity_edges.csv",
            [],
            [
                "source_feature_id",
                "target_feature_id",
                "source_precursor_mz",
                "target_precursor_mz",
                "score",
                "score_type",
                "evidence_use",
                "note",
            ],
        )
        print(json.dumps(preflight, ensure_ascii=True, indent=2))
        return 0

    rows = sorted(read_csv(Path(args.features)), key=row_area, reverse=True)
    if args.top_n > 0:
        rows = rows[: args.top_n]

    spectra = []
    for idx, row in enumerate(rows, start=1):
        fragments = parse_fragments(row.get("top_ms2_fragments"), args.top_fragments, args.min_relative)
        if not fragments:
            continue
        spectrum = build_spectrum(fragments, precursor_mz(row), args.ion_mode)
        spectra.append(
            {
                "feature_id": feature_id(row, idx),
                "annotation": row.get("annotation") or row.get("candidate_name") or row.get("Tentative identification") or "",
                "precursor_mz": precursor_mz(row),
                "spectrum": spectrum,
            }
        )

    spec2vec = load_spec2vec(args.spec2vec_model, args.spec2vec_weights, args.spec2vec_intensity_power)
    ms2deep = load_ms2deepscore(args.ms2deepscore_model)
    documents = None
    if spec2vec is not None:
        from spec2vec import SpectrumDocument

        documents = [SpectrumDocument(item["spectrum"], n_decimals=2) for item in spectra]

    pair_rows: list[dict[str, Any]] = []
    per_feature_counts: dict[tuple[str, str], int] = {}

    def add_pair(i: int, j: int, score: float, score_type: str) -> None:
        if score < args.min_score:
            return
        source = spectra[i]
        target = spectra[j]
        key = (source["feature_id"], score_type)
        if per_feature_counts.get(key, 0) >= args.top_pairs_per_feature:
            return
        per_feature_counts[key] = per_feature_counts.get(key, 0) + 1
        pair_rows.append(
            {
                "source_feature_id": source["feature_id"],
                "target_feature_id": target["feature_id"],
                "source_annotation": source["annotation"],
                "target_annotation": target["annotation"],
                "source_precursor_mz": f"{source['precursor_mz']:.6f}",
                "target_precursor_mz": f"{target['precursor_mz']:.6f}",
                "score": f"{score:.4f}",
                "score_type": score_type,
                "evidence_use": "review_prioritization_only",
                "note": "ML spectral similarity supports review/networking only; it does not confirm identity.",
            }
        )

    for i in range(len(spectra)):
        scored_for_i: list[tuple[int, float, str]] = []
        for j in range(i + 1, len(spectra)):
            if spec2vec is not None and documents is not None:
                scored_for_i.append((j, result_score(spec2vec.pair(documents[i], documents[j])), "spec2vec"))
            if ms2deep is not None:
                scored_for_i.append((j, result_score(ms2deep.pair(spectra[i]["spectrum"], spectra[j]["spectrum"])), "ms2deepscore"))
        for j, score, score_type in sorted(scored_for_i, key=lambda item: item[1], reverse=True):
            add_pair(i, j, score, score_type)

    fieldnames = [
        "source_feature_id",
        "target_feature_id",
        "source_annotation",
        "target_annotation",
        "source_precursor_mz",
        "target_precursor_mz",
        "score",
        "score_type",
        "evidence_use",
        "note",
    ]
    write_csv(out_dir / "ml_similarity_edges.csv", pair_rows, fieldnames)
    preflight["status"] = "ml_scores_written"
    preflight["input_rows"] = len(rows)
    preflight["spectra_used"] = len(spectra)
    preflight["pair_rows"] = len(pair_rows)
    preflight["min_score"] = args.min_score
    preflight["top_pairs_per_feature"] = args.top_pairs_per_feature
    (out_dir / "ml_similarity_preflight.json").write_text(json.dumps(preflight, ensure_ascii=True, indent=2), encoding="utf-8")
    print(json.dumps(preflight, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
