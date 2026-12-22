# LC-MS/MS Qualitative Workflow v2

Use this reference for any fruit, plant, storage-stage, ripening-stage, or treatment LC-MS/MS qualitative task. The goal is not to force a fixed target count. The goal is to report every defensible chromatographic feature at the strongest evidence level supported by the raw data and metadata.

## Evidence Ladder

Report the evidence level before reporting the name.

| Level | Required evidence | Output wording |
|---|---|---|
| Level 1 confirmed | Same-method authentic standard: RT + precursor m/z + MS/MS match | `confirmed` |
| Level 2 strong tentative | Precursor ppm + diagnostic MS2 + strong experimental library or same-method RT anchor | `tentatively identified` |
| Level 2/3 tentative | Precursor ppm + diagnostic MS2, but isomer/RT/library uncertainty remains | `tentatively annotated` |
| Level 3 class | MS2 class fragments or molecular family, no specific structure | `compound class` |
| Level 4 feature | Accurate mass or MS2 feature without reliable name | `unknown feature / formula candidate` |
| Do not report | Weak mass, weak fragments, implausible library hit, contaminant/background evidence, or no MS2 | keep internal only |

Never upgrade PubChem CID, in-silico rank, or public-library name to Level 1 without standards.

Before adding or rewriting computational code, read `computational_ms_tooling.md`. Use proven libraries and open-source workflow patterns for mzML/MGF parsing, feature extraction, library cleaning, spectral similarity, ML-based prioritization, and pipeline manifests when they fit the local workflow.

When a row is challenged because the EIC/PeakView trace has no visible peak, read `peak_first_feature_workflow.md` and treat it as controlling. The workflow must be peak-first: find or verify a chromatographic feature before assigning a compound name.

When feature detection, MS1-MS2 linking, or EIC peak-shape review is disputed, read `feature_linkage_eic_hardening_protocol.md`. It is the controlling protocol for solving the three recurring failure modes: MGF-only candidate tables, MS1/MS2 mismatch, and weak EIC/manual peak review.

## Canonical Workflow

### Gate Manifest

Every dataset must have a workflow gate manifest before final reporting:

```powershell
python {SKILL_DIR}\scripts\build_workflow_gate_manifest.py --analysis-dir <analysis\sample> --out-dir <analysis\sample\workflow_gate_manifest> --high-recall-required --strict-final
```

Rules:
- Run it once after route/conversion/tool planning and again before final reporting.
- Use `--manual-targets-present` if the user supplied a senior-student table, screenshot, paper table, DOI/PDF list, or manual result.
- Use `--feature-table-required` if paper-grade output is requested or MS1-MS2 linkage is disputed.
- If a gate is blocked, report the exact blocked step and do not claim final paper-ready counts.
- Do not say a tool was used just because it is installed. It must have an output artifact in the manifest or a clear blocked state in the tool-gap report.
- Read `strict_execution_enforcement.md` before final reporting. If this workflow uses softer language, the strict enforcement file controls the action.

### 0. Intake

Inputs:
- raw vendor files (`.wiff` + `.wiff.scan`, mzML, mzXML, MGF)
- sample metadata: sample, blank, QC, standard, cultivar, fruit type, stage/treatment, and polarity when provided; missing items must be recorded as blocked claims.
- method metadata: column, gradient, ion mode, collision energy, and PDA/DAD when provided; missing items must be recorded as blocked claims.

Outputs:
- `metadata_readiness.csv`
- blocked fields: missing blank/QC/standards/PDA/quant metadata

Rules:
- If blank/QC/standards are absent, continue qualitative screening, but label that limitation.
- If PDA/DAD is absent, leave lambda max blank.
- If standards are absent, no Level 1.
- If sample type is unknown, do not assume replicate/stage/cultivar semantics.

Also run toolchain preflight at the beginning of a new project or after installing tools:

```powershell
{PYTHON} {SKILL_DIR}\scripts\preflight_analysis_toolchain.py --tools-dir {TOOLS_DIR} --out-dir <analysis\toolchain_preflight>
```

Use `analysis_toolchain_preflight.json` as the source of truth for what gets cited. Installed packages/executables are not evidence by themselves: MZmine and MS-DIAL need real feature outputs, SIRIUS needs a passed login/license/terms preflight and summary files, PeakView needs successful review or supplied exports, and Spec2Vec/MS2DeepScore need trained model files before scores are generated.

### 1. Raw Data QA

Run `msdir` and `msaccess run_summary` for WIFF files. Record:
- vendor/instrument
- MS1 and MS2 counts
- RT range
- polarity if inferable
- mzML positive-scan and negative-scan counts after conversion
- conversion/read errors

Stop only if raw files cannot be read. Otherwise continue with a warning.
When filename/folder polarity conflicts with mzML scan metadata, treat mzML scan metadata as authoritative for adduct interpretation and flag the naming conflict in every final table.

### 2. Dual Raw Conversion

Default route for vendor raw files:

```powershell
python {SKILL_DIR}\scripts\convert_raw_dual_route.py --raw <sample.wiff> --out-dir <analysis\sample> --tools-dir <tools>
```

Required outputs:
- `mzML`: preserve MS1, MS2, RT, and chromatographic context for feature extraction, peak-shape review, isotope/adduct grouping, and blank/QC filtering.
- `MS2 MGF`: preserve centroid MS2 spectra for public-library matching, SIRIUS/MetFrag, diagnostic fragments, and fast open discovery.
- `conversion_manifest.json` and logs: record exact conversion commands and failures.

