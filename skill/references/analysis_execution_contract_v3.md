# Analysis Execution Contract v3

Use this contract for every new, disputed, rerun, or manuscript-count LC-MS/MS plant analysis. Read `strict_execution_enforcement.md` first. This file is the workflow sequence contract; strict enforcement controls wording, stop rules, artifact status, and final-reporting blocks. If older notes conflict with this file, follow this file and keep the older note only as background.

## Goal

Analyze like a careful human analyst with stronger tooling:
1. understand the sample;
2. build an independent raw-data candidate universe before seeing any reference table as an answer;
3. build a high-recall search space;
4. search targets back against raw evidence;
5. inspect peak-first MS1-EIC-MS2 linkage;
6. use manual/reference tables only as external audit;
7. then decide what is manuscript-main, supplementary/review, or not reportable.

The workflow has two separate success metrics:
- `coverage_success`: the high-recall candidate universe covers manual/literature/plant-expected targets better than a manual first pass at default `<=10 ppm`; wider searches are rescue only and do not count as strict coverage;
- `paper_success`: strict evidence gates leave only defensible rows.

Do not confuse these metrics. A strict table with few rows remains correct when the evidence is weak, but it does not prove the search was complete.

Manual/reference tables are audit inputs, not ground truth. Human analysts can be wrong. Use raw m/z, RT, MS2, EIC, standards, and orthogonal evidence as the authority.

## Non-Negotiable Gates

### Gate 1: Route Controls Everything

Input:
- filename/folder/user metadata;
- raw file pair status;
- conversion audit after raw conversion; if conversion has not run, record `blocked_missing_artifact`.

Required output:
- `lcmsms_agent_state.json`;
- `strict_entry_gate_manifest.json`;
- `analysis_route.json`.

Rules:
- Run `scripts/run_lcmsms_analysis_agent.py` before conversion. Missing plant, real plant part, anthocyanin present/absent state, or polarity must stop with `blocked_missing_sample_metadata`. Legacy CLI values `flower` and `nonflower` encode anthocyanin present and absent; they do not encode plant tissue.
- A non-English plant name that is not mapped to a stable code must stop with `blocked_invalid_sample_metadata`; do not continue with a generic placeholder route.
- Pass the resulting `lcmsms_agent_state.json`, `strict_entry_gate_manifest.json`, and raw file into the final orchestrator with `--agent-state`, `--entry-gate-manifest`, and `--raw-file`. The final orchestrator must reject missing, blocked, incomplete, reused, raw-file-mismatched, or polarity-conflicting Agent state and manifest artifacts.
- The route must contain plant/sample prefix, real plant part, anthocyanin state, and polarity.
- If any of these four fields is unclear, stop before annotation.
- The route decides plant-specific target package, allowed adducts, priority classes, downweighted classes, and required target back-search.
- Generic fruit/plant rules are forbidden when a plant-specific package exists.

### Gate 2: Raw Evidence Must Be Readable

Required output:
- `dual_conversion_audit.json` or equivalent raw QA report.

Rules:
- mzML provides chromatographic/MS1 context.
- MGF provides MS2 spectra.
- If mzML/MGF linkage is weak, exact naming is blocked.
- If raw QA is missing, output is `screening_only`; paper-main and final paper-ready claims are blocked.

### Gate 3: High-Recall Target Set

Required output:
- `feature_first_fresh_initial_screening_candidates.csv`.
- `feature_first_fresh_initial_screening_count_summary.csv`.
- `feature_first_fresh_initial_screening_summary.json`.
- `high_recall_targets.csv`.
- `independent_candidate_universe` from raw discovery before reference-table comparison.

First detect chromatographic MS1 features from an accepted external table or the general-install OpenMS route. Link MS2 to those features, then retain every usable MS2-linked feature before applying identity rules. This step must not use an old candidate-name table as input:

