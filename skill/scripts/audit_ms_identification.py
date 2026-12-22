from __future__ import annotations

import argparse
import csv
import json
import math
import subprocess
import zipfile
from pathlib import Path
from typing import Iterable
from xml.etree import ElementTree as ET


def as_float(value):
    try:
        if value in (None, ""):
            return None
        return float(value)
    except Exception:
        return None


def run(cmd: list[str], cwd: Path) -> None:
    print("Running:", " ".join(cmd))
    subprocess.run(cmd, cwd=cwd, check=True)


def col_to_index(cell_ref: str) -> int:
    letters = "".join(ch for ch in cell_ref if ch.isalpha())
    index = 0
    for ch in letters:
        index = index * 26 + (ord(ch.upper()) - ord("A") + 1)
    return index - 1


def read_shared_strings(zf: zipfile.ZipFile) -> list[str]:
    try:
        xml = zf.read("xl/sharedStrings.xml")
    except KeyError:
        return []
    ns = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    root = ET.fromstring(xml)
    strings = []
    for si in root.findall("x:si", ns):
        parts = [node.text or "" for node in si.findall(".//x:t", ns)]
        strings.append("".join(parts))
    return strings


def read_first_sheet_row(path: Path, row_number: int) -> list:
    ns = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(path) as zf:
        shared = read_shared_strings(zf)
        sheet_xml = zf.read("xl/worksheets/sheet1.xml")
    root = ET.fromstring(sheet_xml)
    row_elem = root.find(f".//x:sheetData/x:row[@r='{row_number}']", ns)
    if row_elem is None:
        return []
    values = []
    for cell in row_elem.findall("x:c", ns):
        ref = cell.attrib.get("r", "")
        idx = col_to_index(ref)
        while len(values) <= idx:
            values.append(None)
        ctype = cell.attrib.get("t")
        v = cell.find("x:v", ns)
        inline = cell.find("x:is/x:t", ns)
        if ctype == "s" and v is not None:
            raw = shared[int(v.text)]
        elif inline is not None:
            raw = inline.text
        elif v is not None:
            raw = v.text
        else:
            raw = None
        num = as_float(raw)
        values[idx] = num if num is not None and ctype != "s" else raw
    return values


def read_excel_row(path: Path, row_number: int) -> dict:
    row = read_first_sheet_row(path, row_number)
    return {
        "peak": row[0] if len(row) > 0 else None,
        "rt_min": as_float(row[1] if len(row) > 1 else None),
        "area": as_float(row[2] if len(row) > 2 else None),
        "formula": row[3] if len(row) > 3 else None,
        "mw": as_float(row[4] if len(row) > 4 else None),
        "expected_mz": as_float(row[5] if len(row) > 5 else None),
        "observed_mz": as_float(row[6] if len(row) > 6 else None),
        "ms2": row[7] if len(row) > 7 else None,
        "ppm_error": as_float(row[8] if len(row) > 8 else None),
        "assignment": row[9] if len(row) > 9 else None,
        "assignment_cn": row[10] if len(row) > 10 else None,
    }


def load_spectrum_table(path: Path) -> Iterable[dict]:
    with path.open("r", encoding="utf-8", errors="ignore", newline="") as f:
        header = None
        for line in f:
            if line.startswith("# index"):
                header = line[2:].strip().split("\t")
                break
            if line.startswith("index\t"):
                header = line.strip().split("\t")
                break
        if header is None:
            raise RuntimeError(f"Could not find spectrum_table header in {path}")
        reader = csv.DictReader(f, fieldnames=header, delimiter="\t")
        for row in reader:
            if row.get("index"):
                yield row


def parse_binary(path: Path) -> list[tuple[float, float]]:
    peaks = []
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) >= 2:
            mz = as_float(parts[0])
            intensity = as_float(parts[1])
            if mz is not None and intensity is not None:
                peaks.append((mz, intensity))
    return peaks


