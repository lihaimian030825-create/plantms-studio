# Feature Detection, MS1-MS2 Linkage, and EIC Hardening Protocol

Use this reference when a run misses manual peaks, over-reports MGF-only candidates, or the user challenges whether MS1, MS2, and EIC evidence are truly linked. This protocol converts the three weak points into hard execution gates.

## Primary General-Install Route

Use `MassTraceDetection -> ElutionPeakDetection -> FeatureFindingMetabo` through pyOpenMS to detect MS1 chromatographic features before MS2 association when no accepted vendor/MS-DIAL/MZmine table exists. Retain all usable MS2-linked features before target, fragment, neutral-loss, library, or AI annotation rules run.

If a high-recall/manual target is absent from the accepted feature-linked pool, run a bounded targeted EIC rescue. `local_peak_pass` and `local_peak_review` can enter supplementary review; `no_points`, missing trace, or failed local peak is rejected. Targeted EIC does not create a strict MS2 link: without same-RT MS2 evidence, label the row `targeted_eic_peak_present_ms2_not_linked_review`.

## Method Authority

- MZmine LC-MS workflow builds extracted ion chromatograms and feature lists before downstream alignment/annotation: https://mzmine.github.io/mzmine_documentation/workflows/lcmsworkflow/lcms-workflow.html
- MZmine assigns MS2 scans to feature-list rows only when precursor m/z and retention time fall within configured tolerances: https://mzmine.github.io/mzmine_documentation/module_docs/featdet_ms2_scan_pairing/ms2_scan_pairing.html
- MS-DIAL processing includes peak picking, deconvolution, compound identification, and alignment; peak detection thresholds such as peak width and height are parameterized from the data/noise context: https://systemsomicslab.github.io/mtbinfo.github.io/MS-DIAL/tutorial.html
- SCIEX MS-DIAL guidance highlights minimum peak height and mass-slice width as parameters that directly affect detection quality and processing time: https://sciex.com/tech-notes/life-science-research/metabolomics/ms-dial-software-parameters-for-processing-untargeted-metabolomi
- GNPS Feature-Based Molecular Networking expects feature-processing outputs and maps feature IDs to MS2 scan/spectral information: https://ccms-ucsd.github.io/GNPSDocumentation/featurebasedmolecularnetworking/ and https://pmc.ncbi.nlm.nih.gov/articles/PMC7885687/
- OpenMS FeatureFinderMetabo assembles metabolite features from centroided LC-MS data using mass traces: https://openms.de/documentation/TOPP_FeatureFinderMetabo.html
- XCMS centWave performs chromatographic peak detection on high-resolution centroid-mode LC-MS data: https://sneumann.github.io/xcms/reference/findChromPeaks-centWave.html

## Gate A: Feature Detection Must Produce a Peak Table

Required feature evidence hierarchy:

1. Vendor export from PeakView, SCIEX OS, Analyst, MultiQuant, or equivalent.
2. MS-DIAL feature table/project export from mzML or vendor raw.
3. MZmine feature list from a validated batch XML/mzbatch.
4. OpenMS FeatureFinderMetabo / featureXML, then converted to CSV.
5. XCMS/centWave feature table if R workflow outputs are supplied.
6. mzML-derived EIC fallback for screening only.

Minimum accepted feature-table columns:

- `feature_id`
- `rt_apex_min`
- `mz`
- `height` or `area`
- `rt_start_min` and `rt_end_min`, or a peak width estimate
- `ms2_scan_id` or exportable MS2 link; if missing, set `ms2_link_field_missing`
- sample, blank, QC, and replicate columns when those files exist

Required parameter manifest:

- software and version
- raw input files
- centroid/profile state
- mass detection threshold
- minimum peak height
- minimum/maximum peak width
- mass slice width or m/z tolerance
- chromatogram builder settings
- deconvolution/resolver settings
- isotope/adduct grouping settings
- alignment and gap-filling settings when multiple files exist

Parameter selection rules:

