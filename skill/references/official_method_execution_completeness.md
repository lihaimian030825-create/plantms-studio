# Official Method Execution Completeness Protocol

Use this reference whenever the user asks how close the skill is to an official, standard, or human-level LC-MS/MS workflow, or asks whether each installed method is truly complete.

## Principle

Do not evaluate the skill by whether a tool is installed. Evaluate it by whether each method produced an auditable artifact and whether that artifact was merged into the evidence chain.

Official-style LC-MS/MS qualitative workflows share the following structure:

1. route and metadata are clear;
2. raw conversion and QA are recorded;
3. chromatographic feature detection creates a feature table;
4. MS2 spectra are linked to features by m/z and RT;
5. EIC/XIC or vendor review checks peak reality and shape;
6. blank, QC, replicate, and standard evidence are applied when those files exist and are audited;
7. library, SIRIUS/CANOPUS, networking, literature, and PubChem are evidence layers, not replacements for raw evidence;
8. final reporting separates confirmed, tentative, review, unknown, and do-not-report rows.

## Required Completeness Audit

Run the method execution audit after every major rerun or skill optimization:

```powershell
python {SKILL_DIR}\scripts\preflight_analysis_toolchain.py --tools-dir <tools> --out-dir <analysis\external_tool_landing_preflight> --mzml <sample.mzML> --mgf <sample_ms2.mgf> --feature-table <feature_mgf_ms2_link_audit.csv>
python {SKILL_DIR}\scripts\audit_method_execution_completeness.py --analysis-dir <analysis\sample> --tools-dir <tools> --out-dir <analysis\sample\method_execution_completeness>
```

Required outputs:

- `external_tool_landing\external_tool_landing_ledger.csv`
- route-level `proteowizard_landing_status.json`, `sirius_landing_status.json`, `mzmine_landing_status.json`, and `peakview_sciex_os_analyst_landing_status.json`
- `method_execution_completeness.csv`
- `method_execution_completeness.json`

The audit must classify each method as:

- `complete`: method output exists and is integrated enough for its intended evidence role.
- `usable_partial`: method can support screening or row-level decisions but still has limitations.
- `incomplete`: method is present or partly run but not enough for reliable evidence.
- `missing_required`: required method artifact is absent.
- `not_used_optional`: optional cross-check or prioritization method was not used.

## Method-Specific Interpretation

- MS-DIAL is complete only when console/GUI output exists, `.mzTab` is converted to standard feature CSV, feature-to-MS2 linkage is audited, hardened EIC/peak evidence is merged, and isotope/adduct grouping is available for nonredundant counting.
- Final tables after an MS-DIAL run must be rebuilt from the MS-DIAL row-level feature evidence, not from older MGF-only candidate tables. Use `scripts/build_msdial_feature_evidence_tables.py` with `step4_msdial_row_level_features.csv` as the primary input, `--eic-audit <eic_peak_image_audit.csv>`, and `--isotope-adduct-groups <isotope_adduct_feature_groups.csv>`, then rebuild the count ladder from the resulting MS-DIAL feature-based main/review tables.
- MZmine is not used unless a validated batch/mzbatch generates a feature list or MS2-paired feature export.
- If MZmine is installed but no validated batch exists, run `scripts/prepare_mzmine_crosscheck_package.py` to create the input list, command stub, and batch requirements. Report MZmine as `blocked_missing_validated_batch`, not as used.
- If MZmine 4 Pro/login restrictions block resolver, MS2-pairing, or CSV export modules, run the no-GUI internal fallback:

```powershell
python {SKILL_DIR}\scripts\run_mzmine_internal_feature_export.py --mzml <input.mzML> --out-csv <analysis\mzmine4_internal_feature_export\mzmine4_chrombuilder_features_internal.csv>
```