Rules:
- Do not rely on MGF alone when mzML generation succeeds.
- Do not apply aggressive intensity/noise filters during conversion unless documented; filter after feature extraction.
- If WIFF lacks its `.wiff.scan` companion, record the warning and expect conversion failure or incomplete data.
- If mzML conversion succeeds but MGF fails, continue feature extraction from mzML and regenerate MGF later.
- If MGF succeeds but mzML fails, continue MS2 screening but label the run `only_mgf_fallback`.

### 3. Post-Conversion Integrity Audit

Run the conversion audit before MS-DIAL, MZmine, MGF discovery, SIRIUS, or public-library matching:

```powershell
python {SKILL_DIR}\scripts\audit_dual_conversion.py --mzml <analysis\sample\mzml\sample.mzML> --mgf <analysis\sample\mgf\sample_ms2.mgf> --out-dir <analysis\sample\conversion_audit> --structured-backend auto
```

Record:
- mzML file size, MS1 count, MS2 count, RT range, TIC/BPC point count, and parse errors.
- mzML positive-scan and negative-scan counts. Use these counts as the authoritative polarity source for adduct gates when they conflict with the file name or folder name.
- MGF file size, MS2 spectrum count, RT range, precursor metadata coverage, empty spectra, and parse errors.
- MGF-to-mzML MS2 count ratio.
- TIC/base-peak CSV for quick chromatographic QA.
- Structured mzML backend result from `pymzML` or `pyOpenMS` when installed and runnable; if neither backend runs, record `structured_mzml_backend_blocked` and compare against XML fallback only.

Rules:
- `ok`: continue normally.
- `warning`: continue with explicit limitation and inspect logs/TIC-BPC before promoting borderline peaks.
- `fail`: stop final reporting for this conversion; fix raw file pairing, output paths, ProteoWizard route, or conversion settings.
- If MGF-to-mzML MS2 ratio is outside 0.7-1.3, flag `mgf_mzml_ms2_count_mismatch`; do not assume MS2 coverage is complete.
- If TIC/BPC points are missing, do not claim chromatographic QA from mzML until another tool confirms it.

### 4. Primary Feature Extraction

Required processing priority order:
1. Existing trustworthy vendor export from SCIEX OS / Analyst / PeakView / MultiQuant.
2. MS-DIAL feature table and `.mdpeak` from mzML.
3. MZmine feature table with a real batch XML from mzML.
4. OpenMS/pyOpenMS feature evidence when a validated parameter route is configured.
5. ProteoWizard MGF fallback.

Peak-first rule:
- The primary question in Step 4 is "does a real chromatographic feature exist at this m/z and RT?" not "does an MS2 scan have plausible fragments?"
- MGF fallback can seed review candidates, but it cannot prove peak reality. An MS2 scan RT is not a peak apex unless EIC/feature evidence confirms it.
- If no vendor/MS-DIAL/MZmine/OpenMS feature table exists, automatically extract EIC/XIC images from mzML for all candidate rows before any manuscript-main table is made.
- Main-table candidates require `peak_reality_pass`: accepted feature table/PeakView pass, or mzML EIC local peak pass plus no fatal shape flags. Rows with no EIC peak must be demoted to `do_not_report_without_more_evidence`.
- Apply `feature_linkage_eic_hardening_protocol.md` before final reporting. A main-table row must have feature evidence, explicit MS1-MS2 linkage, and EIC/PeakView pass or manual acceptance. PubChem, SIRIUS, literature, networks, or attractive MS2 fragments cannot rescue a row that fails peak reality or MS1-MS2 linkage.

First generate the route plan:

```powershell
python {SKILL_DIR}\scripts\select_feature_extraction_parameters.py --route <analysis\sample\analysis_route.json> --out-dir <analysis\sample\feature_processing>
python {SKILL_DIR}\scripts\plan_primary_feature_extraction.py --mzml <analysis\sample\mzml\sample.mzML> --mgf <analysis\sample\mgf\sample_ms2.mgf> --conversion-audit <analysis\sample\conversion_audit\dual_conversion_audit.json> --tools-dir <tools> --out-dir <analysis\sample\feature_processing>
```

Parameter profiles are conservative starting points stored in `templates/feature_extraction_parameter_template.csv`. They are not universal truth. Use them to keep tolerances and review thresholds consistent, then validate MS-DIAL/MZmine/OpenMS settings on representative QC or known samples before final reporting.

If MS-DIAL or MZmine is required for the claim, run the controller only with a validated method file or batch XML:

```powershell
python {SKILL_DIR}\scripts\run_primary_feature_extraction.py --input-dir <analysis\sample\mzml> --tools-dir <tools> --out-dir <analysis\sample\feature_extraction> --msdial-method <validated_msdial_method_file> --run-msdial
python {SKILL_DIR}\scripts\run_primary_feature_extraction.py --input-dir <analysis\sample\mzml> --tools-dir <tools> --out-dir <analysis\sample\feature_extraction> --mzmine-batch <validated_mzmine_batch.xml> --run-mzmine
```

