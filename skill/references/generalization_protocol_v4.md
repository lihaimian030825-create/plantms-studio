# Generalization Protocol v4

Use this file when the user asks whether the skill can handle arbitrary unfamiliar plant data, or when a result must generalize beyond one corrected dataset.

## Generalization Objective

The skill must behave like a strong analyst on a new exam paper, not memorize one old paper. Success means:
- route the new sample correctly;
- build a broad high-recall search space;
- recover plant/manual/literature targets from raw evidence;
- preserve conflicts instead of deleting them;
- then score strict manuscript-ready evidence separately.

## Strict Coverage Rule

Coverage success is measured at default `<=10 ppm` precursor error unless the instrument/method metadata justifies a stricter threshold. Use a wider search only as rescue:
- `<=10 ppm`: can count as strict coverage/review coverage;
- `>10 ppm`: loose rescue only, never strict coverage, never paper-main evidence by itself.

Run:

```powershell
python {SKILL_DIR}\scripts\score_target_coverage.py --audit <target_backsearch_audit.csv> --out-dir <analysis\target_coverage_score> --max-ppm 10
```

## Unknown Sample Strategy

For every unfamiliar dataset:
1. Route by plant/sample prefix, part, flower/nonflower state, and polarity.
2. Select plant-specific targets if the package exists.
3. If no package exists, build a provisional package from at least:
   - one recent review or representative LC-MS/MS paper for the species/genus;
   - common plant class targets for that tissue and polarity;
   - broad public spectral-library classes.
4. Build `high_recall_targets.csv`.
5. Search the full raw feature universe, not only final candidates.
6. Score strict 10 ppm coverage.
7. Only then apply evidence gates for manuscript use.

## Methods to Combine

Use a union of methods, because no single method finds everything:
- feature-based raw discovery from mzML/MGF;
- plant/tissue/polarity literature target expansion;
- manual/screenshot target back-search;
- public experimental MS/MS library search;
- diagnostic fragments and neutral losses;
- SIRIUS/CSI/CANOPUS and MetFrag as formula/class/structure support;
- MS2 molecular networking to catch families;
- adduct/isotope/in-source fragment review;
- EIC/PeakView or mzML-derived peak image review;
- false-negative audit after every run.

## Evaluation Rule

Do not validate the skill on the same dataset it was optimized on. Keep an evaluation set:
- at least one known/manual table for each supported plant package;
- at least one unfamiliar plant/tissue dataset;
- one positive-ion anthocyanin-rich case;
- one negative-ion phenolic/flavonoid case;
- one difficult no-standards/no-QC case.

For each case report:
- high-recall targets;
- strict 10 ppm recovered/review coverage;
- loose rescue count;
- not-covered count;
- beyond-reference candidate count;
- beyond-reference candidates split by main-table, high-priority review, and low-priority review;
- final manuscript-main count;
- false negatives with reason.

## Reference Table Is a Floor

When a manual, senior-student, supervisor, or literature table exists, use it as the minimum benchmark, not the answer key ceiling.

Required outputs:
- `independent_candidate_universe.csv` or equivalent raw-discovery/evidence-matrix outputs created before reference-table comparison;
- `target_backsearch_audit.csv`: whether the workflow covers the reference targets;
- `target_coverage_summary.json`: strict 10 ppm coverage score;
- `beyond_manual_candidates.csv`: candidates found by the workflow that are not in the reference table.

Run:

```powershell
python {SKILL_DIR}\scripts\find_beyond_manual_candidates.py --manual-targets <manual_targets.csv> --candidates <candidate_table.csv> --out-dir <analysis\beyond_manual_candidates> --mz-ppm 10
```

Do not claim the workflow is better than a human first pass unless it covers the reference rows and produces defensible beyond-reference candidates.

## Anti-Reverse-Fitting Rule

The workflow must not learn the answer by looking only at the reference table. Use this order:
1. Create route and raw QA.
2. Build independent raw candidate universe from full mzML/MGF/feature table, plant-specific rules, public libraries, and in-silico support.
3. Freeze or save the independent candidate outputs.
4. Only then load the manual/reference table for audit.
5. Compare both directions: missing reference targets and beyond-reference candidates.

If this order is not followed, label the run `reverse_fitted_to_reference` and do not use it as evidence that the skill generalizes.

## Writing Rule

When reporting results, always say:
- "strict coverage" for <=10 ppm recovered targets;
- "loose rescue" for >10 ppm;
- "paper-main" only after evidence gates;
- "review" for m/z/RT/name conflicts.

