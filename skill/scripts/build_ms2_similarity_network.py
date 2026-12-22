from __future__ import annotations

import argparse
import csv
import math
import re
from collections import defaultdict
from pathlib import Path
from typing import Callable


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def to_float(value: str | None, default: float = 0.0) -> float:
    if value in (None, "", "null", "None"):
        return default
    try:
        return float(value)
    except ValueError:
        return default


def parse_fragments(text: str | None, top_n: int) -> list[tuple[float, float]]:
    if not text:
        return []
    out = []
    for token in re.split(r"[;\s]+", text.strip()):
        if ":" not in token:
            continue
        mz_text, intensity_text = token.split(":", 1)
        mz = to_float(mz_text, None)  # type: ignore[arg-type]
        intensity = to_float(intensity_text, None)  # type: ignore[arg-type]
        if mz is not None and intensity is not None and intensity > 0:
            out.append((mz, intensity))
    return sorted(out, key=lambda item: item[1], reverse=True)[:top_n]


def binned_vector(fragments: list[tuple[float, float]], bin_size: float) -> dict[int, float]:
    vec: dict[int, float] = defaultdict(float)
    if not fragments:
        return vec
    max_intensity = max(intensity for _, intensity in fragments) or 1.0
    for mz, intensity in fragments:
        vec[round(mz / bin_size)] += math.sqrt(intensity / max_intensity)
    return dict(vec)


def cosine(a: dict[int, float], b: dict[int, float]) -> tuple[float, int]:
    if not a or not b:
        return 0.0, 0
    shared = set(a) & set(b)
    dot = sum(a[key] * b[key] for key in shared)
    norm_a = math.sqrt(sum(value * value for value in a.values()))
    norm_b = math.sqrt(sum(value * value for value in b.values()))
    if norm_a == 0 or norm_b == 0:
        return 0.0, 0
    return dot / (norm_a * norm_b), len(shared)


def load_matchms_pair_scorer(mode: str, tolerance: float) -> Callable[[list[tuple[float, float]], list[tuple[float, float]], float, float], tuple[float, int]]:
    try:
        import numpy as np
        from matchms import Spectrum
        from matchms.similarity import CosineGreedy, ModifiedCosineGreedy
    except Exception as exc:
        raise RuntimeError(f"matchms backend requested but matchms could not be imported: {exc}") from exc

    similarity = ModifiedCosineGreedy(tolerance=tolerance) if mode == "modified-cosine" else CosineGreedy(tolerance=tolerance)

    def as_spectrum(fragments: list[tuple[float, float]], precursor_mz: float) -> Spectrum | None:
        if not fragments:
            return None
        sorted_fragments = sorted(fragments, key=lambda item: item[0])
        mz = np.array([item[0] for item in sorted_fragments], dtype=float)
        intensities = np.array([item[1] for item in sorted_fragments], dtype=float)
        return Spectrum(mz=mz, intensities=intensities, metadata={"precursor_mz": precursor_mz})

    def score(a_fragments: list[tuple[float, float]], b_fragments: list[tuple[float, float]], a_mz: float, b_mz: float) -> tuple[float, int]:
        a = as_spectrum(a_fragments, a_mz)
        b = as_spectrum(b_fragments, b_mz)
        if a is None or b is None:
            return 0.0, 0
        result = similarity.pair(a, b)
        if hasattr(result, "dtype") and getattr(result.dtype, "names", None):
            return float(result["score"]), int(result["matches"])
        if hasattr(result, "item"):
            item = result.item()
            if isinstance(item, tuple) and len(item) >= 2:
                return float(item[0]), int(item[1])
        return float(result[0]), int(result[1])

    return score


def row_id(index: int) -> str:
    return f"N{index:05d}"