If the command writes only `prepared_not_run`, `blocked_missing_method`, or `blocked_missing_batch`, then the tool is not evidence. It is only a route state.
MS-DIAL versions differ: older console documentation lists `MsdialConsoleApp.exe` and analysis types such as `lcmsdda`/`lcmsdia`, while newer local builds use `MSDIALCUI.exe lcms`. Set `--msdial-analysis-type` explicitly when the installed version requires it.

If OpenMS featureXML already exists, convert it before planning:

```powershell
python {SKILL_DIR}\scripts\convert_openms_featurexml_to_csv.py --featurexml <features.featureXML> --out <analysis\sample\feature_processing\openms_features.csv>
```

If vendor/MS-DIAL/MZmine feature tables already exist, pass each table with repeated `--feature-table` arguments. The planner audits feature ID, RT, m/z, area/intensity, and MS2-link columns before accepting a table as primary evidence.

After accepting any feature table, run feature-to-MS2 and peak-evidence audits:

```powershell
python {SKILL_DIR}\scripts\link_feature_table_to_mgf.py --feature-table <feature_table.csv> --mgf <analysis\sample\mgf\sample_ms2.mgf> --out-dir <analysis\sample\feature_ms2_link> --mz-abs-tolerance 0.01 --ppm-tolerance 10 --rt-tolerance-min 0.20
python {SKILL_DIR}\scripts\extract_eic_peak_images.py --mzml <analysis\sample\mzml\sample.mzML> --features <feature_table_or_candidates.csv> --out-dir <analysis\sample\eic_peak_images> --mz-abs-tolerance 0.01 --ppm-tolerance 10 --rt-window-min 1.0
python {SKILL_DIR}\scripts\audit_feature_peak_evidence.py --feature-table <feature_table.csv> --out-dir <analysis\sample\feature_peak_evidence>
```

Default feature-to-MS2 pairing tolerance is conservative and software-inspired: use both an absolute m/z window and a ppm window, normally `--mz-abs-tolerance 0.01 --ppm-tolerance 10 --rt-tolerance-min 0.20`, unless the instrument/method validates a different value. This follows the common feature-based logic used by MZmine/GNPS-style workflows: the MS/MS spectrum must be attached to a chromatographic feature by precursor m/z and retention time, not by name similarity.

After all Step 4 audits, write one decision file:

```powershell
python {SKILL_DIR}\scripts\summarize_step4_readiness.py --feature-processing-plan <analysis\sample\feature_processing\primary_feature_processing_plan.json> --parameter-selection <analysis\sample\feature_processing\feature_extraction_parameter_selection.json> --ms2-link-summary <analysis\sample\feature_ms2_link\feature_mgf_ms2_link_summary.json> --peak-evidence-summary <analysis\sample\feature_peak_evidence\feature_peak_evidence_summary.json> --feature-qc-summary <analysis\sample\feature_table_qc\feature_table_qc_summary.json> --out-dir <analysis\sample\step4_readiness>
```

Rules:
- MS-DIAL/MZmine are priority routes for aligned feature tables, peak shape, isotope/adduct grouping, and reproducibility.
- MZmine, MS-DIAL, and OpenMS installations are not evidence by themselves. They count only after a real feature table or feature map is exported and audited.
- MS-DIAL method files and MZmine batch XML files must be validated on representative data. Do not invent peak-picking parameters in a paper workflow.
- The selected parameter profile must be recorded, including m/z tolerance, RT tolerance, minimum MS2 fragment count, blank ratio threshold, QC CV threshold, and missingness threshold.
- OpenMS command-line outputs must be handled as featureXML first, then converted/audited. pyOpenMS can read featureXML feature RT/m/z/intensity, but it does not prove that the feature-picking parameters were appropriate.
- A feature table is stronger only after blank/QC/sample columns are mapped and audited.
- Run `scripts/audit_feature_table_qc.py` on any MS-DIAL/MZmine/vendor feature table before using areas, CV, blank subtraction, or reproducibility in the final evidence chain.
- The feature-to-MGF link audit is mandatory when using separate feature tables and MGF spectra. A name cannot be promoted if the feature row's precursor m/z and RT do not link to the MS2 spectrum used for annotation.
- If mzML exists, export EIC/XIC images automatically before requesting user screenshots. The EIC image layer checks signal presence, apex RT, approximate peak width, and obvious weak/broad/noisy traces. It does not replace manual review for coelution, blank comparison, QC stability, or vendor centroid/profile display when those require multiple files or GUI context.
- Rerun `scripts/infer_analysis_route.py` with `--feature-processing-plan <primary_feature_processing_plan.json>` so the route records whether Step 4 is feature-table-ready, feature-extraction-required, screening-only, or blocked.
- Manual, vendor, or automated surrogate EIC/peak-shape review is required for borderline main-table peaks. Shoulder peaks, broad/tailing peaks, coelution, saturation, and inconsistent RT groups must be demoted unless a reviewed artifact supports them.
- MGF fallback is valid for qualitative MS2 mining, but it is weaker because it lacks full chromatographic peak integration and blank/QC filtering.
- MGF fallback by itself is a screening/review route. It cannot produce a manuscript-main row or final paper-grade identification table unless chromatographic feature evidence, PeakView/vendor review, blank/QC context, or equivalent manual EIC/MS1-MS2 alignment evidence is added.
- If MGF discovery proposes a row but EIC/PeakView shows no target-RT peak, mark `MS2_scan_not_a_chromatographic_peak` and move the row to do-not-report. Do not rescue it by renaming the compound.
- After MGF fallback, run `scripts/score_mgf_feature_quality.py` and use the quality grade as an evidence gate.
- `A_high_mgf_confidence` and `B_usable_with_support` can enter annotation review only; `C_review_only` needs extra evidence; `D_do_not_report_from_mgf_alone` stays internal. None of these MGF-only grades can enter manuscript-main without peak-reality and MS1-MS2 linkage artifacts.
- Do not report peak areas from MGF fallback as quantitative results.
- If MS-DIAL or MZmine times out, record that state and proceed with MGF fallback instead of stopping.
- `step4_readiness_summary.json` is the authority for downstream behavior. If `annotation_allowed=false`, stop annotation. If `manuscript_main_allowed=false`, allow only screening/review outputs and explain the blocked claims.