def ppm(a: float, b: float) -> float:
    return (a - b) / b * 1_000_000


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", default=".")
    parser.add_argument("--excel", required=True)
    parser.add_argument("--raw", required=True)
    parser.add_argument("--row", type=int, required=True)
    parser.add_argument("--rt-window-min", type=float, default=0.25)
    parser.add_argument("--mz-ppm", type=float, default=30)
    args = parser.parse_args()

    workspace = Path(args.workspace)
    workspace.mkdir(parents=True, exist_ok=True)
    tools = workspace / "tools"
    msaccess = tools / "msaccess.exe"
    if not msaccess.exists():
        blocked_dir = workspace / "analysis_test" / "msaccess"
        blocked_dir.mkdir(parents=True, exist_ok=True)
        (blocked_dir / "audit_ms_identification_blocked.json").write_text(
            json.dumps(
                {
                    "status": "blocked_method_or_license",
                    "reason": f"Missing {msaccess}; run ensure_proteowizard.py first.",
                    "excel": str(args.excel),
                    "raw": str(args.raw),
                    "row": args.row,
                },
                ensure_ascii=True,
                indent=2,
            ),
            encoding="utf-8",
        )
        raise RuntimeError(f"Missing {msaccess}; run ensure_proteowizard.py first.")

    excel = workspace / args.excel
    raw = workspace / args.raw
    target = read_excel_row(excel, args.row)
    if target["rt_min"] is None or target["observed_mz"] is None:
        raise RuntimeError("Excel row must include RT and observed m/z.")

    outdir = workspace / "analysis_test" / "msaccess"
    outdir.mkdir(parents=True, exist_ok=True)
    spectrum_table = outdir / f"{raw.name}.spectrum_table.tsv"
    if not spectrum_table.exists():
        run([str(msaccess), str(raw), "-o", str(outdir), "-x", "spectrum_table delimiter=tab"], workspace)

    rt_center_sec = target["rt_min"] * 60
    rt_low = rt_center_sec - args.rt_window_min * 60
    rt_high = rt_center_sec + args.rt_window_min * 60
    mz_tol = target["observed_mz"] * args.mz_ppm / 1_000_000

    candidates = []
    for row in load_spectrum_table(spectrum_table):
        if row.get("msLevel") != "ms2":
            continue
        rt = as_float(row.get("rt"))
        prec = as_float(row.get("precursorMZ"))
        if rt is None or prec is None:
            continue
        if rt_low <= rt <= rt_high and abs(prec - target["observed_mz"]) <= mz_tol:
            tic = as_float(row.get("TIC")) or 0
            candidates.append((tic, row))
    candidates.sort(reverse=True, key=lambda item: item[0])
    if not candidates:
        raise RuntimeError("No matching MS2 spectrum found.")

    best = candidates[0][1]
    index = best["index"]
    run(
        [
            str(msaccess),
            str(raw),
            "-o",
            str(outdir),
            "--filter",
            "peakPicking vendor msLevel=1-2",
            "-x",
            f"binary index={index} precision=4",
        ],
        workspace,
    )
    binary = outdir / f"{raw.name}.binary.{index}.txt"
    peaks = sorted(parse_binary(binary), key=lambda p: p[1], reverse=True)[:15]

    expected = [as_float(part) for part in str(target.get("ms2") or "").replace("；", "/").split("/")]
    expected = [x for x in expected if x is not None]
    matched = []
    for exp in expected:
        nearest = min(peaks, key=lambda p: abs(p[0] - exp), default=None)
        if nearest:
            matched.append((exp, nearest[0], nearest[1], abs(nearest[0] - exp)))

    print("\nTarget:")
    for key, value in target.items():
        print(f"  {key}: {value}")
    print("\nBest MS2 spectrum:")
    print(f"  index: {best['index']}")
    print(f"  id: {best['id']}")
    print(f"  rt_min: {float(best['rt']) / 60:.4f}")
    print(f"  precursor_mz: {best['precursorMZ']}")
    if target["expected_mz"]:
        print(f"  ppm_vs_expected: {ppm(float(best['precursorMZ']), target['expected_mz']):.3f}")
    print("\nTop centroided fragments:")
    for mz, intensity in peaks:
        print(f"  {mz:.4f}\t{intensity:.4f}")
    print("\nExpected fragment checks:")
    for exp, obs, intensity, delta in matched:
        print(f"  expected {exp:.4f}, observed {obs:.4f}, delta {delta:.4f}, intensity {intensity:.1f}")


if __name__ == "__main__":
    main()