- Do not invent a universal parameter set. Choose an initial profile by matrix, polarity, scan density, and expected peak width.
- Estimate noise from quiet RT regions. Use blank/QC files for noise estimation when they exist. For MS-DIAL-style peak picking, justify minimum peak height from observed noise; use at least 2-5x local noise for the first pass, then document missed/false-peak tuning.
- Run two passes when manual/reference peaks were missed:
  - `standard_pass`: conservative parameters for defensible main-table rows.
  - `high_recall_pass`: lower height/SNR or broader RT settings to rescue plausible targets, then demote weak rows later.
- Always run targeted extraction/back-search for user/manual/literature targets even if untargeted feature detection misses them.

Failure states:

- If no real feature table or EIC fallback exists, set `feature_detection_status=blocked_missing_peak_evidence`.
- If only MGF candidates exist, set `processing_strength=mgf_screening_only`; do not create manuscript-main rows.
- If a normal MZmine 4 batch is blocked by login/protected resolver or export modules, run the internal chromatogram-builder fallback:

```powershell
python {SKILL_DIR}\scripts\run_mzmine_internal_feature_export.py --mzml <input.mzML> --out-csv <analysis\mzmine4_internal_feature_export\mzmine4_chrombuilder_features_internal.csv>
```

Interpret this output as a feature-detection cross-check only. It can support recall and peak-table existence, but it cannot replace a resolver-quality feature table, official MZmine export, isotope/adduct grouping, or the separate `feature_ms2_link_audit.csv` and EIC gates required for manuscript promotion.

External tool landing check before feature-route claims:

```powershell
python {SKILL_DIR}\scripts\preflight_analysis_toolchain.py --tools-dir <tools_dir> --out-dir <analysis\external_tool_landing_preflight> --mzml <input.mzML> --mgf <input_ms2.mgf> --feature-table <feature_mgf_ms2_link_audit.csv>
```

Use `external_tool_landing\external_tool_landing_ledger.csv` as the route status authority for MZmine, ProteoWizard, SIRIUS, and PeakView/SCIEX OS/Analyst. Tool existence is availability only. The ledger row must be `complete`, `usable_partial`, or a current `blocked_*` status with route-level JSON before the route can be called landed.

## Gate A2: Fresh Feature-First Initial Screening Must Be Executed

When the user asks whether an initial candidate pool is complete, whether a previous candidate pool missed peaks, or whether the workflow must start from peaks instead of names, run a fresh feature-first screening package before comparing or counting old candidates.

Required command for MS-DIAL feature spectra:

```powershell
python {SKILL_DIR}\scripts\build_feature_first_fresh_screening.py --mdmsp <analysis\msdial_current\out_POS\sample.mdmsp> --out-dir <analysis\feature_first_fresh_screening> --ppm 10 --fragment-tolerance-da 0.06 --neutral-loss-tolerance-da 0.25 --min-ms2-peaks 3
```

Required outputs:

- `feature_first_fresh_initial_screening_candidates.csv`
- `feature_first_fresh_initial_screening_count_summary.csv`
- `feature_first_fresh_initial_screening_summary.json`

Hard checks:

- `old_candidate_table_used_as_input` must be `false`.
- `fresh_initial_screening_rows` must be reported separately from final strict candidates.
- `target_mz_plus_expected_fragment_rows` must be reported separately from broad `generic_class_only_rows`.
- A previous MGF/rule/manual candidate table must not be used as the starting universe. Use it only after this gate as targeted back-search or curation-gap evidence.

Interpretation:

- `fresh_initial_screening_rows` is a high-recall, feature-first candidate pool and is expected to contain false positives.
- `target_mz_plus_expected_fragment_rows` is a stronger screening subset, not a confirmation count.
- Paper-ready rows still require Gate B same-feature MS1-MS2 linkage, Gate C EIC/PeakView review, precursor/adduct consistency, and final evidence gates.

## Gate B: MS1-MS2 Linkage Must Be Explicit