### 5. Open Discovery Before Target Tables

Do not begin from a fixed 54-compound target list. Build the candidate universe from:
- all MS2 spectra / feature rows
- exact mass windows
- diagnostic neutral losses and fragments
- user-provided literature targets converted into compound families, precursor/adducts, diagnostic fragments, RT-order clues, and matrix occurrence evidence
- public experimental MS/MS libraries
- SIRIUS/MetFrag/in-silico candidates only when summary/output files exist
- local MS2 similarity networks

Target libraries are allowed as support, not as the full universe.

For unfamiliar data, Step 5 must run in `high_recall_first` mode:
- maximize candidate recovery before strict promotion;
- include broad plant-specific target lists even if many rows will later be demoted;
- include human/manual/literature target back-search results before evidence gating;
- include same-mz conflicts and RT-shifted candidates in review instead of silently deleting them;
- keep a false-negative audit that lists expected/manual/literature targets not recovered by open discovery.

The goal of `high_recall_first` is to beat a manual first pass on coverage, not to put every recovered row into the manuscript. Precision is handled later by Step 6 and Step 7 evidence gates.

First create the high-recall target set:

```powershell
python {SKILL_DIR}\scripts\build_high_recall_target_set.py --inputs <selected_plant_literature_targets.csv> <manual_or_screenshot_targets.csv> --out-dir <analysis\high_recall_targets> --require-mz
```

When a manual, senior-student, supervisor, screenshot, or literature table is available, run target back-search before Step 6:

```powershell
python {SKILL_DIR}\scripts\target_backsearch_raw_features.py --targets <analysis\high_recall_targets\high_recall_targets.csv> --features <raw_feature_universe_or_mgf_discovery_summary.csv> --out-dir <analysis\target_backsearch> --ppm 10 --mz-abs-tolerance 0.01 --rt-tolerance-min 0.35 --fragment-tolerance 0.05
```

Rules:
- Do not compare manual/literature rows only against the final curated table. Compare them against the full raw feature universe first.
- Use both ppm and absolute m/z tolerance. For QTOF screening, start with 10 ppm and 0.01 Da unless the method proves another tolerance.
- Use RT only when the methods are comparable. If the same m/z/name appears but RT is far away, call it `target_found_rt_shift_review` or `target_same_mz_rt_shift_name_conflict`, not a clean match.
- Use diagnostic fragments to separate same-mass conflicts. If the supplied target requires fragments and the raw feature lacks them, call `target_ms1_ms2_without_diagnostic` or `target_ms1_only_no_diagnostic_ms2`.
- Union recovered target rows with open-discovery candidates before Step 6. This is the guard against missing compounds that a human analyst already looked for.
- If `target_backsearch_audit.csv` is missing after a manual/literature table was supplied, the final candidate count is incomplete and must not be reported as paper-ready.

Before making any formatted table, create a count ladder:
- raw MS2/feature count
- rule-annotated candidate count
- public-library matched feature count
- plant-plausible library-supported count
- high-priority supplementary/review count
- manuscript-main tentative count
- formatted-table row count
- non-redundant annotation/family count

Rules:
- Do not report the formatted-table row count as the total number of possible paper candidates.
- If a human/manual result has more rows than the formatted table, compare it against the library-supported and review layers before calling it a disagreement.
- Keep peak-level and non-redundant counts separate. Peak-level rows protect RT-separated isomers and possible coelution; non-redundant rows are only for summary wording.
- For every credible row not included in the formatted table, record `excluded_reason`, such as `needs_peakview`, `possible_in_source_fragment`, `duplicate_or_isomer_unresolved`, `weak_single_fragment`, `non_target_but_plausible`, `ppm_borderline`, or `library_conflict`.

When project-local MS tooling is installed, use the enhanced backends:

```powershell
python {SKILL_DIR}\scripts\match_public_mgf_library.py --features <mgf_all_features.csv> --libraries <library1.mgf> <library2.mgf> --out-dir <analysis\public_library> --similarity-backend matchms --matchms-mode cosine --precursor-ppm 15 --bin-size 0.05 --min-cosine 0.70 --min-shared 3
python {SKILL_DIR}\scripts\build_ms2_similarity_network.py --features <mgf_all_features.csv> --out-dir <analysis\ms2_network> --similarity-backend matchms --matchms-mode cosine --min-cosine 0.65 --min-shared 3
```

If `matchms` is unavailable, rerun with `--similarity-backend custom` and record the fallback in the report.