```powershell
python {SKILL_DIR}\scripts\extract_openms_feature_table.py --mzml <sample.mzML> --out-dir <analysis\openms_feature_detection>
python {SKILL_DIR}\scripts\link_feature_table_to_mgf.py --feature-table <analysis\openms_feature_detection\openms_features_standard.csv> --mgf <sample.mgf> --out-dir <analysis\feature_ms2_link>
python {SKILL_DIR}\scripts\build_peak_first_candidate_universe.py --feature-ms2-link-audit <analysis\feature_ms2_link\feature_mgf_ms2_link_audit.csv> --out-dir <analysis\feature_first_fresh_screening> --polarity <POS_or_NEG>
```

`build_feature_first_fresh_screening.py` is a legacy MGF/rule fallback only. It must land as `screening_only` and cannot claim that a chromatographic feature table was created.

The summary JSON must contain `old_candidate_table_used_as_input=false`. If the summary is missing, if this field is true, or if `fresh_initial_screening_rows` is absent from the count summary, stop and report `blocked_feature_first_fresh_screening_missing`. Do not answer whether the old candidate pool is complete and do not give a final initial-screening count.

Required count layers:

- `input_feature_spectra_total`: all feature spectra in the feature export.
- `features_with_min_ms2_peaks_screened`: feature spectra eligible for rule screening.
- `fresh_initial_screening_rows`: high-recall feature-first initial screening rows.
- `target_mz_rows`: rows matching a target precursor at the declared ppm.
- `target_mz_plus_expected_fragment_rows`: stronger screening subset with target precursor plus expected fragment evidence.
- `generic_class_only_rows`: broad class-only rows that need later demotion or confirmation.

Then build the high-recall target/search space by unioning:
- plant-specific literature targets selected from route;
- user/manual/senior-student/screenshot targets;
- broad class targets for the plant part and polarity;
- diagnostic neutral-loss/aglycone targets for route-priority classes.

Command:

```powershell
python {SKILL_DIR}\scripts\build_high_recall_target_set.py --inputs <selected_plant_literature_targets.csv> <manual_or_screenshot_targets.csv> --out-dir <analysis\high_recall_targets> --require-mz
```

Rules:
- Produce the independent candidate universe first. It can use plant-specific literature and raw open-discovery rules, but it must not be copied from the manual/reference table.
- The independent universe must start from the feature-first fresh screening pool, not from an MGF/rule candidate-name table. MGF/rule/library/manual candidate tables are allowed only as targeted back-search, evidence, or curation-gap layers after the feature-first pool exists.
- When a full raw feature/MS2 universe exists, run independent full-raw target rescue against the route/literature/broad high-recall target set before final reporting. Required output: `00_independent_full_raw_target_rescue\target_backsearch_audit.csv`. Raw-recovered independent targets must enter the review layer even when they failed feature-first screening. This preserves recall while keeping strict manuscript promotion gates separate.
- A previous candidate table, such as a 63-row screening table, is not a completeness denominator. Compare it against the fresh feature-first pool only after the fresh pool is built.
- Do this before strict evidence gates.
- Do not rely on final-table rows as the search space.
- If a human table exists, every human row must appear in the target set or the omission must be explained.

### Gate 4: Target Back-Search

Required output:
- `target_backsearch_audit.csv`.
- `target_coverage_summary.json` scored at `--max-ppm 10`.
- `manual_target_false_negative_audit.csv` whenever a manual, senior-student, screenshot, literature, or supervisor target table exists.

Rules:
- Search every high-recall target against raw feature universe by precursor m/z/adduct/polarity, RT when comparable, diagnostic MS2, and name/family synonyms.
- Classify targets as recovered, family-unresolved, name-conflict, RT-shift review, MS1-only, MS2-without-diagnostic, or not found.
- Recovered and conflict rows must enter the Step 6 evidence matrix or a curation gap audit.
- Manual/screenshot targets must be passed into the final orchestrator with `--manual-targets` and `--raw-feature-universe`. Passing them only to an ad hoc comparison script is not execution.
- The final orchestrator must write `00_manual_target_backsearch\target_backsearch_audit.csv`, `00_high_recall_target_union\high_recall_targets_with_manual_union.csv`, `00_merged_target_backsearch_audit\target_backsearch_audit_merged.csv`, and `manual_target_false_negative_audit.csv`.
- If a raw-recovered manual target is missing from the final master table, or appears only as an unnamed feature, final status must be `blocked_manual_target_coverage_gap`. Report the result as incomplete until the row is added, conservatively demoted with an explicit reason, or blocked by RT/isomer/PeakView evidence.
- Score coverage with:
```powershell
python {SKILL_DIR}\scripts\score_target_coverage.py --audit <target_backsearch_audit.csv> --out-dir <analysis\target_coverage_score> --max-ppm 10
```
- If a target is found only beyond 10 ppm, report it as `loose_rescue_not_strict_coverage`.

