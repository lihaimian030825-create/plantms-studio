# Accuracy Gap Closure Plan

Use this file when improving accuracy, deciding what to fix next, or explaining why human review still outperforms the current route.

## Reproducible Routes Checked

- MZmine is the priority feature-table route because its LC-MS workflow starts from raw import, mass detection, chromatogram building, resolving, feature lists, alignment, gap filling, and export.
- SIRIUS is the priority formula/class/structure support route because it has a documented command-line interface and current-run output artifacts can be required.
- Public MS/MS library matching must use current candidate spectra and current library files; matchms or GNPS-compatible MGF routes are acceptable only when output CSVs are merged.
- GNPS Feature-Based Molecular Networking requires a feature table plus MS/MS spectra; it must not be represented by an MGF-only candidate table.

## Gap 1: Stable Feature Table

Required state:

- `run_primary_feature_extraction.py` must write an accepted MZmine/MS-DIAL/vendor/OpenMS/XCMS feature table, or a current `blocked_method_or_license` / `blocked_missing_artifact` state.
- `link_feature_table_to_mgf.py` must write `feature_mgf_ms2_link_audit.csv`.
- Most reportable candidates must not be `no_ms2_link`.

Implementation priority:

1. MZmine batch XML generated from a validated GUI export.
2. MS-DIAL method file after a stable method is exported and reusable.
3. Internal mzML feature export remains `usable_partial`, not a full feature-table route.

## Gap 2: Candidate Identity Assignment

Required state:

- `build_candidate_identity_assignment.py` must run after same-peak and peak evidence exist.
- It must merge plant/manual/literature targets, public-library matches, SIRIUS summaries, and raw diagnostic fragments.
- It must output `putative_identity_table.csv` and `candidate_identity_summary.json`.

Promotion rule:

- Target m/z alone is not enough for a named call.
- Target m/z plus diagnostic fragments can support a tentative family/isomer candidate.
- Library/SIRIUS/literature can strengthen the row only after same-feature MS1-MS2 and peak evidence are present.
- Exact isomers remain unresolved without standards or same-method RT anchors.

## Gap 3: SIRIUS and Public Library Evidence

Required state:

- SIRIUS counts only when CLI/license/account preflight passes and current summary CSVs are merged.
- Public library counts only when candidate spectra are matched against a current library file and `match_public_mgf_library.py` writes a non-empty output.
- Missing SIRIUS, missing library, or login blocks must remain visible in the final evidence table.

## Gap 4: EIC/PeakView Evidence Cards

Required state:

- Every candidate used for a name-level product claim must have an EIC/PeakView/surrogate evidence row.
- PeakView is `complete` only with candidate-level XIC/MS1/MS2 export, screenshot, or filled review rows.
- mzML EIC is `usable_partial` for vendor evidence but valid as conservative peak evidence when the row stays below confirmed naming.

## Benchmark Requirement

Accuracy claims must be evaluated on a fixed dataset set. The benchmark table must include:

- manual/human target count;
- raw recovered target count at <=10 ppm;
- family-level match count;
- exact-name match count;
- raw-recovered but missing-from-final count;
- MGF-only false positives;
- same-peak pass rate;
- rows demoted by missing standard, blank/QC, DAD/PDA, SIRIUS, library, or vendor evidence.

The public spectral layer must also report compound-structure-isolated development, calibration, and blind splits; exact-name precision; exact-name recall; unknown rejection; and isomer-protected calls. If either the precision or recall release gate fails, write a blocked identity release policy and disable automatic exact-name promotion instead of lowering the gate after reading blind labels.