For difficult spectra, add the ML similarity preflight or scoring layer:

```powershell
{PYTHON} {SKILL_DIR}\scripts\build_ml_similarity_evidence.py --features <mgf_all_features.csv> --out-dir <analysis\ml_similarity> --preflight-only
```

If trained models exist, supply them explicitly:

```powershell
{PYTHON} {SKILL_DIR}\scripts\build_ml_similarity_evidence.py --features <mgf_all_features.csv> --out-dir <analysis\ml_similarity> --top-n 300 --top-fragments 30 --min-score 0.70 --spec2vec-model <spec2vec_word2vec.model> --ms2deepscore-model <ms2deepscore_model.pt>
```

Rules:
- Spec2Vec/MS2DeepScore scores are `review_prioritization_only`.
- ML similarity can prioritize PeakView, SIRIUS, standards, or literature review, but cannot identify a compound by itself.
- If model files are missing, record the missing-model limitation and continue with conventional MS2 evidence.

Use the bundled helper after drafting a formatted table:

```powershell
python {SKILL_DIR}\scripts\build_candidate_count_ladder.py --formatted-table <formatted_or_main_table.csv> --plant-plausible <plant_plausible_library_supported.csv> --review-table <supplementary_or_review.csv> --raw-features <raw_feature_universe.csv> --rule-candidates <rule_candidates.csv> --library-matches <public_library_matches.csv> --out-dir <analysis\count_ladder>
```

### 6. Annotation Evidence Layers

Apply evidence in this order:
0. Step 5 open candidate universe and Step 4 readiness
1. standards / in-house same-method library
2. same-method RT anchors
3. PeakView / SCIEX OS manual review for EIC peak shape and MS1-MS2 alignment
3b. mzML-derived EIC/XIC PNG review when vendor screenshots are absent
4. PDA/DAD lambda max and UV class support
5. experimental public MS/MS library match
6. diagnostic fragment / neutral loss rules
7. SIRIUS/CSI:FingerID/CANOPUS or MetFrag
8. PubChem spectral index / structure identifier
9. Q1 literature support
10. local MS2 network / class propagation
11. Spec2Vec/MS2DeepScore similarity for review prioritization only

Build the Step 6 evidence matrix from the full Step 5 candidate universe:

```powershell
python {SKILL_DIR}\scripts\build_candidate_evidence_matrix.py --candidates <analysis\candidate_universe\all_candidates.csv> --step4-readiness <analysis\sample\step4_readiness\step4_readiness_summary.json> --library-matches <analysis\public_library\public_library_feature_matches.csv> --sirius-summary <analysis\sirius\summary\sirius_summary.csv> --pubchem-table <analysis\pubchem\candidates_with_pubchem.csv> --literature-target-audit <analysis\literature_targets\literature_target_audit.csv> --network-nodes <analysis\ms2_network\ms2_network_nodes.csv> --standards <filled_standard_runs.csv> --dad-pda <filled_dad_pda_evidence.csv> --peakview-review <filled_peakview_manual_review.csv> --out-dir <analysis\step6_evidence_matrix>
```

Rules:
- Do not run Step 6 only on a hand-picked final table. It must begin from the Step 5 open candidate universe so missing plausible candidates remain visible.
- Do not let Step 6 promote rows that failed peak-first Step 4. Diagnostic MS2, PubChem, library, SIRIUS, literature, or network evidence cannot override a missing/failed EIC peak.
- The output `step6_candidate_evidence_matrix.csv` is the authority for evidence wording before Step 7 gates.
- Apply MSI/Schymanski-style wording: standards support `confirmed`; strong public MS/MS library plus consistent precursor/adduct/fragments supports `tentatively identified`; diagnostic fragments plus SIRIUS/literature/library support maps to `tentatively annotated`; network/class-only support maps to `compound class / family`; mass-only support maps to `unknown feature / formula candidate`.
- If Step 4 readiness blocks manuscript-main status, Step 6 can still produce review candidates, but `step6_main_table_candidate` must remain `no`.
- Public-library, SIRIUS, PubChem, literature, and ML/network evidence are separate layers. Agreement across layers increases confidence; conflict in formula, adduct, polarity, peak review, or raw MS2 demotes the row.
- Without standards or same-method RT anchors, exact positional isomers, sugar linkage/position, stereoisomers, and many glycoside identities remain unresolved. Use conservative names such as `quercetin glycoside isomer`, `caffeoylquinic acid isomer`, or `anthocyanin glycoside isomer`.

Public-library gate:
- precursor tolerance <=15 ppm for screening and <=5 ppm for strict main table unless a documented rescue artifact exists
- cosine >=0.70 and shared bins >=3 for strict support
- require polarity/adduct consistency using mzML polarity. If raw polarity is unknown, record the block and keep the row out of manuscript-main
- require MS1/MS2 identity consistency for classes with known diagnostic fragments. A flavonoid glycoside requires the expected aglycone/class fragment for the proposed MS1 formula/adduct; otherwise demote or broaden the annotation.
- check name/formula level consistency. A row named `hexoside` cannot remain exact if the precursor/formula indicates a disaccharide/rutinoside-level compound.
- reject or demote obvious non-sample classes: drugs, detergents, nitrophenols, surfactants, irrelevant lipids, pharmacology library artifacts