### Gate 5: Peak-First Feature/EIC/MS1-MS2 Linkage

Required outputs when paper-grade or disputed:
- feature table or explicit feature-table blocked state;
- MS1-MS2 link audit;
- `ms2_acquisition_gap_list.csv`, `ms2_targeted_acquisition_top.csv`, and `ms2_acquisition_gap_summary.json`;
- candidate-to-feature same-peak audit;
- EIC/peak image audit or PeakView/manual review table.

Rules:
- Build the chromatographic peak/feature first, then annotate it. Do not start from an MGF MS2 scan and treat the scan RT as a real peak.
- After feature-to-MS2 linkage, write a complete acquisition-gap table for every feature without usable linked MS2 and a bounded priority queue for targeted MS2 or iterative-exclusion DDA. This priority ranks acquisition need and signal abundance; it is not identity confidence.
- Read `peak_first_feature_workflow.md` whenever a user says a reported row has no visible peak, when PeakView screenshots disagree with the table, or when the run uses MGF fallback.
- MS1 and MS2 must belong to the same chromatographic feature before exact naming.
- After any candidate table is built from MGF, library, rule, SIRIUS, PubChem, or literature evidence, run candidate-to-feature same-peak audit against the feature-MS2 link table:
```powershell
python {SKILL_DIR}\scripts\audit_candidate_to_feature_same_peak.py --candidates <candidate_table.csv> --feature-ms2-link-audit <analysis\feature_ms2_link\feature_mgf_ms2_link_audit.csv> --out-dir <analysis\candidate_to_feature_same_peak_audit> --ppm-tolerance 10 --rt-tolerance-min 0.20 --min-fragments 4
```
- A candidate row with `same_peak_status` other than `strict_ms1_ms2_same_peak_pass` must not enter `manuscript_main_tentative`. `ambiguous_same_peak_review`, `weak_same_peak_review`, `feature_peak_found_but_candidate_ms2_not_exact_linked_scan`, and `no_feature_match_10ppm_0p20min` must remain review or do-not-report until stronger vendor/manual evidence resolves the conflict.
- EIC confirms signal and approximate peak behavior, but manual/PeakView review is still needed for borderline peaks, coelution, shoulder peaks, blank signals, or off-apex MS2.
- When the user asks for PeakView, when PeakView evidence is claimed, or when peaks are disputed, TIC-only vendor export is insufficient. Candidate-level PeakView XIC text export, screenshot, or filled manual review must exist and must be merged. If only TIC exists, set `PeakView_candidate_XIC_vendor_review=usable_partial` and do not describe PeakView as fully used.
- If feature table tools are installed but no method/batch/export exists, report blocked, not used.
- An MGF-only candidate cannot enter `manuscript_main_tentative`. MGF can create high-recall review candidates only. Main-table promotion requires a peak-reality artifact: accepted vendor/MS-DIAL/MZmine/OpenMS feature table, `eic_peak_image_audit.csv`, or filled PeakView/manual review.
- If EIC/PeakView shows no target-RT peak, flat/noise-only trace, dominant neighboring peak, or MS2 acquired off-apex, set `final_bucket=do_not_report_without_more_evidence` unless a stronger same-method feature export or standard proves the peak.
- When an accepted feature detector misses a manual/literature target, prepare targeted EIC rescue only for targets absent by m/z and RT. Accept only `local_peak_pass` or `local_peak_review` into supplementary review. Keep `EIC pass + no verified same-RT MS2` explicitly separate from strict feature-MS2 linkage.

### Gate 6: Tool Evidence Ledger