This fallback counts only as `usable_partial`: it proves MZmine chromatogram-builder feature detection ran and exported an auditable feature table, but it does not prove MZmine resolver/deconvolution, official export, alignment, isotope/adduct grouping, or strict MS2-paired feature evidence.
- If an official MZmine console batch is attempted but stops at login/protected resolver/export, write `mzmine4_official_batch_attempt_manifest.json` with completed steps and the blocking message. That manifest is evidence of an attempted official route, not evidence that MZmine completed.
- OpenMS/XCMS are optional cross-checks unless MS-DIAL/MZmine/vendor feature evidence is unavailable.
- EIC extraction is complete only when the feature count is covered by explicit `--max-features` and `eic_peak_image_audit.csv` is merged into `feature_peak_evidence_audit.csv`.
- Isotope/adduct grouping is complete only when `isotope_adduct_relation_audit.csv`, `isotope_adduct_feature_groups.csv`, and `isotope_adduct_group_summary.json` exist and `feature_group_id` is present in the final evidence matrix.
- GNPS/FBMN is prepared only when feature quantification, metadata, and linked MS2 MGF files exist. It becomes evidence only after GNPS/local workflow result files are merged back into the matrix.
- PeakView/vendor manual review is not replaced by automated EIC for borderline peaks, coelution, shoulder peaks, off-apex MS2, or main-table candidates. If the user requires no human review, run `scripts/build_automated_peakview_surrogate_review.py` and use it conservatively: automated pass can support tentative rows; automated review/demote cannot be promoted without vendor/manual evidence.
- PeakView/SCIEX OS/Analyst installation or COM availability is not evidence. Mark vendor review as `complete` only when exported EIC/MS1/MS2/peak-list/report files, screenshots, or a filled PeakView review table exist and are merged. If only `Analyst.exe` or `Analyst.ExploreDir` is detected, classify it as `usable_partial` or `incomplete` according to whether raw opening/export was validated for the dataset.
- SCIEX MS Data Converter is complete only for raw conversion when `sciex_ms_data_converter_probe.json` reports `complete_conversion_artifact_written` and names a non-empty mzML generated from the active raw file. It must not be counted as PeakView/vendor candidate-level XIC review, feature detection, blank/QC filtering, or identification evidence.
- When a validated PeakView route is available, use GUI export from `<peakview_exe>`: open WIFF as `As a standard TIC`, export TIC `Data as Text`, extract MS1 XIC with documented center m/z and width, export XIC `Data as Text`, save a PeakView screenshot, then run `scripts/validate_peakview_vendor_exports.py`. Count vendor export evidence only when `peakview_vendor_export_manifest.json` reports `complete_vendor_exports_present` and `peakview_vendor_export_index.csv` reports non-empty TIC/XIC exports. Direct 32-bit COM attempts that hang or produce no files remain `incomplete`; do not count them as vendor evidence.
- A validated PeakView export for one candidate is row-level evidence, not full workflow completion. Mark PeakView/vendor review as `complete` only when vendor/manual review covers all manuscript-main candidates or when a documented review plan says only a specific subset required vendor escalation. Otherwise classify it as `usable_partial` and report reviewed row count versus manuscript-main row count.
- A documented no-human PeakView escalation plan is acceptable for tentative peak-review coverage only when `peakview_escalation_plan.json` has `status=complete_review_plan`: every current manuscript-main row must have surrogate peak-review pass or vendor/manual review, and unresolved escalation rows must be zero. This completes the peak-shape review coverage step, but it does not create Level 1 confirmation, blank/QC filtering, DAD/PDA lambda max, or standards evidence.
- If PeakView/SCIEX OS/Analyst is not installed or GUI automation is blocked, run `scripts/export_peakview_surrogate_evidence.py` to produce a formal no-human export package from mzML plus a feature table. Its outputs count as `usable_partial` peak-review evidence only: `eic_peak_image_audit.csv`, `automated_peakview_surrogate_review.csv`, `automated_peakview_surrogate_summary.json`, and `peakview_surrogate_export_manifest.json`.
- The PeakView surrogate package must be merged into the evidence matrix with `scripts/merge_peakview_surrogate_review.py` before it is reported as used. It demotes or documents review need only; it cannot promote rows without vendor/manual evidence.
- SIRIUS/CSI/CANOPUS is not evidence until summary CSV files exist and are merged. Login, installation, or a failed project is not evidence.
- SIRIUS, MZmine, PeakView/SCIEX OS/Analyst, and ProteoWizard must each be recorded in `external_tool_landing_ledger.csv` before an analysis can claim the external method layer was addressed. `complete` means evidence artifacts for that route exist. `usable_partial` means artifacts exist but support only the limited role recorded in the row. `blocked_method_or_license`, `blocked_missing_input`, or `blocked_missing_artifact` means the route was landed as a blocker, not used as evidence.
- When standards, blanks, and QC are unavailable, the workflow is not blocked from qualitative discovery, but `scripts/build_human_like_candidate_review.py` must write row-level candidate cards and conservative decisions before final tables. The allowed evidence wording is real peak, tentative annotation, family/isomer candidate, unknown feature, or do-not-report. Do not claim confirmed identity, Level 1, background-clean status, or QC stability.
- Spec2Vec/MS2DeepScore are review-prioritization only and require trained model files.
- PubChem is an external index, not identification proof.
- Literature expands targets and supports plausibility; it does not identify a peak without raw evidence.
- Standards and DAD/PDA are orthogonal support. Without standards, no Level 1. Before saying DAD/PDA is unavailable, run `scripts/audit_pda_dad_availability.py`. If the audit finds no UV/PDA/DAD channel or export, lambda max remains blank because MS-only data cannot generate UV lambda max.

## Reporting Rule

When the user asks "how far from official", report both:

- workflow execution completeness, using the audit scores; and
- paper-grade identification completeness, which is lower whenever standards, blank/QC, DAD/PDA, manual review, or merged external evidence are missing.

Never call a method complete just because it was installed or mentioned in the skill.