PubChem gate:
- use CID and MS sections as external support only
- record `MS-MS`, `LC-MS`, accessions, instruments, and source URLs
- do not treat a CID as proof that the raw MS2 matches

Literature support gate:
- use literature as target expansion, method support, and manuscript context, not as raw-data proof
- use Q1 papers first for final manuscript-supporting evidence, verified in a relevant category/year using SCImago or Journal Citation Reports
- store Q1 manuscript support with `templates/q1_literature_evidence_template.csv`
- validate Q1 support records with `scripts/filter_q1_literature_evidence.py`
- use literature for matrix occurrence, expected class behavior, diagnostic fragments, and RT plausibility
- do not use journal quartile as a chemical-identification gate
- do not use literature occurrence alone as an identification

Literature target audit:
- Use `templates/literature_target_audit_template.csv` for PDFs, DOI lists, screenshots, supervisor/senior-student tables, or species/matrix review papers before Q1 filtering.
- Treat literature targets as a search and audit layer, not as ground truth.
- Search every literature/manual target against raw features, rule candidates, public-library matches, and final tables by name/synonym, family, m/z/adduct, RT window when comparable, and diagnostic MS2.
- Classify each target using the target back-search calls: `target_found_raw_exact`, `target_same_family_unresolved`, `target_raw_found_diagnostic_ms2_name_unresolved`, `target_same_mz_name_conflict`, `target_found_rt_shift_review`, `target_ms1_ms2_without_diagnostic`, `target_ms1_only_no_diagnostic_ms2`, or `target_not_found`.
- Promote literature support into the manuscript evidence chain only when Q1 status is verified and raw MS evidence agrees.

SIRIUS gate:
- verify `sirius login --limits` first; continue only when an active license is shown and there is no `TERMS ERROR`, 403, or login failure
- run a bounded candidate batch first with `scripts/run_sirius_validation.py` before full-dataset SIRIUS
- treat login/token failure as a software state to fix, not as chemical evidence against a compound
- use formula, CSI:FingerID structure candidate, and CANOPUS class as supporting evidence, not as final proof
- require agreement with precursor ppm, raw diagnostic fragments, RT plausibility, and public-library/PubChem evidence before promoting a row
- keep positional isomers unresolved unless standards or same-method RT anchors separate them
- if SIRIUS outputs no summary files, do not cite SIRIUS evidence
- merge usable SIRIUS summary rows with `scripts/merge_external_evidence_and_refine.py`; use formula, CSI structure, and CANOPUS class only when they agree with raw fragments and RT plausibility

PDA/DAD gate:
- use `templates/dad_pda_evidence_template.csv` for measured lambda max and UV class support from the same LC method
- use PDA/DAD to support class plausibility, especially anthocyanins and flavonoids
- do not fill lambda max from literature or another method
- keep `no_pda_dad` visible when only MS files exist

Positive-ion anthocyanin gate:
- process POS files separately instead of expecting NEG mode to recover anthocyanins
- require aglycone fragments such as cyanidin 287, pelargonidin 271, peonidin 301, delphinidin 303, petunidin 317, and malvidin 331
- infer sugar class from neutral losses, but keep exact position unresolved without standards or same-method RT anchors
- explicitly review m/z 611 positive-ion conflicts: delphinidin-rutinoside requires the delphinidin 303 aglycone, while cyanidin-dihexoside/sophoroside requires the cyanidin 287 aglycone. If the precursor matches but the aglycone fragment disagrees or is missing, classify as `same_mz_different_name` or `anthocyanin glycoside isomer`, not as an exact compound.

Name-normalization gate:
- before comparing with paper/manual/supervisor tables, normalize common synonyms and spelling variants, then report strict and broad accuracy separately
- strict match = exact/synonym after normalization
- broad match = same unresolved family, such as flavonol glycoside family or caffeoylquinic acid family
- conflict = same precursor m/z but different candidate name; resolve only with fragment, RT, DAD/PDA, SIRIUS, PeakView, or standard evidence
- always preserve both `Conservative identification` and `Possible exact annotation` in review outputs when the raw evidence supports a family but not the exact isomer/position

Phenolic-acid rescue gate:
- include trihydroxycinnamoylquinic acid candidates around negative-ion m/z 371 with quinic-acid fragment 191 during screening
- keep these rows in supplementary/review when only one fragment is present; promote only with RT/library/SIRIUS/PeakView/standard support

External evidence rescue:
- after open discovery, run `scripts/merge_external_evidence_and_refine.py` to combine candidates with standards, DAD/PDA, PeakView, and SIRIUS summary rows
- allow high-priority review candidates to move to the main tentative table only when multiple independent supports agree
- allow `confirmed_level_1` only when same-method standards match RT, precursor, and MS/MS

Isomer rule:
- positional isomers, stereoisomers, glycoside linkage/position variants, and catechin/epicatechin-type pairs remain unresolved without standards or same-method RT anchors.
- use `templates/isomer_rt_anchor_template.csv` to store standards, same-method RT anchors, and literature-backed elution rules
- when only family-level fragments are present, report an unresolved isomer group rather than a specific structure