A named row can only use an MS2 spectrum when the MS2 is linked to the same chromatographic feature.

Required link fields:

- `feature_id`
- `feature_mz`
- `feature_rt_apex_min`
- `feature_rt_start_min`
- `feature_rt_end_min`
- `ms2_scan_id`
- `ms2_precursor_mz`
- `ms2_rt_min`
- `delta_mz_ppm`
- `delta_rt_to_apex_min`
- `ms2_position_in_peak`: `near_apex`, `inside_peak_not_apex`, `edge`, `off_peak`, or `ambiguous_coelution`

Default linkage tolerances unless method validation says otherwise:

- precursor m/z: use both `<=10 ppm` and `<=0.01 Da` for screening; use `<=5 ppm` for strict main-table promotion unless a documented rescue artifact exists.
- RT link: MS2 scan must fall inside the feature RT boundary. If no boundary is available, use `<=0.20 min` from apex as a default review threshold.
- Apex link: main-table candidates must be near apex or within the central part of the EIC peak. Off-apex MS2 is review only.

Conflict logic:

- If one MS2 scan can attach to multiple features within the m/z/RT window, keep all as `ambiguous_coelution` until EIC/PeakView resolves them.
- If one feature has multiple incompatible candidate names, use family/isomer wording rather than choosing one exact name.
- If MS1 precursor/adduct supports one class but MS2 diagnostic fragments support another, set `ms1_ms2_conflict_demote`.
- If a target is found by m/z but lacks expected diagnostic fragments, set `target_ms1_ms2_without_diagnostic` and keep it in review.

Required artifact:

Run or create a `feature_ms2_link_audit.csv` before final tables. If a feature table is unavailable, the fallback audit must link candidate rows to mzML-derived EIC and MGF scan metadata and mark the route as weaker.

Desktop checkpoint artifact:

```powershell
python {SKILL_DIR}\scripts\build_ms1_ms2_linkage_overview.py --link-audit <feature_mgf_ms2_link_audit.csv> --out-dir <analysis\checkpoints\feature_ms2_linkage\revision_NN\review>
```

The checkpoint must show linked, weak, ambiguous, and unlinked feature counts; MS2 timing relative to the chromatographic apex; precursor mass error; and a bounded risk-priority queue. A linkage-parameter rerun must write a new revision. User approval accepts the current audit for downstream use but must not convert weak or ambiguous rows into strict links.

### DAD/PDA Selected-Wavelength Route

The DAD/PDA route is active only when a current chromatogram CSV and at least one selected wavelength are supplied. A wavelength shown in the UI or stored in a request is configuration only; without a current DAD/PDA chromatogram artifact, land `blocked_missing_input` and state that the wavelength did not participate in peak analysis.

Execute the route in this order:

1. detect DAD/PDA peaks independently at each selected wavelength;
2. write peak apex, start, end, intensity, wavelength, and user-selected target-class labels to `dad_peak_audit.csv`;
3. retain every MS1 feature in the declared RT window for each DAD peak, not only the nearest feature, in `dad_ms1_feature_link_audit.csv`;
4. link every retained MS1 feature to all MS2 scans passing precursor m/z and RT tolerances in `dad_ms1_ms2_link_audit.csv`;
5. mark unresolved multiple coeluting MS1 features as review evidence; DAD RT alone must not choose one exact compound.

User-selected compound classes control target expansion, DAD evidence labels, and review priority only. They must not delete non-target chromatographic features, change deterministic confidence tiers, or override peak/MS1-MS2/standard gates. A class and wavelength combination with no catalog overlap must land `blocked_no_class_wavelength_overlap`.

MS-DIAL integration rule:

- When MS-DIAL console exports `.mzTab`, `.mdpeak`, `.mdmsp`, or `.mdalign`, treat the run as usable only after the `.mzTab` feature rows are converted into the standard feature CSV schema.
- Use `scripts/convert_msdial_mztab_to_feature_csv.py --mztab <AlignResult.mzTab> --out <msdial_features_standard.csv>`.
- Then run `scripts/link_feature_table_to_mgf.py` on the converted feature table. MS-DIAL outputs alone do not count as an evidence chain until `feature_mgf_ms2_link_audit.csv` exists.
- Rerun `scripts/plan_primary_feature_extraction.py` with `--feature-table <msdial_features_standard.csv>` so the workflow state changes from `feature_extraction_pending` to `feature_table_ready`.

## Gate C: EIC Peak Shape Must Be Scored

EIC/XIC review answers: "Is there a real chromatographic peak at this m/z and RT?"

Required EIC extraction:

- m/z window: `max(0.01 Da, 10 ppm)` by default.
- broad window: expected RT +/- 1.0 min for neighboring/coelution review.
- local window: expected RT +/- 0.15-0.20 min for local peak confirmation.
- output one PNG per candidate plus `eic_peak_image_audit.csv`.
- For full feature-table review, set `--max-features` explicitly above the feature count. Do not rely on the script default, because a bounded default can silently review only the first subset of features.
- After EIC extraction, rerun `scripts/audit_feature_peak_evidence.py` with both `--feature-table <feature_mgf_ms2_link_audit.csv>` and `--eic-audit <eic_peak_image_audit.csv>` so peak shape, MS2 linkage, and feature evidence are judged together.

Compute-control rule:

- Do not default to drawing thousands of EIC images when the active question is a candidate table or manuscript-style result. First run a targeted EIC package for the current candidate rows, high-priority review rows, manual/literature targets, and rows with disputed MS1-MS2 linkage.
- A targeted EIC package is complete for candidate-level review only when `features_processed` equals the candidate input count, `images_written` equals the same count, and `eic_peak_image_audit.csv` is merged into the row-level evidence audit.
- Full feature-table EIC remains required when the workflow claims full feature-level peak-shape coverage, when the target back-search/false-negative audit depends on every feature row, or when a final table is rebuilt directly from all MS-DIAL/MZmine feature rows.
- If a full EIC run is stopped after partial images, record the generated images as `usable_partial_interrupted_full_eic`; use them only for the rows actually covered, and run a targeted EIC package for current candidate rows before any count or table decision.

Required metrics:

- local apex RT and intensity
- delta between expected RT/MS2 RT and local apex
- points above 10% peak height
- local peak width at 10% height
- local baseline/noise estimate
- signal-to-noise or height/noise ratio
- neighbor dominance: whether a larger neighboring peak dominates the broad window
- shape flags: `flat_or_noise_only`, `apex_rt_mismatch`, `neighbor_or_coeluting_peak_dominates_window`, `too_few_peak_points`, `broad_peak`, `split_or_shoulder_peak`, `saturated_peak`, `off_apex_ms2`

Required executable step:

```powershell
python {SKILL_DIR}\scripts\extract_eic_peak_images.py --mzml <mzML> --features <step4_msdial_row_level_features.csv> --out-dir <analysis\eic_msdial_features_full_hardened> --ppm-tolerance 10 --mz-abs-tolerance 0.01 --rt-window-min 1.0 --local-rt-window-min 0.15 --apex-tolerance-min 0.20 --max-peak-width-min 1.50 --max-features <feature_count_plus_margin>
python {SKILL_DIR}\scripts\audit_feature_peak_evidence.py --feature-table <feature_mgf_ms2_link_audit.csv> --eic-audit <analysis\eic_msdial_features_full_hardened\eic_peak_image_audit.csv> --out-dir <analysis\feature_peak_evidence_msdial_eic_hardened>
```

The hardened EIC audit must include `baseline_estimate`, `noise_estimate`, `local_signal_to_noise`, and `neighbor_dominance_ratio`. Treat `local_signal_to_noise < 3`, clear flat/noise-only traces, or `neighbor_dominance_ratio >= 2` as demotion triggers unless vendor manual review proves the target RT peak is real.

Default interpretation:

- `eic_pass_main`: local peak present, apex close to expected RT, enough points, plausible width, no fatal coelution/neighbor flags.
- `eic_review`: local peak present but broad-window apex differs, shoulder/coelution exists, too few points, or MS2 is not near apex.
- `eic_fail`: no local signal, flat/noise-only trace, no target RT peak, or MS2 clearly off peak.

Suggested starting thresholds:

- local apex delta: `<=0.15-0.20 min` for pass.
- points above 10% height: require `>=5` for default pass; fewer points are review unless scan density metadata documents a low-density method.
- peak width: route-specific; flag very narrow single-scan peaks and very broad peaks. Use the sample's TIC/BPC and known LC method to tune.
- S/N: require `>=10` for default main-table confidence when noise is estimated; `3-10` is review; `<3` is fail unless vendor/manual evidence rescues the peak.

Manual review escalation:

Use PeakView/SCIEX OS/manual screenshots for:

- main-table borderline rows;
- same m/z isomer clusters;
- coelution or shoulder/split peaks;
- off-apex MS2;
- rows that manual analysts found but automated detection missed;
- rows where EIC and MS2 disagree.

PeakView/manual review table must include:

- EIC peak shape: pass/review/fail
- MS2 near apex: yes/no/unclear
- coelution: none/minor/major
- baseline/noise: acceptable/questionable
- blank signal: absent/present/not available
- final manual decision: keep/demote/do_not_report/promote_review_only

## Final Promotion Rule

A row enters `manuscript_main_tentative` only when all are true:

1. route and polarity are clear;
2. a feature or EIC peak exists;
3. MS2 is linked to that feature by m/z and RT;
4. EIC/PeakView is pass or manually accepted;
5. precursor/adduct is consistent with polarity;
6. MS2 diagnostic fragments, library, SIRIUS, literature, or PubChem support the conservative name;
7. exact isomer/position is not overclaimed.

Rows failing any of the first four conditions cannot be rescued by database names, PubChem, SIRIUS, literature occurrence, or attractive MS2 fragments.

## Gate D: Isotope, Adduct, and Duplicate Feature Grouping Must Be Audited

Official-style feature workflows group isotopes/adducts so one molecule is not counted multiple times. Run this after MS-DIAL/MZmine/vendor feature extraction and before final count reporting:

```powershell
python {SKILL_DIR}\scripts\group_isotopes_adducts.py --features <step4_msdial_row_level_features.csv> --out-dir <analysis\isotope_adduct_grouping> --polarity <POS_or_NEG> --ppm 10 --abs-da 0.01 --rt-tolerance-min 0.05
```

Required outputs:

- `isotope_adduct_relation_audit.csv`
- `isotope_adduct_feature_groups.csv`
- `isotope_adduct_group_summary.json`

Use `feature_group_id` and `representative_feature_id` in final evidence tables. Count nonredundant compounds by representative groups, not by raw feature rows. Do not merge same-name features at different RT unless isotope/adduct/near-duplicate evidence supports merging; otherwise keep them as possible isomers.

## Gate E: GNPS FBMN Export Must Be Prepared When Network/Library Evidence Is Claimed

Feature-Based Molecular Networking requires a feature quantification table and linked MS2 spectra, not an MGF-only candidate list. Prepare the inputs from the feature-MS2 link audit:

```powershell
python {SKILL_DIR}\scripts\export_gnps_fbmN_inputs.py --feature-link-audit <feature_mgf_ms2_link_audit.csv> --mgf <ms2.mgf> --out-dir <analysis\gnps_fbmN_export> --sample-name <sample_name>
```

Required outputs:

- `feature_quantification_table.csv`
- `spectra_ms2.mgf`
- `metadata.tsv`
- `gnps_fbmN_export_manifest.json`

This prepares auditable GNPS/FBMN inputs. It is not the same as a completed online GNPS job; final GNPS evidence requires the job result files or local workflow outputs to be merged back into the evidence matrix.

