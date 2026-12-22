from __future__ import annotations

import argparse
import csv
from collections import Counter
from pathlib import Path


def read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate manuscript Methods/Results draft text from gated LC-MS evidence.")
    parser.add_argument("--main-table", required=True)
    parser.add_argument("--library-support")
    parser.add_argument("--supplementary")
    parser.add_argument("--missing-targets")
    parser.add_argument("--rt-report")
    parser.add_argument("--area-report")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    main_rows = read_csv(Path(args.main_table))
    library_rows = read_csv(Path(args.library_support)) if args.library_support else []
    supplementary = read_csv(Path(args.supplementary)) if args.supplementary else []
    missing = read_csv(Path(args.missing_targets)) if args.missing_targets else []
    classes = Counter(row.get("chemical_class", "") or "unclassified" for row in main_rows)
    buckets = Counter(row.get("manuscript_bucket", "") for row in main_rows)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as f:
        f.write("# Draft Manuscript Text\n\n")
        f.write("## Methods draft\n\n")
        f.write(
            "LC-MS/MS raw data were processed using a reproducible feature-detection and annotation workflow. "
            "Candidate annotations were evaluated using precursor mass accuracy, MS/MS diagnostic fragments, "
            "blank/background filtering, public experimental MS/MS library matching where available, and local MS2 similarity networking. "
            "Annotations were reported according to evidence level: named MS1+MS2 candidates were retained in the main tentative table, "
            "whereas class-only, network-only, MS1-only, and weak public-library matches were placed in supplementary verification tables. "
            "Public-library matches were not treated as authentic-standard confirmations because retention time and isomeric identity require standard evidence.\n\n"
        )
        f.write(
            "Absolute quantification was not reported unless complete calibration curves, sample mass, extraction volume, and dilution metadata were supplied. "
            "Level 1 identifications require authentic standard retention time, precursor ion, and MS/MS agreement.\n\n"
        )
        f.write("## Results draft\n\n")
        f.write(
            f"After manuscript-level evidence gating, {len(main_rows)} tentative qualitative annotations were retained for the main table. "
            f"These included {buckets.get('manuscript_main_tentative', 0)} named tentative annotations and "
            f"{buckets.get('manuscript_isomer_group', 0)} isomer/group-level annotations. "
            f"An additional {len(library_rows)} public MS/MS library matches were retained as supporting evidence, "
            f"while {len(supplementary)} lower-confidence or class-level candidates were assigned to supplementary verification tables. "
        )
        if missing:
            f.write(
                f"Compared with the reference target list, {len(missing)} compounds remained not found under strict evidence rules and were not forced into the final table. "
            )
        f.write("\n\n")
        f.write("Main-table chemical classes were distributed as follows: ")
        f.write("; ".join(f"{klass}: {count}" for klass, count in sorted(classes.items())))
        f.write(".\n\n")
        f.write("## Limitations to state\n\n")
        f.write(
            "- Isomeric flavonoids, catechin/epicatechin-type compounds, acylated anthocyanins, and glycosylation-position isomers remain tentative without authentic standard RT or orthogonal structural evidence.\n"
        )
        f.write("- SIRIUS/CSI:FingerID/CANOPUS evidence should be omitted unless a valid license/subscription run is available.\n")
        f.write("- Peak areas are method-consistent within the current workflow but should not be described as exact reproductions of old tables unless the peak-area audit passes.\n")
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