PeakView / SCIEX OS manual review gate:
- Use PeakView after automated discovery, not instead of automated discovery.
- Review manuscript-main candidates and borderline supplementary candidates first.
- Use `templates/peakview_manual_review_template.csv` to record the result.
- Acceptable supporting files include EIC/XIC peak area tables, MS/MS peak lists, library search exports, Formula Finder exports, and screenshots showing EIC + MS1 + MS2 at the same RT.
- Check EIC peak shape, baseline, coelution, shoulder/split peak, saturation, blank signal, MS1-MS2 RT alignment, and whether MS2 was acquired near the EIC apex.
- PeakView `pass` supports keeping a tentative row but does not create Level 1 without standards.
- PeakView can demote a row when the EIC is poor, coelution is clear, the MS2 event is off-apex, or the blank signal is visible.
- If standards are present and PeakView confirms same-method RT plus MS2, upgrade the row to Level 1 only after the standard artifact is merged.
- If PeakView and automated MS2 evidence conflict, use the raw chromatographic evidence as controlling evidence and demote until resolved.

### 7. Evidence Gate

Every named row must pass through the evidence audit:

```powershell
python {SKILL_DIR}\scripts\make_peak_evidence_audit.py --all-table <paper_style_all_peak_level.csv> --pubchem-table <rule_matches_with_pubchem.csv> --library-table <public_library_feature_matches.csv> --network-nodes <ms2_network_nodes.csv> --out-dir <evidence_audit>
python {SKILL_DIR}\scripts\audit_precursor_adduct_consistency.py --candidates <paper_style_all_peak_level.csv> --out <evidence_audit\precursor_adduct_audit.csv> --polarity <NEG_or_POS_from_mzML>
python {SKILL_DIR}\scripts\audit_ms1_ms2_identity_consistency.py --candidates <paper_style_all_peak_level.csv> --features <mgf_all_features.csv> --adduct-audit <evidence_audit\precursor_adduct_audit.csv> --out-dir <evidence_audit\ms1_ms2_identity>
```

Output buckets:
- `manuscript main`: strong tentative evidence
- `supplementary high-priority review`: plausible and rescueable only with standards/RT/blank/QC
- `supplementary low-priority review`: weak or ambiguous but not impossible
- `do not report`: too weak, artifact/background evidence, or blocked by evidence

Do not count every discovered feature as a compound identification.

Also produce `curation_gap_audit.csv` after gating. It must contain every plant-plausible or high-priority-review feature that was not placed in the manuscript-main/formatted table, preserving RT, precursor m/z, best conservative name, score/cosine/shared fragments, reason for exclusion, and the evidence needed for rescue. Use this audit to answer count disputes such as "manual found 20 but the table has 12".

When MS-DIAL feature evidence exists, rebuild final evidence tables from the MS-DIAL row-level feature universe before reporting counts. Do not keep using an older MGF-only final table as the manuscript table after MS-DIAL/EIC/MS1-MS2 linkage has been generated:

```powershell
python {SKILL_DIR}\scripts\build_msdial_feature_evidence_tables.py --msdial-step4-features <analysis\step4_msdial_row_level_summary\step4_msdial_row_level_features.csv> --rule-matches <analysis\mgf_discovery\mgf_rule_matches.csv> --target-backsearch <analysis\target_backsearch\target_backsearch_audit.csv> --public-library <analysis\public_library\public_library_feature_matches.csv> --out-dir <analysis\latest_final_msdial_feature_based> --ppm 10 --abs-da 0.01 --rt-tolerance-min 0.20
python {SKILL_DIR}\scripts\build_candidate_count_ladder.py --formatted-table <analysis\latest_final_msdial_feature_based\msdial_manuscript_main_tentative_limited.csv> --review-table <analysis\latest_final_msdial_feature_based\msdial_supplementary_review.csv> --raw-features <analysis\step4_msdial_row_level_summary\step4_msdial_row_level_features.csv> --rule-candidates <analysis\mgf_discovery\mgf_rule_matches.csv> --library-matches <analysis\public_library\public_library_feature_matches.csv> --out-dir <analysis\count_ladder_msdial_feature_based>
```

Rules:
- Treat the MS-DIAL feature ID as the primary row identity.
- Merge MGF rule matches, target back-search, public-library hits, PubChem, SIRIUS, and literature only as evidence layers attached to a feature.
- If a row lacks MS-DIAL feature/EIC/MS2 linkage, it cannot enter the manuscript-main table even when the old MGF table named it.

If PeakView review exists:
- merge review columns into the evidence workbook
- use `manual_decision=keep` to retain the current bucket
- use `manual_decision=demote` to move main-table candidates to supplementary high-priority review
- use `manual_decision=do_not_report` to remove unsafe rows from reporting
- use `manual_decision=promote` only when automated MS2 evidence is already strong; do not claim confirmed without standards

Merge command:

```powershell
python {SKILL_DIR}\scripts\merge_peakview_manual_review.py --candidates <latest_all_candidates.csv> --peakview-review <filled_peakview_manual_review.csv> --out <latest_all_candidates_with_peakview.csv>
```

### 8. Repeated Peaks

Keep peak-level rows. Do not merge different RT/features with the same tentative annotation unless the user explicitly asks for a compound summary.

Use notes:
- `same tentative annotation; separate chromatographic peak`
- `possible isomer/adduct/in-source/coelution; manual review needed`

When the user asks to remove duplicates, return two numbers:
- peak-level rows after removing exact duplicate feature records only;
- non-redundant annotation groups after synonym/family normalization.

Warn that non-redundant grouping can hide real isomers unless standards, RT anchors, or PeakView review prove the peaks are the same compound.