Required output:
- `tool_integration_gap_report.csv`;
- `workflow_gate_manifest.csv`.

Command:

```powershell
python {SKILL_DIR}\scripts\build_workflow_gate_manifest.py --analysis-dir <analysis\sample> --out-dir <analysis\sample\workflow_gate_manifest> --high-recall-required --strict-final
```

Rules:
- Installed is not used.
- Prepared is not used.
- Login blocked is not used.
- Missing trained model is not used.
- A tool is used only when its artifact is present and merged into the evidence chain.
- Use `--peakview-required` whenever the user requested PeakView, a PeakView screenshot/export exists, or the final answer claims PeakView evidence. This flag must block final reporting when only TIC exists and candidate-level XIC/manual review is missing:
```powershell
python {SKILL_DIR}\scripts\build_workflow_gate_manifest.py --analysis-dir <analysis\sample> --out-dir <analysis\sample\workflow_gate_manifest> --high-recall-required --strict-final --feature-table-required --peakview-required
```

### Gate 7: Evidence Matrix

Required output:
- candidate evidence matrix built from the full high-recall/open-discovery union.

Evidence layers:
- standards / same-method RT anchors;
- PeakView/EIC/feature linkage;
- PDA/DAD;
- public MS/MS library;
- diagnostic fragments / neutral losses;
- SIRIUS/CSI/CANOPUS/MetFrag;
- PubChem/external identifiers;
- Q1 or otherwise declared literature support;
- MS2 network / ML similarity for prioritization only.

Rules:
- Step 6 must not score an MS2-scan-only row as paper-main. First check Gate 5 peak reality and MS1-MS2 alignment.
- SIRIUS and PubChem are support, not proof.
- Literature is target expansion and plausibility, not proof.
- Exact isomers remain unresolved without standards or same-method RT anchors.
- Identity evidence must execute after feature detection and feature-to-MS2 linkage in this order: experimental MS/MS library matching, conservative candidate assignment, PubChem entity resolution for exact names, literature discovery/evidence intake, and substance-reference closure.
- `substance_reference_evidence.csv` is required for final named rows. Exact names missing both a PubChem entity and a strong experimental MS/MS library match must be demoted; literature discovery alone cannot preserve an exact name.

### Gate 8: Final Reporting

Required outputs:
- count ladder;
- curation gap audit;
- beyond-manual candidate audit when a manual/reference table exists;
- manuscript-main table;
- supplementary/high-priority review table;
- limitations report.

Rules:
- Report high-recall count and strict manuscript-main count separately.
- If manual/human rows were supplied, state how many were recovered exactly, recovered as family, conflicted, RT-shifted, MS1-only, or not found.
- Also report what the workflow found beyond the manual/reference list:
```powershell
python {SKILL_DIR}\scripts\find_beyond_manual_candidates.py --manual-targets <manual_targets.csv> --candidates <candidate_table.csv> --out-dir <analysis\beyond_manual_candidates> --mz-ppm 10
```
- A result does not beat a human first pass unless it both covers the manual/reference rows and produces defensible beyond-manual candidates.
- If the independent candidate universe was produced after looking only at the manual/reference table, mark the comparison invalid as `reverse_fitted_to_reference`.
- If `manual_target_false_negative_audit.csv` reports raw-recovered missing targets, put those rows before any final summary. Do not bury them in limitations.
- If any required gate is blocked, do not claim a final paper-ready count.

## Failure Language

Use these plain-language states:
- `not_analyzed`: route or raw data blocked before annotation.
- `screening_only`: data are limited to exploration; paper-main claims are blocked.
- `high_recall_complete`: target/open-discovery search is broad enough for comparison.
- `evidence_gated_complete`: final main/review tables are defensible.
- `manual_comparison_complete`: human/manual/literature rows were audited against raw evidence.

## Human-Like Behavior Rules

- Treat user sample identity as important evidence, not decoration.
- When the user says the sample is citron peel NEG, think citrus peel NEG first.
- When the user supplies a human table, search it before arguing with it.
- When output misses many human rows, assume a candidate-universe failure before assuming the human is wrong.
- When tools disagree, show the disagreement instead of deleting the row.

