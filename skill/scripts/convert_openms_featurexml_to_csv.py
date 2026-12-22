#!/usr/bin/env python
"""Convert OpenMS featureXML to a lightweight CSV for Step 4 auditing."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from xml.etree import ElementTree as ET


def _strip_namespace(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _text_float(node: ET.Element | None, default: float = 0.0) -> float:
    if node is None or node.text is None:
        return default
    try:
        return float(node.text.strip())
    except Exception:
        return default


def parse_featurexml_fallback(path: Path) -> list[dict[str, str]]:
    """Small XML fallback for environments without pyOpenMS."""

    root = ET.parse(path).getroot()
    rows: list[dict[str, str]] = []
    for idx, feature in enumerate(node for node in root.iter() if _strip_namespace(node.tag) == "feature"):
        positions = [node for node in feature if _strip_namespace(node.tag) == "position"]
        rt_sec = _text_float(positions[0] if len(positions) > 0 else None)
        mz = _text_float(positions[1] if len(positions) > 1 else None)
        intensity_node = next((node for node in feature if _strip_namespace(node.tag) == "intensity"), None)
        charge_node = next((node for node in feature if _strip_namespace(node.tag) == "charge"), None)
        quality_node = next((node for node in feature if _strip_namespace(node.tag) == "overallquality"), None)
        rows.append(
            {
                "feature_id": feature.attrib.get("id") or f"openms_{idx + 1:06d}",
                "rt_min": f"{rt_sec / 60.0:.6f}",
                "mz": f"{mz:.6f}",
                "intensity": f"{_text_float(intensity_node):.6g}",
                "charge": str(int(_text_float(charge_node))) if charge_node is not None else "0",
                "quality": f"{_text_float(quality_node):.6g}",
            }
        )
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description="Convert OpenMS featureXML to CSV using pyOpenMS.")
    parser.add_argument("--featurexml", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()

    args.out.parent.mkdir(parents=True, exist_ok=True)
    fields = ["feature_id", "rt_min", "mz", "intensity", "charge", "quality"]
    backend = "pyopenms"
    try:
        import pyopenms as oms

        feature_map = oms.FeatureMap()
        oms.FeatureXMLFile().load(str(args.featurexml), feature_map)
        rows = [
            {
                "feature_id": f"openms_{idx + 1:06d}",
                "rt_min": f"{feature.getRT() / 60.0:.6f}",
                "mz": f"{feature.getMZ():.6f}",
                "intensity": f"{feature.getIntensity():.6g}",
                "charge": feature.getCharge(),
                "quality": f"{feature.getOverallQuality():.6g}",
            }
            for idx, feature in enumerate(feature_map)
        ]
    except Exception as exc:
        backend = f"xml_fallback_no_pyopenms:{exc}"
        rows = parse_featurexml_fallback(args.featurexml)

    with args.out.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    summary = {"featurexml": str(args.featurexml), "out": str(args.out), "features": len(rows), "backend": backend}
    (args.out.parent / "openms_featurexml_conversion_summary.json").write_text(
        json.dumps(summary, ensure_ascii=True, indent=2), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