### 9. Outputs

Always produce:
- raw QA summary
- dual-conversion manifest and logs
- post-conversion audit JSON/CSV and TIC/BPC points
- PeakView manual review table when provided
- all peak-level candidates
- candidate count ladder
- curation gap audit for credible excluded candidates
- manuscript-main tentative table
- supplementary / needs-review table
- evidence audit workbook
- method limitations report

When possible also produce:
- structure images for exact PubChem CIDs
- public-library match table
- PubChem spectral info table
- MS2 similarity network nodes/edges
- MZmine/MS-DIAL status log

### 9.1 Paper-Style Identification Table

When the user asks for a table like a manuscript figure/table, generate a formatted peak-level table after evidence gates, not before them.

Required table title pattern:

`Table 1. Detection and tentative identification by HPLC-ESI-QTOF-MS/MS of <evidence-threshold> peak-level candidates in <sample>.`

Required sections:
- `Manuscript-main tentative candidates`
- `Supplementary / high-priority review candidates`

Required columns:
- `Peak`
- `RT (min)`
- `Chemical formula`
- `MW`
- `Exact mass (m/z)`
- `MS (m/z)`
- `MS2 (m/z)`
- `Error (ppm)`
- `Tentative identification`
- `lambda max (nm)`
- `Reference`

Formatting and evidence rules:
- Keep peak-level rows; do not collapse repeated tentative names unless a separate compound-level summary is requested.
- Use the strongest conservative name supported by raw MS evidence.
- Same-feature multiple-name conflicts must use family/isomer wording, such as `anthocyanin glycoside isomer / same-mz conflict`, unless DAD/PDA, RT standard, authentic standard, or PeakView resolves the exact name.
- `lambda max (nm)` is `-` unless measured same-method PDA/DAD evidence exists.
- `Reference` must summarize evidence sources, e.g. `This study; library; SIRIUS`, `This study; library`, or `This study; manual review`.
- Public-library-only, SIRIUS-conflict, same-m/z conflict, borderline ppm, and one-fragment rows belong in supplementary/high-priority review unless independent evidence resolves them.
- Add a footnote stating that all identifications are tentative without authentic standards; SIRIUS/CSI:FingerID/CANOPUS are supporting evidence only; repeated tentative names are retained as separate peak-level rows; exact isomer and sugar linkage/position remain unresolved without RT standards; and no measured PDA/DAD lambda max was available when lambda max is `-`.

### 10. Blocking Conditions

Keep these limitations explicit:
- no standards -> no Level 1
- no blank -> no background subtraction
- no QC/repeats -> no reproducibility/CV filter
- feature table without QC audit -> no paper-grade feature filtering claim
- no PDA/DAD -> no lambda max
- no complete sample prep/standard curve -> no absolute quantification
- no valid SIRIUS login/subscription -> no CSI/CANOPUS confirmation
- SIRIUS summary absent -> no SIRIUS evidence in final table
- full MGF too large -> subset high-information MS2 spectra first, then expand
- only MGF fallback -> weaker than full feature-table workflow
- mzML conversion failed -> no strong chromatographic peak-table claim
- missing conversion manifest/logs -> weak reproducibility record
- conversion audit failed -> no final qualitative reporting from this conversion
- conversion audit warning -> continue with limitations and inspect logs/TIC-BPC
- MGF/mzML MS2 count mismatch -> incomplete or duplicated MS2 coverage is possible
- MGF low-quality feature -> supplementary/review or internal only
- no PeakView review -> borderline main-table rows remain conservative
- PeakView poor EIC/coelution/off-apex MS2 -> demote or do not report
- PeakView blank signal visible -> require blank/QC filtering before main-table reporting
- isomer without RT anchor -> unresolved isomer group only
- Q1 literature not verified -> literature evidence cannot support final-table identification

## Minimal Paper-Ready Decision

A row enters the main tentative table only when all conditions are true:
- a real chromatographic peak/feature is present at the reported RT and m/z;
- MS2 is linked to that peak by precursor m/z and RT; off-apex or ambiguous links are demoted;
- precursor error is <=5 ppm for strict main-table mass support, or 5-10 ppm only when a same-method standard/RT anchor or strong experimental MS/MS library support justifies a documented rescue;
- diagnostic MS2 has at least one class-specific fragment and the row has either at least two diagnostic/shared fragments or a strong experimental library match;
- RT behavior is plausible for the compound class and route;
- public experimental library support, strong diagnostic chemistry, SIRIUS formula/class agreement, or same-method RT/standard support agrees with the conservative name;
- contaminant/background/adduct/in-source-fragment checks do not block the row;
- uncertainty is explicitly named.

A row belongs in supplementary/review when:
- EIC has a local signal but the wider window suggests neighbor/coelution, broad peak, shoulder/split peak, or apex mismatch;
- only one diagnostic fragment;
- ppm is 5-10 without a strict rescue artifact;
- RT behavior is suspicious;
- isomer cannot be resolved;
- public library is absent or conflicting;
- blank/QC is needed to decide.

A row belongs in do-not-report when:
- it was generated only from MGF/MS2 scan metadata and no EIC/feature peak exists;
- PeakView or mzML EIC shows a flat/noise-only trace at the reported RT;
- MS2 was acquired away from the chromatographic apex and no feature export rescues the link.