def main() -> None:
    parser = argparse.ArgumentParser(description="Build a simple local MS2 similarity network from discovery rows.")
    parser.add_argument("--features", required=True, help="Discovery/final CSV with top_ms2_fragments")
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--top-n", type=int, default=1200, help="Top rows by area to network")
    parser.add_argument("--top-fragments", type=int, default=20)
    parser.add_argument("--bin-size", type=float, default=0.05)
    parser.add_argument("--min-cosine", type=float, default=0.65)
    parser.add_argument("--min-shared", type=int, default=3)
    parser.add_argument("--similarity-backend", choices=["custom", "matchms"], default="custom")
    parser.add_argument("--matchms-mode", choices=["cosine", "modified-cosine"], default="cosine")
    args = parser.parse_args()

    matchms_scorer = None
    if args.similarity_backend == "matchms":
        matchms_scorer = load_matchms_pair_scorer(args.matchms_mode, args.bin_size)

    rows = read_csv(Path(args.features))
    rows = sorted(rows, key=lambda row: max(to_float(row.get("cluster_max_area")), to_float(row.get("area"))), reverse=True)
    if args.top_n > 0:
        rows = rows[: args.top_n]

    nodes = []
    for idx, row in enumerate(rows, start=1):
        fragments = parse_fragments(row.get("top_ms2_fragments"), args.top_fragments)
        if not fragments:
            continue
        node = dict(row)
        node["network_id"] = row_id(idx)
        node["_fragments"] = fragments
        node["_precursor_mz"] = to_float(row.get("precursor_mz") or row.get("feature_mz") or row.get("representative_mz"))
        if args.similarity_backend == "custom":
            node["_vector"] = binned_vector(fragments, args.bin_size)
        nodes.append(node)

    edges = []
    for i in range(len(nodes)):
        for j in range(i + 1, len(nodes)):
            if matchms_scorer is not None:
                score, shared = matchms_scorer(
                    nodes[i]["_fragments"],
                    nodes[j]["_fragments"],
                    float(nodes[i].get("_precursor_mz") or 0.0),
                    float(nodes[j].get("_precursor_mz") or 0.0),
                )
            else:
                score, shared = cosine(nodes[i]["_vector"], nodes[j]["_vector"])
            if score >= args.min_cosine and shared >= args.min_shared:
                edges.append(
                    {
                        "source": nodes[i]["network_id"],
                        "target": nodes[j]["network_id"],
                        "cosine": f"{score:.3f}",
                        "shared_bins": str(shared),
                        "source_annotation": nodes[i].get("annotation") or nodes[i].get("candidate_name", ""),
                        "target_annotation": nodes[j].get("annotation") or nodes[j].get("candidate_name", ""),
                        "source_class": nodes[i].get("class") or nodes[i].get("chemical_class", ""),
                        "target_class": nodes[j].get("class") or nodes[j].get("chemical_class", ""),
                        "similarity_backend": args.similarity_backend,
                        "similarity_mode": args.matchms_mode if args.similarity_backend == "matchms" else "custom_binned_cosine",
                    }
                )

    parent = {node["network_id"]: node["network_id"] for node in nodes}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for edge in edges:
        union(edge["source"], edge["target"])
    cluster_ids = {}
    for node in nodes:
        root = find(node["network_id"])
        cluster_ids.setdefault(root, f"MS2C{len(cluster_ids) + 1:04d}")
        node["ms2_cluster_id"] = cluster_ids[root]

    node_fields = [field for field in nodes[0].keys() if not field.startswith("_")] if nodes else []
    edge_fields = list(edges[0].keys()) if edges else ["source", "target", "cosine", "shared_bins", "source_annotation", "target_annotation", "source_class", "target_class"]
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / "ms2_network_nodes.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=node_fields)
        writer.writeheader()
        writer.writerows([{k: v for k, v in node.items() if not k.startswith("_")} for node in nodes])
    with (out_dir / "ms2_network_edges.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=edge_fields)
        writer.writeheader()
        writer.writerows(edges)
    with (out_dir / "ms2_network_metrics.txt").open("w", encoding="utf-8") as f:
        f.write("ms2_similarity_network_metrics\n")
        f.write(f"nodes={len(nodes)}\n")
        f.write(f"edges={len(edges)}\n")
        f.write(f"clusters={len(set(node['ms2_cluster_id'] for node in nodes)) if nodes else 0}\n")
        f.write(f"similarity_backend={args.similarity_backend}\n")
        f.write(f"similarity_mode={args.matchms_mode if args.similarity_backend == 'matchms' else 'custom_binned_cosine'}\n")
    print(f"Wrote {out_dir / 'ms2_network_nodes.csv'} ({len(nodes)} nodes)")
    print(f"Wrote {out_dir / 'ms2_network_edges.csv'} ({len(edges)} edges)")


if __name__ == "__main__":
    main()
