# Full Operating Manual (Archived From SKILL Entry)

Use this skill for fruit or plant LC-MS/MS qualitative analysis, paper-style MS identification tables, structure images, and audit/correction of existing MS identification sheets. Its primary strength is plant secondary metabolites in fruit and related tissues, especially phenolic acids, organic acids, flavonoids, flavonoid glycosides, procyanidins, and anthocyanins. Treat the current skill name as a legacy name; the operating scope is plant LC-MS/MS analysis with plant-specific rule packages, including blue honeysuckle as one package.

## Execution Agent Entry

Treat this skill as an execution Agent backed by deterministic scripts. For every new raw dataset, use `scripts/run_lcmsms_analysis_agent.py` as the first executable entry. Do not start conversion, tool preflight, feature extraction, annotation, PeakView, SIRIUS, MZmine, or final reporting before this entry returns `entry_gate_passed_ready_for_conversion`.

Required intake fields:
- plant/species or stable plant code;
- plant part;
- `flower` or `nonflower`;
- `POS` or `NEG`;
- raw file;
- matching `.wiff.scan` companion for SCIEX WIFF.

If any intake field is missing, write `lcmsms_agent_state.json` with `status=blocked_missing_sample_metadata`, ask only for the missing fields, and stop. Never infer missing plant identity or plant part from an opaque project filename.

```powershell
{PYTHON} {SKILL_DIR}\scripts\run_lcmsms_analysis_agent.py --raw-file <sample.wiff> --raw-scan-file <sample.wiff.scan> --plant <plant> --plant-part <part> --flower-state <flower_or_nonflower> --polarity <POS_or_NEG> --out-dir <analysis_dir>
```

The final pipeline is non-bypassable: every call to `scripts/run_final_lcmsms_pipeline.py` must include the passing Agent state, passing entry manifest, and the same raw file used by the Agent entry:

```powershell
--agent-state <analysis_dir\lcmsms_agent_state.json>
--entry-gate-manifest <analysis_dir\00_strict_entry_gate\strict_entry_gate_manifest.json>
--raw-file <sample.wiff>
```

## Precedence And Environment

Use this single conflict order:
1. Raw MS evidence and current run artifacts.
2. `references/strict_execution_enforcement.md`.
3. `references/final_pipeline_contract_v1.md`.
4. `references/analysis_execution_contract_v3.md`.
5. Task-specific references named below.
6. The rest of this `SKILL.md`.

Environment placeholders:
- `{SKILL_DIR}`: this skill folder.
- `{PROJECT_DIR}`: active analysis workspace.
- `{TOOLS_DIR}`: local vendor/open-source tool folder.
- `{PYTHON}`: Python executable used for the active run.
- `{ANALYSIS_DIR}`: current sample analysis directory.

Keep machine-specific paths, software versions, login states, GUI probe results, and dated run observations in manifests/ledgers, not in reusable rules. Treat any absolute path in old examples as a local default that must be resolved to the placeholders above before a new run.

Default tolerance table:

| Use | Precursor tolerance | RT tolerance | Fragment tolerance |
| --- | --- | --- | --- |
| `strict_main_table` | `10 ppm` and adduct/polarity pass | `0.20 min` same-peak linkage | `0.06 Da` |
| `target_backsearch` | `10 ppm`; rescue searches must be labeled non-strict | `0.25 min` unless target RT is unavailable | `0.05 Da` |
| `feature_cross_validation` | `10 ppm` | `0.10 min` | not used |
| `library_screening` | `10 ppm` precursor gate | route-dependent | `0.06 Da` or library setting |
| `eic_peak_review` | `10 ppm` or `0.01 Da`, whichever is wider | local apex window `0.20 min` | not used |

Read `references/strict_execution_enforcement.md` before every new analysis, rerun, manuscript-count answer, manual-comparison, official-method comparison, or skill-quality audit.

External tool landing rule: for SIRIUS, MZmine, PeakView/SCIEX OS/Analyst, and ProteoWizard, run `scripts\preflight_analysis_toolchain.py` before claiming that the external route is usable. The required output is `external_tool_landing\external_tool_landing_ledger.csv` plus one route-level `*_landing_status.json` for each of the four routes. A tool is not "used" because an executable exists. It is used only when its route row is `complete` with evidence artifacts, or `usable_partial` with explicit limitations and downstream merge. Missing executables, missing login/license, missing validated MZmine batch, missing PeakView candidate export, or failed conversion QA must be recorded as `blocked_method_or_license`, `blocked_missing_input`, or `blocked_missing_artifact` in that ledger.

Minimum external landing command:

```powershell
python {SKILL_DIR}\scripts\preflight_analysis_toolchain.py --tools-dir <tools_dir> --out-dir <analysis\external_tool_landing_preflight> --mzml <sample.mzML> --mgf <sample_ms2.mgf> --feature-table <feature_mgf_ms2_link_audit.csv>
```

When no vendor PeakView/SCIEX OS/Analyst export or filled review table exists and conservative surrogate evidence is acceptable, add:

```powershell
--run-peakview-surrogate --surrogate-max-features <candidate_count>
```

Interpretation: ProteoWizard is complete only when raw conversion tools and conversion QA pass, or usable-partial when an existing mzML/MGF pair writes a conversion audit but cannot prove raw conversion on this machine. SIRIUS is complete only when login/license/terms preflight passes and later summary CSV files are written. MZmine is complete only after a validated batch produces feature evidence; a prepared cross-check package is usable-partial or blocked, not evidence. PeakView is complete only with candidate-level vendor/manual review artifacts; mzML-derived surrogate review is usable-partial and conservative.

No-standards/no-blank-QC operating rule: when the user cannot provide standards, blanks, or QC, continue analysis in conservative qualitative mode instead of blocking discovery. The workflow must still run peak-first discovery, MS1-MS2 same-peak linkage, EIC/PeakView/surrogate peak review, and `scripts\build_human_like_candidate_review.py`. The final wording must be `credible real peak`, `tentative annotation`, `family/isomer candidate`, `unknown feature`, or `do_not_report`; it must not say `confirmed`, `Level 1`, `background-clean`, or `QC-stable`. This mode is complete only when `06b_human_like_candidate_review\human_like_candidate_review_summary.json`, `human_like_candidate_decisions.csv`, and candidate cards are written and merged before final reporting tables.

Read `references/final_pipeline_contract_v1.md` for every full rerun, disputed result, manual comparison, manuscript-count answer, or user challenge that the skill did not truly execute every step. For these tasks, run `{PYTHON} {SKILL_DIR}\scripts\run_final_lcmsms_pipeline.py` with `--agent-state <lcmsms_agent_state.json>`, `--entry-gate-manifest <passing_manifest>`, and `--raw-file <sample.wiff>`, then use `final_pipeline_manifest.json`, `final_count_ladder.csv`, and `final_master_evidence_table.csv` as the final authority. The final manifest must contain postflight method-completeness and workflow-gate audits; if `postflight_blockers` is non-empty or the manifest status is `blocked_postflight_workflow_gate`, do not report a final/paper-ready count. If the user requests PeakView/vendor review/official peak evidence or says every step must be strict, run the final pipeline with `--peakview-required`.

Read `references/analysis_execution_contract_v3.md` for every new, disputed, rerun, manuscript-count, manual-comparison, or unfamiliar dataset task.

Read `references/generalization_protocol_v4.md` whenever the user asks whether the skill handles arbitrary unfamiliar data, demands broad coverage, or challenges whether the workflow is only memorizing one dataset. Strict coverage must be scored at default `<=10 ppm`; wider searches are rescue only and must not be counted as strict coverage or paper-ready evidence.

Core rule: raw MS evidence is the authority. Existing Excel outputs and paper target lists are references, not ground truth.

Default rule: run an evidence-gated open-discovery workflow. Do not assume that a dataset contains 54 compounds or any other fixed count. Build a full feature/candidate universe from raw MS1/MS2 evidence first, then annotate, score, audit, and rank by evidence. Never let a rule library or manual target list define the entire candidate universe.

Peak-first correction rule: a chromatographic peak must exist before a named compound can enter a manuscript-main table. An MGF MS2 scan is not a peak. If a user, EIC image, PeakView screenshot, or audit shows no visible target-RT peak, flat/noise-only trace, dominant neighboring peak, or off-apex MS2, immediately read `references/peak_first_feature_workflow.md`, invalidate the affected row for main-table use, and rebuild from peak-first feature evidence.

Workflow discipline rule: every analysis must be run as gated work, not as a loose collection of tools. For each step, record the required input, tool/script used, output artifact, status, and blocking reason. A tool is "used" only when it produces an auditable output file that is merged into the evidence chain or listed in the workflow/tool-gap manifest. Installed, prepared, timed out, login-blocked, model-missing, method-missing, or batch-XML-missing tools are not evidence.

100% landing contract: every required workflow part must produce one of two things before the next part can be called complete: (1) a non-empty artifact that is merged into the evidence chain, or (2) a written `blocked_*` / `usable_partial` record in the execution ledger and workflow gate manifest. No part can be satisfied by memory, explanation, screenshots of software availability, planned commands, installed tools, or old outputs from another run. If a step lacks a current artifact or a current blocked state, stop final reporting and set the run status to `blocked_step_not_landed`.

Step-by-step completion rule: finish and verify each active step before starting the next reporting claim. For each step, write `step_name`, `input_paths`, `command_or_tool`, `expected_artifacts`, `actual_artifacts`, `artifact_status`, `row_counts`, and `blocking_reason` into the run ledger. The final answer must summarize this ledger instead of relying on prose memory.

Independent discovery landing rule: a new dataset must create an independent candidate universe before using any senior-student/manual answer as an audit. Required independent artifacts are `analysis_route.json`, conversion QA, feature table or explicit feature-table block, full raw feature/MS2 universe artifact or `blocked_missing_raw_feature_universe`, `feature_first_fresh_initial_screening_candidates.csv`, `00_independent_full_raw_target_rescue\target_backsearch_audit.csv` or `blocked_missing_raw_feature_universe`, same-peak audit, peak/EIC or PeakView review artifact or explicit block, final master evidence table, count ladder, curation/coverage audit, and workflow gate manifest.

Manual/literature target rule: if the user provides a senior-student table, supervisor table, screenshot, paper table, DOI/PDF target list, or says another analyst found compounds, treat it as a first-class targeted back-search input before any final table or count claim. Convert every visible/listed row into a target CSV, then search the full raw feature universe by precursor m/z/adduct/polarity, RT when comparable, diagnostic MS2 fragments, and name/family synonyms. Union recovered targets with open-discovery candidates before Step 6 evidence scoring. Do not compare the manual table only against the final curated table; that hides false negatives.

Target identity hard gate: every target row must have a unique compound-level key, not only a shared literature/package/source id. The unique key is `target_id + compound/conservative_name + target_mz + polarity/adduct` or an equivalent generated `target_uid`. A source group such as `CITRUS_GENERAL_PHENOLIC` can describe the literature package, but it must not be used as the row key for several compounds. If multiple target rows share the same row key, stop target back-search/final merge and regenerate the target list with unique keys. This prevents one recovered raw feature, such as `m/z 163`, from being copied to unrelated targets such as caffeoylquinic, feruloylquinic, gallic, caffeic, or ferulic acid.

Precursor-name hard gate: a specific compound name is allowed only when the observed precursor m/z matches that compound's expected adduct/formula/polarity within the active tolerance. Diagnostic fragments, neutral losses, or family fragments can support class wording, but they must not create exact candidate names when the precursor does not match. Example: in NEG mode, `m/z 163 [M-H]-` can support `p-coumaric-acid-like / phenolic-acid fragment` review, but it must not be reported as caffeoylquinic acid (`~353`), feruloylquinic acid (`~367`), gallic acid (`~169`), protocatechuic acid (`~153`), caffeic acid (`~179`), or ferulic acid (`~193`). Rows failing this gate must be collapsed to conservative class/fragment wording or moved to `do_not_report`; do not list one feature as many exact substances.

Manual target execution hard gate: when a manual, senior-student, screenshot, literature, or supervisor target list exists, the final orchestrator must be run with `--manual-targets <target_csv>` and `--raw-feature-universe <raw_feature_universe_csv>`. The run must create `00_manual_target_backsearch\target_backsearch_audit.csv`, `00_high_recall_target_union\high_recall_targets_with_manual_union.csv`, `00_merged_target_backsearch_audit\target_backsearch_audit_merged.csv`, and `manual_target_false_negative_audit.csv`. If any manual row is raw-recovered but missing from the final master table, or present only as an unnamed feature, set final status to `blocked_manual_target_coverage_gap`; do not report a complete final result, a paper-ready count, or a claim that the workflow covers the human table.

Failure rule: if a generated table shows widespread MS1/adduct/formula/MS2/name conflicts, or if the user/manual review says most rows do not match raw evidence, invalidate the table family and restart from raw feature discovery. Do not keep polishing a bad curated table.

Failure rule: if a manual/literature/screenshot target table exists and `target_backsearch_audit.csv` is missing, the candidate universe is incomplete. Do not state the manuscript-eligible compound count, do not say the skill found all plausible compounds, and do not produce a manuscript-style final table except as an explicitly incomplete draft.

Failure rule: if a manual/literature/screenshot target table exists and `manual_target_false_negative_audit.csv` is missing, the comparison is incomplete. If `manual_target_false_negative_audit.csv` contains `manual_target_raw_recovered_but_missing_from_final_master` or `manual_target_present_but_not_named`, the final pipeline is blocked for completeness until those rows are either added to the evidence matrix, demoted with row-level reasons, or marked as RT/isomer/PeakView conflicts.

Failure rule: if `workflow_gate_manifest.csv` is missing, final reporting is not allowed. Generate it before any final answer that claims tools were used, counts are final, or rows are paper-ready.

Unknown-data recall rule: for unfamiliar datasets, run `high_recall_first` before strict evidence gates. The first objective is to recover more plausible candidates than a manual first pass by unioning raw open discovery, plant-specific literature targets, manual/screenshot targets, diagnostic fragment mining, library/SIRIUS/network evidence with written output, and EIC/PeakView/surrogate review with written output. The second objective is to demote weak rows. If an evidence layer has no written output, record it as `blocked_missing_artifact`, `blocked_method_or_license`, or `not_used_optional`; do not describe it as used. Do not use a strict final table as the measure of whether the search was complete.

Failure rule: if a human/manual/literature target list exists and the workflow does not produce a false-negative audit showing which targets were recovered, conflicted, RT-shifted, MS1-only, or not found, the analysis has not answered the user's comparison question.

Beyond-reference candidate rule: a manual/senior-student/supervisor/literature table is a reference floor, not the candidate universe. When such a table exists, the workflow must also produce `beyond_manual_candidates.csv` from the full candidate universe. Do not optimize only to reproduce the reference table. A result can claim broader coverage only when it reports both strict target coverage and additional defensible candidates beyond the reference list.

Independence rule: never build the primary result by copying, optimizing to, or reverse-fitting a manual/senior-student/supervisor table. The workflow must first produce an independent discovery package from raw data (`independent_candidate_universe`, evidence matrix, count ladder, and curation gap audit). Use a manual/reference table only after independent discovery, and only as an external audit for false negatives, conflicts, and beyond-reference discovery. If the independent discovery package is missing, stop and report `independent_discovery_missing`; do not compare against the manual table as if it were the answer key.

For the full general workflow, read `references/lcmsms_workflow_v2.md` when analyzing new data, optimizing the skill, explaining limitations, or deciding main-table vs supplementary/review vs do-not-report. For every new dataset or route dispute, read `references/tissue_matrix_routing.md` and produce an `analysis_route` before annotation. When the dataset prefix or user request matches sea buckthorn, blue honeysuckle/haskap, Physalis/guniang/cape gooseberry, mulberry, jaboticaba/jabuticaba, or cranberry, also read `references/plant_specific_lcmsms_rules.md`, `references/plant_tissue_priority_rules.md`, and filter `references/plant_literature_targets.csv` for the matched `plant_rule_packages` before candidate annotation. For every plant LC-MS/MS annotation or manuscript-table decision, read `references/compound_class_msms_rules.md` before promoting named compounds. When the user provides new papers, DOI lists, PDFs, screenshots, or supervisor literature tables to improve this skill, read `references/user_literature_intake_workflow.md` and immediately convert reusable evidence into the appropriate reference/template files. When explaining why a workflow choice is authoritative, also read `references/method_authority_notes.md`. When using literature, building target lists, or optimizing evidence rules, read `references/core_lcmsms_literature.md`. Use verified SCI Q1 / high-impact-factor plant-chemistry and food-chemistry literature first for manuscript-supporting rules; record quartile source, year, journal, DOI, and URL whenever literature is used as final-table support. When writing or improving scripts, choosing parsing/matching libraries, borrowing GitHub implementation patterns, or adding computational scoring, read `references/computational_ms_tooling.md`.

When the user says peaks are missing, MS1 and MS2 do not match, EIC/PeakView review is weak, MGF-only results are unreliable, or asks how to solve feature detection/MS1-MS2/EIC problems, read `references/feature_linkage_eic_hardening_protocol.md`. This protocol controls the hard gates for real chromatographic feature detection, explicit MS1-MS2 linkage, and EIC peak-shape scoring.

When optimizing the skill itself or when the user challenges whether the skill is rigorous, read `references/strict_execution_enforcement.md` and `references/skill_quality_standards.md`, run `scripts/audit_skill_strictness.py`, and update the workflow as executable gates, validation loops, and artifact requirements instead of vague prose.

When the user asks whether every bundled script is usable, whether scripts are merely written but not landed, or whether unused scripts must be removed, run `{PYTHON} {SKILL_DIR}\scripts\audit_skill_scripts.py --skill-dir {SKILL_DIR} --out-dir <audit_out>`. Treat scripts reported as `canonical_pipeline_step` as required final-pipeline scripts, `route_specific_or_optional_referenced` as conditional route scripts, and `orphan_candidate_review` as scripts that require either wiring into SKILL/routing or deprecation/removal after review.

Conditional script routes:
- Single disputed Excel/raw row: run `scripts/audit_ms_identification.py --excel <table.xlsx> --raw <raw_file> --row <row_number> --workspace <out_dir>`.
- Old area or reproducibility challenge: run `scripts/audit_peak_area_reproducibility.py --current <current_feature_or_candidate_csv> --reference-old <old_area_csv> --integration-metadata <metadata_file> --out-dir <out_dir>`.
- RT-anchor evidence supplied: run `scripts/check_rt_alignment.py --observed <final_master_or_table_csv> --rt-library <rt_library_csv> --standard-runs <standard_runs_csv> --out-dir <out_dir>`.
- Missing manual/literature targets after strict search: run `scripts\raw_sic_missing_target_check.py`, `scripts\summarize_raw_sic_outputs.py`, `scripts\wide_missing_target_mdpeak_search.py`, and `scripts\review_missing_targets_exhaustive.py` only as labeled rescue/review evidence; keep wider ppm results outside strict/paper-ready counts.
- Peak evidence was rebuilt after Step 4: run `scripts\rebuild_step4_row_level_from_peak_evidence.py --base-step4 <step4_csv> --peak-evidence <feature_peak_evidence_audit.csv> --out-dir <out_dir>`.
- MetFrag is installed and candidate structures remain unresolved: run `scripts\run_metfrag_candidate_ranking.py --input-table <candidate_table.csv> --out-dir <out_dir>` and use the result as structure-ranking support only, not Level 1 evidence.

When the user asks how close the skill is to an official/standard MS workflow, whether every installed method is complete, or what still differs from official LC-MS/MS detection, read `references/official_method_execution_completeness.md` and run `scripts/audit_method_execution_completeness.py` on the active analysis directory before answering.

When the user challenges peak finding, says a reported RT has no peak, or provides PeakView/EIC screenshots, read `references/peak_first_feature_workflow.md` before defending or rerunning any table.

## Scientific Authority and Scope

This skill follows these methodological principles:

- Use MSI/Chemical Analysis Working Group-style confidence language: standards-supported confirmed identifications are different from putative annotations, class-level annotations, and unknown features. Public database names, exact masses, PubChem CIDs, and in-silico predictions cannot create Level 1 evidence.
- Use feature-based LC-MS/MS logic from GNPS FBMN, MS-DIAL, and MZmine-style workflows: first preserve chromatographic features and MS/MS spectra, then add spectral library matches, molecular networking, rules, and external predictions as evidence layers.
- Treat SIRIUS/CSI:FingerID/CANOPUS and MetFrag as second-layer formula, structure, or class support. They are useful for prioritization and resolving candidates, but they are not standards and do not prove exact positional isomers.
- Treat SIRIUS formula disagreement as a veto for the exact candidate name. CANOPUS/ClassyFire class similarity can support only class-level wording; it must not add positive score to a named compound when the SIRIUS formula conflicts with the candidate/adduct formula.
- Treat blank, QC, and pooled-QC evidence as required for background and reproducibility claims. Without blank/QC/replicates, the workflow can still screen qualitatively, but it cannot claim background-clean or reproducibility-filtered paper-grade features.
- Treat PDA/DAD and same-method RT anchors as independent orthogonal support. Lambda max must be measured in the same dataset or method; literature UV values cannot be copied into result tables as measured evidence.
- Treat manual/supervisor/paper Excel tables as reference lists for targeted audit. They must be checked against raw m/z, RT, MS2, and chromatographic evidence; they are not ground truth.

Scope limits:

- Fruit data: the default rule package is appropriate for organic acids, phenolic acids, flavonoids, flavonoid glycosides, procyanidins, anthocyanins, and common fruit metabolites.
- Non-flower broad plant data: allowed only after routing. Anthocyanins and flower pigment calls are downweighted by default and cannot dominate the manuscript-main table without independent support from raw MS/MS, RT/PeakView, DAD/PDA, standards, or strong matrix-specific literature plus library evidence.
- Leaf data: allowed, but the workflow must add leaf-specific screening for chlorophylls/chlorophyll catabolites, lipids, waxes/cuticular compounds, terpenoids, alkaloids when relevant, plant hormones, pesticides/contaminants, and stronger blank/background review.
- Roots, stems/branches, seeds, flowers, processed products, and unknown plant tissues: allowed only with a documented tissue/matrix route and a selected rule package. If no tissue-specific rules exist, report the run as broad exploratory screening with expected false negatives.
- Non-plant biological samples, pharmacology screens, environmental unknowns, and contaminant-only studies require a separate domain-specific rule package before final reporting.

## Canonical Workflow

### Step 0: strict entry gate

For every new raw dataset, rerun, disputed route, manual comparison, or user request that says to execute strictly, run only the strict entry gate first:

```powershell
python {SKILL_DIR}\scripts\strict_entry_gate.py --raw-file <raw.wiff> --raw-scan-file <raw.wiff.scan> --sample-label <plant_part_flowerstate_polarity_sampleid> --out-dir <analysis\sample\00_strict_entry_gate>
```

The gate must write `strict_entry_gate_manifest.json` and `analysis_route.json` before any raw-data processing starts. If the user did not provide enough route metadata, run the gate without inventing missing fields and stop on `blocked_route_missing_metadata`. If a SCIEX `.wiff` companion is missing, stop on `blocked_raw_pair_missing`.

Before this gate passes, do not copy, convert, run `msdir`, run `msaccess`, run toolchain preflight as analysis evidence, annotate, build candidates, or generate any table. The only allowed actions are checking that the named files exist, running this gate, and asking the user for the missing plant/sample prefix, plant part, flower/nonflower state, polarity, or raw companion file.

Before final reporting, create a workflow gate manifest:

```powershell
python {SKILL_DIR}\scripts\build_workflow_gate_manifest.py --analysis-dir <analysis\sample> --out-dir <analysis\sample\workflow_gate_manifest> --high-recall-required --strict-final
```

Use `--manual-targets-present` whenever a senior-student/manual/screenshot/literature target table exists. Use `--feature-table-required` when the user asks for paper-grade output, PeakView-like review, blank/QC support, or when MS1-MS2 linkage is disputed. Use `--peakview-required` whenever the user requests PeakView, a PeakView artifact is present, or the answer claims PeakView evidence; TIC-only PeakView export must remain `usable_partial` until candidate-level XIC/export/screenshot/manual review is present.

The manifest must be read before the final answer. For final paper/count/manuscript/manual-comparison answers, use `--strict-final`; use `--fail-on-blocked` in validation runs. Report steps as `pass` or the exact `blocked_*` status. Do not describe a blocked tool as used. If `final_reporting_allowed=false`, the final answer must say `screening_only` or the exact blocked reason instead of giving a paper-ready count.

For full reruns, disputed outputs, or important datasets, do not stop after producing formatted tables. Run `scripts/run_final_lcmsms_pipeline.py` with `--agent-state <lcmsms_agent_state.json>`, `--entry-gate-manifest <passing_manifest>`, `--raw-file <sample.wiff>`, and without `--skip-postflight-audits`; pass `--mgf <sample_ms2.mgf>` when a current `feature_mgf_ms2_link_audit.csv` is unavailable so the orchestrator builds the MS1-MS2 link audit automatically, and pass `--mzml <sample.mzML>` or `--peakview-review <filled_peakview_manual_review.csv>` when peak evidence is unavailable so the orchestrator builds a current EIC/PeakView peak-evidence artifact. Pass `--peakview-required` when PeakView/vendor review is requested or claimed. The final answer must read `final_pipeline_manifest.json` and report `postflight_audits`, `postflight_blockers`, and the final `status`. A table produced before postflight audits is a draft, not a final result.

Required final outputs for manuscript/count/reporting answers:
- `final_pipeline_manifest.json`
- `final_count_ladder.csv`
- the gated master table named in `final_pipeline_manifest.json`
- `05_paper_gap_audit/paper_gap_audit.csv`
- `06_blank_qc_main_table_gate/final_master_blank_qc_gated.csv`
- `07_standard_priority_list/standard_priority_list.csv`
- `08_final_reporting_tables/manuscript_main_tentative.csv`
- `08_final_reporting_tables/supplementary_review.csv`
- `08_final_reporting_tables/do_not_report.csv`
- `08_final_reporting_tables/curation_gap_audit.csv`
- `09_final_table_image/final_reporting_table.png`
- `10_manuscript_text/manuscript_methods_results_draft.md`
- postflight `workflow_gate_manifest.csv`
- postflight `method_execution_completeness.csv`

If any required final output is missing and the final manifest does not record an explicit `blocked_*` or `usable_partial` state for that part, stop manuscript/count reporting and return `blocked_step_not_landed`.

1. Inventory inputs.
   - Raw files: `.wiff` + `.wiff.scan`, mzML, mzXML, or MGF.
   - Metadata: sample, blank, QC, pooled QC, standard, cultivar/group, stage/treatment, tissue type, polarity, PDA/DAD, and any known contamination or treatment context.
   - Require a structured raw filename or nearest folder label: `plant_part_flowerstate_polarity_sampleid`, for example `seabuckthorn_leaf_nonflower_POS_001.wiff`.
   - The structured route can come from the raw filename, nearest folder label, `--sample-label`, or explicit user metadata, but it must pass `scripts/strict_entry_gate.py` before conversion or annotation.
   - If the route evidence lacks any one of these four fields, plant/sample prefix, plant part, flower/nonflower state, or polarity, write `blocked_route_missing_metadata.json`; stop immediately and ask for the missing fields. Do not infer a plant part or flower-state from an unstructured project code.
   - If the route evidence contains contradictory fields, such as `flower` and `nonflower` together, flower state paired with leaf/root/stem/seed/fruit part, or multiple plant parts in one sample name, set `filename_schema_status=warning_conflicting_fields`, `continue_allowed=false`, and `stop_reasons=filename_conflict`; stop immediately.
   - Check raw file completeness in the entry gate before annotation. For SCIEX data, `.wiff` and `.wiff.scan` must be paired; if pairing is incomplete, write `blocked_raw_pair_missing.json`, set `continue_allowed=false`, and stop before conversion.
   - Check support materials in metadata: standards, blank, QC, and PDA/DAD. Missing support materials do not stop exploratory analysis, but they must appear in `support_missing` and `blocked_claims`.
   - Use `templates/qual_metadata_template.csv` when the user can provide metadata.
2. Infer the analysis route before annotation.
   - The first `analysis_route.json` must come from `scripts/strict_entry_gate.py`. After conversion audit is available, rerun `scripts/infer_analysis_route.py` with the conversion audit to enrich raw polarity and scan-count fields.
   - Required route fields: `sample_matrix`, `route_basis`, `filename_schema_conflicts`, `plant_rule_packages`, `plant_rule_aliases`, `plant_rule_basis`, `raw_pair_status`, `support_status`, `support_missing`, `metadata_confidence`, `polarity_from_raw`, `processing_strength`, `allowed_rule_packages`, `downweighted_rule_packages`, `blocked_claims`, and `route_warnings`.
   - Treat the route as a binding analysis controller, not a descriptive label. The parsed plant/sample prefix, plant part, flower/nonflower state, and polarity must decide which plant-specific targets are selected, which compound classes are prioritized, which adducts are allowed, which candidates are downweighted, and which manual/literature targets must be back-searched first.
   - Do not continue with a generic fruit/plant workflow when a plant-specific package exists. If the route identifies citron/citrus, sea buckthorn, blue honeysuckle, Physalis, mulberry, jaboticaba, cranberry, or another configured package, select the package target table before open discovery and before any final-table count.
   - If the selected route and the candidate table disagree, trust the route and raw data first. For example, a `citron_peel_nonflower_NEG` route must prioritize citrus peel NEG targets and must not let unrelated flower/POS/anthocyanin-dominant or generic-library hits dominate the output.
   - If the filename says leaf, route as `leaf`; if it says fruit/berry/pulp/peel, route as `fruit`; if it says root, route as `root`; if it says stem/branch/twig, route as `stem_branch`; if it says seed, route as `seed`; if it says flower/petal/floral, route as `flower`. Treat `nonflower` as a flower-state field, not as a plant part; `nonflower` must be paired with a real part such as leaf, stem, fruit, root, or seed before annotation can continue.
   - If the route is missing or `continue_allowed=false`, stop immediately. Do not produce raw annotation, exploratory screening, or a paper-style table.
   - If route warnings include `anthocyanin_dominant_in_nonflower`, invalidate the anthocyanin-heavy table and rebuild using non-flower broad plant routing.
   - If `plant_rule_packages` is not empty, read `references/plant_specific_lcmsms_rules.md`, `references/plant_tissue_priority_rules.md`, and filter `references/plant_literature_targets.csv` to the matching package. Use these records as target expansion and plausibility support. Plant-specific and tissue-specific literature rules control priority and demotion only; they never override raw RT, precursor/adduct, polarity, MS/MS, or evidence gates.
   - If `plant_rule_basis=multiple_plant_specific_packages`, stop and require a clearer plant/sample prefix before annotation.
3. Verify raw readability.
   - For SCIEX WIFF, use ProteoWizard `msdir` and `msaccess run_summary`.
   - Record vendor, instrument, MS1/MS2 counts, RT range, mzML scan polarity counts, polarity if inferable, conversion logs, and read errors.
   - Audit mzML and MGF together before any candidate naming. Required raw-QA fields include file size, MS1/MS2 counts, mzML MS2 precursor m/z coverage, MGF PEPMASS coverage, MGF RT coverage, empty or low-fragment spectra, MGF-vs-mzML MS2 count ratio, MGF PEPMASS-to-mzML precursor linkage ratio, RT range agreement, TIC/BPC points, and conversion log errors/warnings.
   - Treat missing MS2 precursor m/z, missing MGF PEPMASS, poor PEPMASS-to-mzML linkage, or high empty/low-fragment spectra as evidence-linkage failures. These states do not always stop exploratory review, but they block strong MS/MS identity claims and manuscript-main promotion until fixed or manually reviewed.
   - Treat mzML scan metadata as stronger than filename labels. If a file name says `NEG` but mzML contains only `positive scan`, process and report it as POS and flag the naming conflict.
   - Once mzML scan metadata gives `POS`, `NEG`, or `MIXED`, pass that value explicitly into downstream scripts (`--ion-mode`, `--polarity`, or equivalent). Do not allow filename-based AUTO inference to override mzML polarity.
   - Rerun `scripts/infer_analysis_route.py` with `--conversion-audit <dual_conversion_audit.json>` after conversion audit. The route output must carry `mzml_ms1_count`, `mzml_ms2_count`, `mgf_ms2_count`, `mgf_to_mzml_ms2_ratio`, `mgf_pepmass_to_mzml_precursor_match_ratio`, `conversion_status`, `raw_qa_grade`, `conversion_flags`, and `conversion_blocked_claims`. Downstream annotation must use `polarity_from_raw`, not the original filename token, whenever raw metadata is available.
4. Choose the strongest processing route.
   - First create dual raw conversions: mzML for chromatographic feature extraction and MS2 MGF for spectral matching.
   - Run `scripts/select_feature_extraction_parameters.py` after the analysis route is known. Use `templates/feature_extraction_parameter_template.csv` as conservative starting profiles by matrix/tissue/flower-state/polarity. If no profile matches, block paper-grade feature extraction until the route or parameters are clarified.
   - Run `scripts/plan_primary_feature_extraction.py` before annotation. This plan must choose among existing vendor/MS-DIAL/MZmine feature table, MS-DIAL extraction pending, MZmine extraction pending, mzML present but extractor missing, or MGF fallback.
   - Trusted vendor export > MS-DIAL feature table from mzML > MZmine feature table from mzML > pyOpenMS/OpenMS feature evidence when configured > ProteoWizard MGF fallback.
   - Use peak-first processing. The row cannot be paper-main until a chromatographic feature exists and the MS2 spectrum is linked to that feature by m/z and RT/apex proximity.
   - If MS-DIAL or MZmine is configured, use `scripts/run_primary_feature_extraction.py` to prepare or run it. MS-DIAL requires a validated LC-MS method file; MZmine requires a validated batch XML. If these files are absent, set the tool state to blocked/prepared and do not claim the tool was used.
   - Always run `scripts/diagnose_tool_integration_gaps.py` in a new or disputed rerun before reporting which GitHub/software tools were used. It must say, tool by tool, whether MS-DIAL, MZmine, OpenMS, Spec2Vec, MS2DeepScore, SIRIUS, feature-table routing, and EIC review produced auditable evidence or were blocked by missing method files, batch XML, trained model files, feature tables, summary CSVs, memory, or license/login states. Never describe an installed package as "used" unless it produced an auditable output file that is merged into the evidence matrix or explicitly listed in the gap report.
   - If OpenMS featureXML is supplied, convert it with `scripts/convert_openms_featurexml_to_csv.py`, then rerun the planner using the converted CSV as a feature table.
   - If an existing feature table is supplied, audit its columns for feature ID, RT, m/z, area/intensity, and MS2-link fields before using it as primary evidence.
   - After any vendor/MS-DIAL/MZmine/OpenMS feature table is accepted, run `scripts/link_feature_table_to_mgf.py` to verify that each chromatographic feature links to an MS2 spectrum by precursor m/z and RT.
   - After any MGF/rule/library/SIRIUS/PubChem/literature candidate table exists, run candidate-to-feature same-peak linkage before promoting or counting row-level identities:
```powershell
python {SKILL_DIR}\scripts\audit_candidate_to_feature_same_peak.py --candidates <candidate_table.csv> --feature-ms2-link-audit <analysis\feature_ms2_link\feature_mgf_ms2_link_audit.csv> --out-dir <analysis\candidate_to_feature_same_peak_audit> --ppm-tolerance 10 --rt-tolerance-min 0.20 --min-fragments 4
```
   - A row with `same_peak_status` other than `strict_ms1_ms2_same_peak_pass` cannot enter `manuscript_main_tentative`. `ambiguous_same_peak_review`, `weak_same_peak_review`, `feature_peak_found_but_candidate_ms2_not_exact_linked_scan`, and `no_feature_match_10ppm_0p20min` are review/do-not-report states until PeakView/vendor/manual evidence resolves the row.
- When mzML and feature/candidate rows are available, run `scripts/extract_eic_peak_images.py` to export EIC/XIC PNG images and an `eic_peak_image_audit.csv`. Use these images as the automated visual peak-review layer before asking the user for screenshots. Report three separate counts: `images_written`, strict/global `eic_extracted`, and target-RT `local_peak_pass`. Do not describe `eic_extracted` as the number of images generated. A row can have a generated image and a target-RT local signal while still needing review because a neighboring/coeluting ion dominates the wider EIC window, the peak is broad, blank/QC is missing, or manual PeakView review is absent. If `images_written` is much larger than strict `eic_extracted`, treat this as peak-review evidence, not extraction failure; classify the difference as neighbor/coelution/broad-peak/manual-review-needed unless the audit file shows missing points or no signal.
   - Use a two-tier EIC execution plan to avoid wasting compute while keeping evidence strict. Tier 1 is required for reruns and important candidate tables: extract EIC only for the current candidate table, high-priority review rows, manual/literature targets, and any row whose promotion depends on peak reality. The Tier 1 input table must contain `feature_id`, `mz`, `rt_apex_min`, `rt_start_min`, and `rt_end_min`, and `--max-features` must equal or exceed the candidate count. Tier 2 full feature-table EIC is required only when the user asks for full feature-level image coverage, when a false-negative audit shows targets are being missed, when final reporting depends on all feature rows rather than a candidate subset, or when the method-completeness audit specifically requires full coverage. If a full EIC job is stopped or exceeds the agreed compute budget, record it as `usable_partial_interrupted_full_eic` and do not call it complete.
   - Run `scripts/audit_feature_peak_evidence.py` before manuscript-main promotion. Rows with missing RT/mz, missing MS2 link, off-apex MS2, poor peak shape, coelution, or blank signal must be demoted or kept for review.
   - Run `scripts/summarize_step4_readiness.py` after parameter selection, feature-processing planning, MS2-link audit, peak-evidence audit, and feature-table QC. If feature-table QC cannot run because blank/QC/sample columns or a feature table are missing, record `feature_table_qc_blocked` with the missing artifact. Downstream annotation must honor `overall_step4_status`, `annotation_allowed`, and `manuscript_main_allowed`. If Step 4 is not complete, still preserve screening/review candidate outputs, EIC image outputs, and tool-gap diagnostics; do not silently skip installed tools without explaining the missing artifact.
   - If MS-DIAL or MZmine is installed but no exported feature table exists, report `feature_extraction_required`; do not pretend those tools were used. If method/batch files are absent, run the gap diagnosis and state exactly what is missing: MS-DIAL method/project/export, MZmine batch XML/export, or both.
   - If a MZmine official batch is attempted and blocks on login, resolver, protected modules, export, or other MZmine Pro/community restrictions, write `mzmine4_official_batch_attempt_manifest.json` with the command, completed steps, blocking message, and interpretation. Keep MZmine as `usable_partial` only when the internal chromatogram-builder export exists; do not call official MZmine complete until resolver/deconvolution/export outputs exist.
   - If MS-DIAL or MZmine times out, continue with MGF fallback but label it weaker.
   - If only MGF fallback evidence exists, treat the output as qualitative screening/review. Do not present an MGF-only table as a manuscript-main or final paper-grade identification table unless chromatographic evidence from PeakView/vendor export/MS-DIAL/MZmine/OpenMS, mzML EIC peak audit, blank/QC context, or equivalent manual review is also documented.
   - If EIC/PeakView shows no peak at the reported RT, set `final_bucket=do_not_report_without_more_evidence` and `failure_reason=MS2_scan_not_a_chromatographic_peak`; do not keep the row by changing only the compound name.
   - If `link_feature_table_to_mgf.py` reports widespread `no_ms2_link`, `ambiguous_ms2_link`, or `weak_ms2_link`, stop exact naming and rebuild the feature/MS2 linkage before annotation. This is the main guard against MS1 and MS2 being assigned to different compounds.
   - Rerun `scripts/infer_analysis_route.py` with `--feature-processing-plan <primary_feature_processing_plan.json>` so `analysis_route` carries `feature_processing_selected_route`, `feature_processing_route_status`, `selected_feature_table`, and feature-processing blocked claims.
   - If the data are from a new tissue type or a heavily different chemistry space, add a tissue-specific rule package before annotation begins.
5. Build an open candidate universe.
   - Required first action: build a fresh feature-first initial screening pool from accepted feature spectra before using any previous candidate table, rule output, manual list, or final table. For MS-DIAL exports, run:
```powershell
python {SKILL_DIR}\scripts\build_feature_first_fresh_screening.py --mdmsp <analysis\msdial_current\out_POS\sample.mdmsp> --out-dir <analysis\feature_first_fresh_screening> --ppm 10 --fragment-tolerance-da 0.06 --neutral-loss-tolerance-da 0.25 --min-ms2-peaks 3
```
   - Required outputs are `feature_first_fresh_initial_screening_candidates.csv`, `feature_first_fresh_initial_screening_count_summary.csv`, and `feature_first_fresh_initial_screening_summary.json`.
   - The summary JSON must state `old_candidate_table_used_as_input=false`. If this field is missing or true, the open candidate universe is invalid as `reverse_fitted_or_candidate_first_screening`.
   - Report these count layers before any final table: `input_feature_spectra_total`, `features_with_min_ms2_peaks_screened`, `fresh_initial_screening_rows`, `target_mz_rows`, `target_mz_plus_expected_fragment_rows`, and `generic_class_only_rows`.
   - Treat `fresh_initial_screening_rows` as the high-recall screening pool only. It is expected to contain false positives and must not be called paper-ready. Treat `target_mz_plus_expected_fragment_rows` as a stronger screening subset, not as confirmed identifications.
   - A previous MGF/rule/manual candidate table is allowed only after this fresh feature-first pool exists, and only as a targeted back-search or curation-gap audit layer. Do not use an old candidate pool as the denominator for recall, strict coverage, or "found all" claims.
   - Use all MS2 spectra/features, all reproducible chromatographic features, diagnostic fragments/losses, public experimental MS/MS libraries, PubChem spectral index, local MS2 networking, and SIRIUS/MetFrag only when their summary/output files exist. If SIRIUS/MetFrag has no output, record the blocked state and do not cite it as evidence.
   - Do not use a fixed paper target list as the whole universe.
   - Do not let a rule library decide which peaks exist. The universe must come from raw data first, then be annotated.
   - If a manual, senior-student, supervisor, screenshot, or paper table exists, add it as a targeted audit layer that searches the raw data for every listed candidate before final evidence scoring.
   - If plant-specific literature targets exist, search them back against the raw feature universe by polarity, precursor/adduct, MS/MS diagnostic fragments, RT when comparable, and measured DAD only when a same-method DAD/PDA artifact exists. Report missing RT/DAD evidence as blocked context, not as an omitted column. Report the outcome as exact/synonym, family-unresolved, same-m/z conflict, raw-found-unannotated, or not found.
   - Select the relevant target seed table with:
```powershell
python {SKILL_DIR}\scripts\select_plant_literature_targets.py --route <analysis_route.json> --out <analysis\literature_targets\selected_plant_literature_targets.csv>
```
   - Search manual/literature targets back against the raw candidate universe with:
```powershell
python {SKILL_DIR}\scripts\target_backsearch_raw_features.py --targets <manual_or_literature_targets.csv> --features <raw_feature_universe_or_mgf_discovery_summary.csv> --out-dir <analysis\target_backsearch> --ppm 10 --mz-abs-tolerance 0.01 --rt-tolerance-min 0.35 --fragment-tolerance 0.05
```
   - Required target-backsearch calls are `target_found_raw_exact`, `target_same_family_unresolved`, `target_raw_found_diagnostic_ms2_name_unresolved`, `target_same_mz_name_conflict`, `target_found_rt_shift_review`, `target_ms1_ms2_without_diagnostic`, `target_ms1_only_no_diagnostic_ms2`, and `target_not_found`.
   - Treat `target_found_raw_exact`, `target_same_family_unresolved`, and `target_raw_found_diagnostic_ms2_name_unresolved` as recovered candidates that must enter Step 6. Treat conflict and RT-shift calls as high-priority review candidates, not as final paper rows.
6. Add evidence layers in order.
   - Start from the Step 5 open candidate universe. Do not add evidence to a manually cherry-picked table unless the full candidate universe and curation-gap audit also exist.
   - Run `scripts/build_candidate_evidence_matrix.py` to merge Step 5 candidates with public-library matches, SIRIUS/CANOPUS summaries, PubChem support, literature/manual target audits, MS2 network evidence, standards, PDA/DAD, PeakView/manual review, and Step 4 readiness.
   - After `strict_ms1_ms2_same_peak_pass` rows are available, refine those rows before any manuscript-main claim:
```powershell
python {SKILL_DIR}\scripts\refine_strict_same_peak_candidates.py --same-peak-audit <candidate_to_feature_ms1_ms2_same_peak_audit.csv> --out-dir <analysis\strict_same_peak_refined> --library-matches <public_library_feature_matches.csv> --sirius-formulas <formula_identifications.csv> --literature-target-audit <target_backsearch_audit.csv> --peak-evidence <feature_peak_evidence_audit.csv> --targeted-peak-evidence <targeted_peak_evidence\feature_peak_evidence_audit.csv> --ppm 10 --rt-tolerance-min 0.25 --fragment-tolerance-da 0.06
```
   - Required outputs are `strict_same_peak_70_refined_manuscript_readiness.csv`, `strict_same_peak_70_refined_count_summary.csv`, and `strict_same_peak_70_refined_summary.json`.
   - Promote a row to `manuscript_main_tentative_candidate` only when strict same-peak MS1/MS2, a specific compound name, diagnostic top-fragment support, strong public-library agreement, and usable peak review agree. Treat a high cosine library hit with a conflicting compound family/name as a blocker, not support.
   - Use MSI/Schymanski-style confidence language. With no authentic standard, do not write `confirmed`; use `tentatively identified`, `tentatively annotated`, `compound class / family`, or `unknown feature / formula candidate` according to the evidence matrix.
   - Same-method authentic standards / in-house RT-MS2 library.
   - Same-method RT anchors.
   - PeakView / SCIEX OS manual review for EIC peak shape, coelution, and MS1-MS2 alignment.
   - Automated mzML-derived EIC/XIC image review from `scripts/extract_eic_peak_images.py` when vendor screenshots are not supplied.
   - PDA/DAD lambda max and UV class review only when same-method PDA/DAD export, screenshot, or audit artifact exists; otherwise keep lambda max blank/`-` and record `no_pda_dad`.
   - Public experimental MS/MS library matches.
   - Diagnostic fragments and neutral losses.
   - Compound-class MS/MS and adduct rules from `references/compound_class_msms_rules.md`.
   - SIRIUS/CSI:FingerID/CANOPUS or MetFrag.
   - PubChem spectral-information index and exact CID.
   - Literature target and evidence layer for expected classes, diagnostic fragments, RT order, matrix occurrence, and UV/DAD support.
   - Local MS2 similarity network / class propagation.
   - Manual/reference table agreement only counts after raw data confirmation.
   - If exact isomers cannot be separated by standards, same-method RT anchors, diagnostic MS2, DAD/PDA, or PeakView, keep the conservative name at family/isomer level even when a public library or literature source suggests a specific isomer.
   - If Step 4 says `manuscript_main_allowed=false`, Step 6 can build a screening/review evidence matrix only; it must not mark rows as manuscript-main candidates.
7. Gate evidence.
   - Run `scripts/make_peak_evidence_audit.py` after PubChem/library/network annotation.
   - Run `scripts/audit_precursor_adduct_consistency.py` before the final latest-gates step whenever a candidate has a known formula, public-library formula, SIRIUS formula, PubChem formula, or a common known-name formula. Treat precursor/adduct/polarity consistency as a hard gate, not a note.
   - Run `scripts/audit_ms1_ms2_identity_consistency.py` after adduct auditing for flavonoids, phenolic glycosides, anthocyanins, and other classes with known diagnostic fragments. Treat missing class-specific aglycone fragments, MS1/MS2 formula conflicts, and name/formula-level conflicts as demotion triggers.
   - Output buckets: manuscript-main tentative, supplementary high-priority review, supplementary low-priority review, do-not-report.
   - Main table entries must pass the hard gate in `references/strict_execution_enforcement.md`: peak reality, MS1-MS2 linkage, precursor/adduct/polarity consistency, diagnostic MS2 or experimental library support, no fatal peak/coelution/isomer conflict, and moderate/strong route plausibility. Rows failing any condition must be demoted or moved to do-not-report.
   - Supplementary review is the correct home for unresolved isomers, weak library coverage, single-diagnostic-fragment features, and uncertain tissue-specific chemistry.
   - If the gate removes or contradicts most of a drafted main table, mark the drafted table invalid and rebuild from the raw feature universe instead of reporting a reduced count as if it were a final result.
8. Build a candidate-count ladder and curation-gap audit before making any paper-style table.
   - Report counts at every layer: raw MS2 features, rule candidates, public-library matched features, plant-plausible library-supported features, supplementary/review candidates, manuscript-main tentative rows, and non-redundant annotation groups.
   - Never answer "how many can go in the paper" from only the most conservative table. Give both peak-level and non-redundant counts, and state which threshold is being used.
   - Create a curation-gap table from `templates/curation_gap_audit_template.csv` listing every plant-plausible/library-supported or high-priority-review feature that was not placed in the formatted paper table, with `excluded_reason`, `rescue_condition`, and `suggested_destination`.
   - If a human/manual result has a larger count than the formatted table, first check whether the missing rows are in the curation-gap table before saying the raw analysis missed them.
9. Normalize names and audit against references when a prior manual/paper table exists.
   - Run `scripts/compare_reference_identifications.py` to classify exact/synonym matches, family-level matches, same-m/z name conflicts, and not-found rows.
   - Treat the reference table as a gap-audit surface, not as ground truth.
   - Report both strict and broad match rates, and list missing, conflict, and family-unresolved rows explicitly.
10. Produce deliverables.
   - Raw QA summary.
   - All peak-level candidates.
   - Manuscript-main tentative table.
   - Supplementary/review table.
   - Do-not-report table.
   - Candidate-count ladder and curation-gap table.
   - Evidence audit workbook.
   - Structure images for rows with exact PubChem CID.
   - Method limitations report.

11. Build the final paper-style table.
   - Use a compact manuscript table with sections like `Manuscript-main tentative candidates` and `Supplementary / high-priority review candidates`.
   - Default columns: `Peak`, `RT (min)`, `Chemical formula`, `MW`, `Exact mass (m/z)`, `MS (m/z)`, `MS2 (m/z)`, `Error (ppm)`, `Tentative identification`, `lambda max (nm)`, `Reference`.
   - Keep `lambda max (nm)` as `-` unless the same dataset/method has measured PDA/DAD evidence.
   - Use `Reference` to summarize support source strings such as `This study; library; SIRIUS`, `This study; library`, or `This study; library; manual review`.
   - Write a footnote that states identifications are tentative without authentic standards, SIRIUS/CSI:FingerID/CANOPUS are supporting only, repeated tentative names are preserved as separate peak-level rows, exact isomer/sugar linkage/position remain unresolved without RT standards, and no measured lambda max is available unless same-method PDA/DAD exists.
   - If a feature has same-feature multiple candidate names, write the conservative family/isomer wording rather than a single exact name.
   - Put public-library-only or same-m/z conflict rows into the supplementary section, not the manuscript-main section, unless independent chromatographic evidence resolves them.
   - The workflow gate manifest must not pass final reporting from a review table alone. Final manuscript-style reporting requires separate main/manuscript-main, supplementary/review, and do-not-report outputs.

## Non-Negotiable Reporting Rules

- Before implementing a new parser, matcher, cleaner, network, or scoring algorithm, check mature MS tooling in `references/computational_ms_tooling.md` and use proven APIs or design patterns when they fit the local data.
- Never claim Level 1 without same-method authentic standards matching RT, precursor m/z, and MS/MS.
- Never fill lambda max without PDA/DAD or UV data.
- Never report absolute quantification without complete standard curves and sample-preparation metadata.
- Never imply SIRIUS/CSI/CANOPUS validation unless the run completed with a valid login/subscription and written output summaries.
- Never treat PubChem CID, structure, formula, synonym, or exact mass alone as MS/MS confirmation. Treat PubChem MS/MS as experimental public-library support only when an exported PubChem spectral section contains spectrum metadata, polarity/adduct or ion mode context when declared, matched fragments, shared-fragment count, and a written row-level similarity or fragment-overlap result.
- Never promote a public-library compound name when the observed precursor m/z does not match any allowed adduct for the dataset polarity. In NEG data, a flavonoid glycoside name must match a negative adduct such as `[M-H]-`; POS adducts such as `[M+H]+` or `[M+Na]+` are conflicts unless the raw run is proven POS/mixed-polarity.
- Never let a library name override formula evidence. If SIRIUS/PubChem/library formula or a known compound formula contradicts the precursor/adduct/polarity check, demote the row to review or do-not-report until PeakView, standards, or a corrected adduct assignment resolves it.
- Never promote a named flavonoid/flavonoid-glycoside row unless MS2 contains the expected aglycone/class fragment for that MS1 assignment, or the row is explicitly downgraded to a broader class-level annotation. Example checks: a quercetin glycoside in POS requires a quercetin-like `m/z 303`; an isorhamnetin glycoside in POS requires `m/z 317`.
- Never keep a specific name when the name and formula level disagree. If the name says `hexoside` but the precursor/formula is a disaccharide/rutinoside level, change the conservative name or demote to review.
- Never merge repeated tentative names across different RT/feature IDs unless the user explicitly asks for a compound-level summary.
- Never deduplicate by tentative compound name alone. First protect chromatographic features and possible isomers; only merge records proven to be the same chromatographic event.
- Never present a curated manuscript-main table as the total number of reportable candidates. Always state whether the number is `raw_feature`, `peak_level_candidate`, `manuscript_main`, `supplementary_review`, or `non_redundant_annotation`.

## Evidence Levels

- `confirmed`: standards available, same method RT + m/z + MS/MS match.
- `strong tentative`: precursor ppm + diagnostic MS2 + strong experimental library or same-method RT anchor.
- `tentative`: precursor ppm + diagnostic MS2, but isomer/RT/library uncertainty remains.
- `class`: MS2 class fragments or molecular family only.
- `unknown feature`: accurate mass/MS2 feature without reliable name.
- `do not report`: weak mass, weak fragments, implausible library hit, contaminant/background evidence, or no MS2.
- If a dataset is from a tissue or chemistry space outside the default fruit/leaf rule packages, downgrade uncertain rows more aggressively until a tissue-specific rule set is added.

## Name Normalization and Reference Comparison

Always separate chemical discovery from name wording. Before comparing against a supervisor table, paper table, or previous output, normalize names with `scripts/annotation_name_utils.py` and compare at three layers:

1. `exact_or_synonym`: names are the same after normalization, such as `caffeoylglucose` vs `Caffeoyl-glucose`, or `rutin` vs `quercetin rutinoside`.
2. `family_unresolved`: raw evidence supports the same family, but exact isomer, sugar linkage, or position remains unresolved, such as `Quercetin hexoside` vs `quercetin 3-O-glucoside`.
3. `same_mz_different_name`: precursor m/z matches but MS2/name interpretation conflicts; require fragment, RT, DAD/PDA, SIRIUS, PeakView, or standard evidence before choosing one.

Use this command when reference/manual results are supplied:

```powershell
python {SKILL_DIR}\scripts\compare_reference_identifications.py --reference <manual_or_paper_tables.xlsx> --main-table <latest_main.csv> --supplementary-table <latest_supplementary.csv> --all-table <latest_all.csv> --out-dir <analysis\comparison_with_reference>
```

Report comparison accuracy in both strict and broad forms:
- strict: exact/synonym matches only
- broad: exact/synonym + family-level unresolved matches
- conflict: same m/z but different name
- missing: not found by name/family/mz

For final tables, include these fields in every output. If a field has no evidence, fill it with `-`, `not_available`, or the exact blocked state:
- `Conservative identification`: the strongest name that the raw evidence safely supports.
- `Possible exact annotation`: a more specific name suggested by literature/reference/library, left tentative until RT/DAD/standard/SIRIUS/PeakView support exists.
- `Name resolution status`: exact, synonym, family unresolved, or same-m/z conflict.

## Full Candidate Universe and Targeted Reference Audit

Non-negotiable rule: every analysis must separate feature discovery from candidate naming.

Required candidate universe layers:

1. `raw_feature_universe`: all chromatographic MS1/MS2 features from vendor export, MS-DIAL/MZmine, mzML feature extraction, or MGF clustering when only MGF is available.
2. `rule_annotation_layer`: diagnostic fragment and neutral-loss candidates assigned after the raw features exist.
3. `public_library_layer`: public experimental MS/MS matches against available local libraries, with precursor error, cosine/score, shared fragments, polarity/adduct, accession, and source database preserved.
4. `reference_target_layer`: every manual, paper, teacher, supervisor, or old Excel candidate searched back against the raw data by RT, precursor m/z, polarity, and MS2 fragments.
5. `literature_target_layer`: user-provided papers, PDFs, DOI lists, supervisor notes, or species/matrix papers converted into searchable expected compounds, diagnostic fragments, adducts, RT-order clues, and matrix occurrence evidence.
6. `external_prediction_layer`: SIRIUS/CSI/CANOPUS/MetFrag/PubChem/Q1 literature support, if written output exists.

Never use `rule_annotation_layer` alone as the candidate universe. This caused false negatives when a real raw MS2 feature was not covered by the current rule library.

Required count and curation outputs:

- `candidate_count_ladder`: counts for raw features, rule candidates, public-library matched features, plant-plausible features, review candidates, manuscript-main tentative rows, formatted-table rows, and non-redundant annotation groups.
- `curation_gap_audit`: every credible candidate left out of the formatted table, with `feature_id`, RT, precursor m/z, best conservative name, evidence score fields, excluded reason, and what evidence would rescue it.
- `human_count_reconciliation`: if a supervisor, teacher, senior student, paper, or manual table reports a different count, compare it against the ladder and gap audit before concluding that either side is wrong.
- `paper_count_statement`: one sentence that explicitly says whether the reported number is peak-level or de-duplicated compound/family-level.

When a user asks for the manuscript-eligible count, answer in layers:

1. strongest manuscript-main tentative rows;
2. manuscript-main plus high-priority supplementary rows;
3. all plant-plausible/library-supported rows requiring manual PeakView/blank/QC review;
4. non-redundant annotation groups after synonym/family normalization.

Do not collapse these into one number unless the user specifies the threshold.

After a formatted table is drafted, run the count/gap audit:

```powershell
python {SKILL_DIR}\scripts\build_candidate_count_ladder.py --formatted-table <formatted_or_main_table.csv> --plant-plausible <plant_plausible_library_supported.csv> --review-table <supplementary_or_review.csv> --raw-features <raw_feature_universe.csv> --rule-candidates <rule_candidates.csv> --library-matches <public_library_matches.csv> --out-dir <analysis\count_ladder>
```

If a source table does not exist, omit that argument and still produce the ladder from available layers.

When a manual or prior result table is supplied, produce these reference-audit outputs:

- `reference_exact_or_synonym`: manual name and automated conservative name agree after synonym normalization.
- `reference_family_unresolved`: raw evidence supports the same family but not the exact isomer, sugar position, linkage, or stereochemistry.
- `reference_same_mz_different_name`: precursor m/z/RT overlap but annotation interpretation conflicts.
- `reference_found_raw_unannotated`: raw feature exists at the manual RT/mz but current rules/libraries did not name it.
- `reference_not_found`: no raw MS2 feature within the declared RT/mz tolerance.
- `auto_extra_library_supported`: automated candidate has library/raw support but is absent from the manual table.

Default targeted audit tolerances, unless method-specific tolerances are known:

- RT: use +/-0.15 min for candidate finding by default. Replace it only when a method-specific alignment tolerance is documented in the run metadata, standards, QC alignment, or validated software method; record the selected tolerance in the audit output.
- Accurate mass: <=10 ppm for raw rule matching; <=15 ppm for public library screening; <=5 ppm for strict manuscript-main mass support unless a documented rescue artifact exists.
- MS2: require diagnostic fragments, neutral losses, or library/shared-fragment support; precursor-only matches remain review-only.

Final reports must show at least:

- manual/reference total rows and unique names;
- strict match count;
- broad/family match count;
- same-mz conflicts;
- raw-found-but-unannotated rows;
- not-found rows;
- automated extra candidates with evidence.
- formatted-table rows versus credible excluded candidates, with the reason for every exclusion.

## Tissue and Matrix Adaptation

Before annotation, choose a tissue/matrix mode and document it in the analysis summary.

### Fruit Mode

Default for berries and fruit pulps/peels. Screen and score:

- organic acids and sugar acids;
- phenolic acids and phenolic-acid glycosides;
- flavonols/flavones/flavanonols and glycosides;
- flavanols/procyanidins;
- anthocyanins in positive mode;
- common fruit stilbenes, ellagitannins, and hydroxycinnamate derivatives when fragments support them.

### Leaf Mode

Use only after adding leaf-specific review. In addition to fruit-mode classes, screen and flag:

- chlorophylls, pheophytins, chlorophyll catabolites, and porphyrin-like ions;
- galactolipids, phospholipids, sphingolipids, wax/cuticle-related compounds, and fatty-acid fragments;
- terpenoids, alkaloids, glucosinolates, or species-specific secondary metabolites when botanically plausible;
- plant hormones and hormone conjugates when relevant;
- pesticide, plasticizer, detergent, solvent, and background contaminants.

Leaf-mode outputs must include a matrix-interference note. Without blanks/QC and peak-shape review, lipid/chlorophyll-rich calls must be supplementary or contaminant-review, not manuscript-main.

### Other Plant Tissues

For roots, flowers, seeds, stems, or processed products:

- declare the tissue/matrix;
- list expected dominant chemical families before annotation;
- add or select a rule package for that tissue;
- keep unsupported exact names in supplementary review;
- report expected false negatives if no tissue-specific rules or libraries exist.

## Tool Routes

### Toolchain Preflight

At the start of a new analysis, run the toolchain preflight so the report records which evidence layers are actually usable on the active machine. This prevents accidental claims that SIRIUS, MZmine, MS-DIAL, PeakView, Spec2Vec, or MS2DeepScore were used when only the software package was installed.

```powershell
{PYTHON} {SKILL_DIR}\scripts\preflight_analysis_toolchain.py --tools-dir {TOOLS_DIR} --out-dir <analysis\toolchain_preflight>
```

Interpretation rules:
- `conversion_and_raw_qa=yes`: ProteoWizard tools are available for WIFF conversion and raw QA.
- `structured_mzml_audit=yes`: use `pymzML` or `pyOpenMS` in conversion audit instead of relying only on XML fallback parsing.
- `public_library_matchms=yes`: use `matchms` backend for public-library matching and MS2 networking unless a reproducible compatibility problem occurs.
- `ml_similarity_packages_present=yes` means Spec2Vec/MS2DeepScore packages are installed; it does not mean ML scores are available. Cite ML scoring only after a trained Spec2Vec Word2Vec model or MS2DeepScore Siamese model file is supplied and the score output artifact exists.
- `mzmine_available=yes` or `msdial_available=yes` means the executable is present; do not treat it as cross-validation until a real batch/project or exported feature table has been produced and audited.
- `sirius_validation_available_now=yes` is required before using SIRIUS/CSI/CANOPUS as evidence.
- `peakview_manual_review_available=no` does not block analysis, but it blocks PeakView-based promotion unless vendor exports or screenshots are supplied.

### ProteoWizard / WIFF

Use Windows ProteoWizard for SCIEX WIFF. Linux native ProteoWizard cannot convert vendor WIFF.

Default conversion is dual-route: mzML preserves MS1/MS2 chromatographic context for feature extraction, while MS2-only MGF supports public-library matching, SIRIUS, and fast diagnostic-fragment mining. Keep conversion logs and a manifest for reproducibility.

```powershell
.\tools\msdir.exe .\sample.wiff
.\tools\msaccess.exe .\sample.wiff -o .\analysis\msaccess -x "run_summary delimiter=tab"
python {SKILL_DIR}\scripts\convert_raw_dual_route.py --raw .\sample.wiff --out-dir .\analysis\sample --tools-dir .\tools
python {SKILL_DIR}\scripts\audit_dual_conversion.py --mzml .\analysis\sample\mzml\sample.mzML --mgf .\analysis\sample\mgf\sample_ms2.mgf --out-dir .\analysis\sample\conversion_audit --structured-backend auto --log-dir .\analysis\sample\conversion_logs
```

Expected outputs:
- `analysis\sample\mzml\sample.mzML`: primary input for MS-DIAL/MZmine feature extraction, RT/peak-shape review, isotope/adduct grouping, and later blank/QC audits.
- `analysis\sample\mgf\sample_ms2.mgf`: secondary input for MS2 library matching, SIRIUS/MetFrag, and diagnostic-fragment discovery.
- `analysis\sample\conversion_logs\*.log` and `conversion_manifest.json`: reproducibility records.
- `analysis\sample\conversion_audit\dual_conversion_audit.json`: post-conversion integrity check.
- `analysis\sample\conversion_audit\mzml_tic_bpc_points.csv`: TIC/base-peak points for quick chromatographic QA.

Avoid aggressive intensity or noise filters during conversion unless there is a documented reason. Do peak filtering, blank subtraction, QC CV filtering, and manual EIC review after feature extraction so weak but real diagnostic fragments are not removed too early.

Interpret the conversion audit before downstream analysis:
- `ok`: continue with mzML feature extraction and MGF MS2 matching.
- `warning`: continue only with the warning stated in limitations; manually inspect TIC/BPC or logs when main-table calls depend on weak features.
- `fail`: do not use the conversion for final reporting until the raw file, `.wiff.scan` companion, ProteoWizard route, or output paths are fixed.

Raw QA grades:
- `raw_qa_pass`: mzML/MGF conversion is internally consistent enough for feature extraction and MS2 screening.
- `raw_qa_warning`: conversion is readable, but limitations must be reported.
- `raw_qa_warning_review_only`: data can support exploratory or supplementary review, but affected rows need chromatographic/manual review before manuscript-main use.
- `raw_qa_fail`: stop final qualitative reporting from this conversion and fix conversion/raw-file integrity first.

Hard review triggers:
- `mzml_ms2_missing_precursor_mz_many`: MS2 spectra cannot be reliably linked to precursor ions.
- `mgf_missing_pepmass_many` or `mgf_invalid_pepmass_present`: MGF spectra cannot support precursor-based library matching.
- `mgf_pepmass_not_linked_to_mzml_precursors`: MGF precursor masses do not agree with mzML MS2 precursor metadata, so MS1/MS2 identity linkage is not trustworthy.
- `mgf_mzml_ms2_count_mismatch`: MGF export is not proven complete; inspect conversion logs and export settings.
- `mgf_low_fragment_quality_many` or `mgf_empty_spectra_many`: MS2 evidence is too weak for strong candidate promotion without other support.
- `conversion_logs_contain_errors`: treat conversion as failed until the log issue is understood.

### MS-DIAL

Use MS-DIAL on the mzML output when it writes usable `.mdpeak`/feature outputs. If it times out without usable output, record the failure and switch to MGF fallback.

### MZmine

Use MZmine on the mzML output only with a real, validated batch XML. A placeholder XML is not cross-validation. If MZmine is installed but no valid batch has been supplied, report `MZmine installed but cross-validation not run`.

### Feature Table QC / Blank Filtering

When MS-DIAL, MZmine, vendor software, or another tool provides a feature table, treat it as stronger than MGF fallback only after QC audit:

```powershell
python {SKILL_DIR}\scripts\audit_feature_table_qc.py --feature-table <feature_table.csv> --metadata {SKILL_DIR}\templates\qual_metadata_template.csv --out-dir <analysis\feature_table_qc>
```

Required checks:
- map sample, blank, and QC columns from metadata
- flag high blank/background features using sample mean / blank mean
- flag unstable features using QC CV
- flag sparse features using sample missing rate
- keep a feature-level audit table before using peak area, aligned RT, isotope/adduct grouping, or reproducibility evidence
- for borderline manuscript-main peaks, fill `templates/peak_shape_review_template.csv` with EIC/peak-shape review: baseline, shoulder/split peak, coelution, saturation, blank peak, and QC RT stability

If no blank or QC exists, record `no_blank` or `no_qc_or_replicates` and do not claim background-clean or reproducibility-filtered results.

### Duplicate Peak Consolidation / Isomer Protection

Run duplicate review after feature extraction, candidate annotation, and adduct/isotope grouping, but before manuscript-main table export. Use `templates/duplicate_peak_review_template.csv` when the automated output contains repeated names, repeated precursor masses, repeated library hits, or multiple features assigned to the same tentative compound.

For user-facing counts, always report both:
- `peak_level_count`: keeps separate RT/features because they may be isomers, adducts, in-source products, or coeluting features.
- `non_redundant_annotation_count`: collapses exact/synonym/family-unresolved names only after name normalization and with an explicit loss-of-resolution warning.

If the peak-level count and non-redundant count differ strongly, explain that the difference is expected in LC-MS/MS and must not be treated as a mistake without standards/RT anchors/PeakView evidence.

```powershell
python {SKILL_DIR}\scripts\review_duplicate_peaks.py --input <latest_candidates.csv> --out <latest_candidates_duplicate_reviewed.csv> --rt-same-min 0.03 --rt-isomer-min 0.10 --ppm 10 --ms2-same 0.85
```

Expected outputs:
- `<latest_candidates_duplicate_reviewed.csv>`: original rows plus duplicate/isomer grouping columns.
- `<latest_candidates_duplicate_reviewed_review.csv>`: only rows needing duplicate/isomer review.
- `<latest_candidates_duplicate_reviewed_summary.json>`: counts by duplicate status and reporting decision.

Core rule: preserve feature-level evidence first. Deduplication is allowed only for duplicate records that describe the same chromatographic event, not for separate peaks with the same tentative name.

Required output fields for any deduplicated or grouped rows:
- `feature_id`: original feature or spectrum identifier.
- `canonical_feature_id`: representative feature retained for reporting when a true duplicate is merged.
- `compound_group_id`: group for adducts, isotopes, in-source fragments, and repeated annotations assigned to one putative compound group.
- `isomer_group_id`: group for same-name or same-formula features that may be chromatographic isomers.
- `duplicate_status`: one of `unique`, `same_peak_duplicate`, `adduct_or_isotope_grouped`, `possible_isomer_keep_separate`, `possible_duplicate_needs_review`, or `do_not_merge`.
- `merge_reason`: exact reason for merging or keeping separate.
- `rt_delta_min`, `mz_error_ppm`, and `ms2_similarity`: quantitative support for the decision.
- `reporting_decision`: one of `report_canonical_only`, `report_separate_isomers`, `supplementary_review`, or `internal_only`.

Merge only when all available evidence supports the same chromatographic event:
- RT nearly identical within the method/alignment tolerance.
- Precursor m/z matches within the chosen ppm threshold.
- MS2 spectra are highly similar or one row is an obvious lower-quality duplicate of the same MS2 event.
- Sample group, polarity, and acquisition context are compatible.
- There is no resolved chromatographic valley or separate peak apex supporting two features.

Do not merge when isomer evidence remains plausible:
- Same tentative name but clearly different RT.
- Same precursor/formula and similar MS2, but separated chromatographic peaks.
- Same compound family where positional/stereochemical isomers are common, such as caffeoylquinic acids, flavonoid glycosides, anthocyanin glycosides, ellagitannin/gallotannin isomers, or acylated sugar derivatives.
- RT or MS2 evidence is missing or weak. Mark as `possible_duplicate_needs_review` rather than merging.

For adducts, isotopes, and in-source fragments:
- Keep the original feature rows in the evidence workbook.
- Assign the rows to the same `compound_group_id`.
- Choose a canonical reporting feature based on clean peak shape, strongest MS2, expected adduct, and lower blank/background signal.
- Report the canonical feature in the manuscript table when appropriate, and keep linked features in supplementary/evidence tables.

For repeated public-library or PubChem hits:
- Collapse repeated candidate names within the same `feature_id` only when they refer to the same structure/CID or exact synonym.
- Do not collapse different candidate structures with the same molecular formula into one exact compound call.
- If only family-level evidence is available, report an unresolved group name such as `caffeoylquinic acid isomer` and retain separate RT rows.

### External Evidence Merge and Name Refinement

After open discovery and before final tables, merge every external evidence layer that exists. This narrows the gap between a conservative automated table and a human manuscript table.

```powershell
python {SKILL_DIR}\scripts\merge_external_evidence_and_refine.py --candidates <latest_candidates.csv> --out <candidates_external_refined.csv> --dad-pda <filled_dad_pda_evidence.csv> --standards <filled_standard_runs.csv> --peakview <filled_peakview_manual_review.csv> --sirius-summary <sirius_summary.csv>
```

These support inputs are optional for exploratory screening, but they are required for the claims they support. Missing inputs must stay visible as limitations:
- `templates\dad_pda_evidence_template.csv`: same-method PDA/DAD lambda max, UV class support, and screenshots/exports.
- `templates\standard_runs_template.csv`: authentic standards with same-method RT, precursor m/z, and MS2 fragments.
- `templates\peakview_manual_review_template.csv`: EIC shape, coelution, blank signal, and MS1-MS2 alignment.
- `templates\sirius_summary_template.csv`: SIRIUS formula, CSI:FingerID structure, and CANOPUS/NPC class summaries.

Use refined names conservatively:
- Anthocyanins: infer aglycone and sugar class from positive-ion precursor and aglycone fragment; require DAD/RT/standard evidence before exact positional naming.
- Flavonol/flavone/flavanonol glycosides: infer aglycone and neutral loss such as hexose, rhamnose, pentose, glucuronide, rutinoside, acetylhexose, or malonylglucose; keep positions unresolved without RT anchors.
- Preserve both `Conservative identification` and `Possible exact annotation` so the manuscript table does not overclaim while the review table still shows candidate exact names.
- Promote high-priority review candidates to manuscript-main tentative only when multiple independent supports agree, such as clean PeakView plus DAD class support plus SIRIUS/CANOPUS or strong public MS/MS library plus diagnostic fragments.
- Upgrade to `confirmed_level_1` only with authentic standards.

This step can increase the main-table count compared with an MGF-only run only through merged evidence artifacts; it must not invent missing DAD, standards, PeakView, or SIRIUS evidence.

### PeakView / SCIEX OS Manual Review

Use PeakView or SCIEX OS as a manual evidence layer after automated candidate discovery, especially for manuscript-main candidates and borderline supplementary candidates. PeakView is not a replacement for the open-discovery workflow; it is used to confirm whether the raw chromatographic and spectral evidence is clean enough to report.

Default operator rule: first use automated mzML-derived EIC/XIC extraction when mzML and feature/candidate rows are available. Run `scripts\extract_eic_peak_images.py` to create PNG traces and `eic_peak_image_audit.csv` before asking the user for screenshots. Use PeakView/SCIEX OS GUI review only when the software is installed, licensed, reachable, and a reliable desktop-automation route is available. Ask the user only for actions Codex cannot perform safely, such as license login, choosing an unknown project profile, resolving a modal dialog, or supplying screenshots/exports when GUI automation is blocked.

Computer-use escalation rule: when PeakView/vendor evidence is required and fast no-GUI routes do not write candidate-level XIC exports, the workflow must not stop at explanation. It must attempt a desktop GUI route on the user's computer before marking PeakView as blocked, unless Windows automation is unavailable or unsafe. The GUI attempt must be recorded with the selected application, raw file, target candidate list, expected export folders, screenshots or text exports produced, validation command, validation status, and exact blocking reason. A GUI attempt counts as evidence only when candidate-level XIC/MS1/MS2 export files or screenshots are written and validated. If the GUI route only opens the raw file or exports TIC, record `usable_partial_tic_only_candidate_xic_blocked`, then use targeted mzML EIC as surrogate evidence and keep PeakView/vendor status separate.

Fast vendor-review route selection:
- Before using slow GUI clicking, check for official or scriptable routes and record the decision in the tool ledger.
- First priority: SCIEX OS Processing API or Data API when installed/licensed, because SCIEX documents APIs for processing/reading acquired data and extracting raw UV/MS data, metadata, sample metadata, and result-file details.
- Second priority: PeakView XIC Manager add-in when present in the PeakView installation or Start menu. SCIEX release notes describe XIC Manager as a PeakView add-in for large compound lists, automatic XIC calculation, and peak-finding operations.
- Third priority: open-data targeted EIC from mzML using `extract_eic_peak_images.py`, or external SIC/XIC tools such as MASIC when they can read the converted data and write peak statistics.
- Fourth priority: GUI PeakView/SCIEX OS/Analyst automation with screenshots and text exports.
- Experimental direct-WIFF readers from GitHub, such as Python WIFF readers, must be treated as exploratory until they write validated TIC/XIC/MS1/MS2 exports that match mzML or vendor exports. Do not replace validated mzML/PeakView evidence with an unvalidated reader.
- If none of the faster routes produce an artifact, write `peakview_fast_route_blocked` with the route tried, source, command/API, and blocking reason, then fall back to targeted mzML EIC plus conservative review.
- Check local fast-route clues before GUI automation: XIC Manager manuals/add-ins, Analyst scripts, PeakView/SCIEX DLLs, SCIEX APIs, MZmine WIFF2 files, and available converter executables under `{TOOLS_DIR}` or configured vendor-software paths. A local DLL, executable, manual, or API class is availability evidence only; it becomes vendor evidence only after a non-empty TIC/XIC/MS1/MS2 export is written and validated.

Use the fast-route wrapper before slow GUI review:

```powershell
{PYTHON} {SKILL_DIR}\scripts\run_peakview_fast_route_review.py --raw-wiff <sample.wiff> --mzml <sample.mzML> --candidates <candidate_table.csv> --out-dir <analysis\peakview_fast_route_review> --tools-dir {TOOLS_DIR} --python-exe {PYTHON}
```

Required outputs are `peakview_fast_route_manifest.json`, `sciex_peakview_reflection_probe.txt`, `vendor_manual_probe\xic_manager_manual_probe.json`, `mzmine_wiff2_capability_probe\mzmine_wiff2_api_capabilities.json`, `mzmine_sciex_wiff2_service_probe\mzmine_sciex_wiff2_service_probe.json`, `sciex_ms_data_converter_probe\sciex_ms_data_converter_probe.json`, `analyst_com_vendor_probe\analyst_com_vendor_probe.json`, `targeted_mzml_eic\eic_peak_image_audit.csv`, `targeted_mzml_eic\eic_peak_image_summary.json`, and `targeted_peak_evidence\feature_peak_evidence_audit.csv`. If `peakview_fast_route_manifest.json` reports `complete_targeted_mzml_eic_fallback`, the candidate-level no-GUI mzML peak-review layer is landed, not PeakView/vendor completion. If it reports `usable_partial_tic_only_candidate_xic_blocked`, Analyst COM opened the active WIFF and wrote a validated TIC export, but candidate-level vendor XIC did not land; count this as raw-open/vendor availability only, not PeakView candidate evidence. If it reports `available_probe_only_no_validated_export`, vendor fast-route components were found but did not write validated no-GUI PeakView/SCIEX exports. If it reports `blocked_method_or_license`, the vendor route is blocked and the blocking artifact must be named. Keep vendor PeakView status partial/blocked unless `vendor_xic_export_required_for_vendor_complete` or an equivalent candidate-level vendor XIC/MS1/MS2 export exists, is non-empty, and is validated.

When the user chooses the GUI automation route, prepare the candidate-level PeakView review package before opening PeakView:

```powershell
python {SKILL_DIR}\scripts\prepare_peakview_gui_xic_review_package.py --raw-wiff <sample.wiff> --candidates <candidate_or_final_master_table.csv> --out-dir <analysis\peakview_gui_xic_review> --max-candidates <0_for_all_or_targeted_number> --mass-width-da 0.04
```

Required outputs are `peakview_gui_xic_targets.csv`, `peakview_current_status.csv`, and `peakview_gui_xic_review_manifest.json`. `peakview_current_status.csv` must remain `blocked_peakview_candidate_xic_missing` until candidate-level XIC text exports and screenshots exist for the target rows. After PeakView GUI exports are written into the expected `exports` and `screenshots` folders, rerun the package script and then run `validate_peakview_vendor_exports.py` on the exported TIC/XIC/screenshot files. Do not describe the GUI route as used unless these artifacts are present and merged.

Before implementing GUI clicks, run the PeakView GUI automation probe:

```powershell
python {SKILL_DIR}\scripts\probe_peakview_gui_automation.py --peakview-exe <peakview_exe> --raw-wiff <sample.wiff> --raw-scan <sample.wiff.scan_if_not_next_to_wiff> --out-dir <analysis\peakview_gui_automation_probe> --copy-raw-to-ascii-workdir
```

Required output is `peakview_gui_automation_probe.json`. For SCIEX WIFF, the probe manifest must show `scan_pair.scan_pair_status=scan_pair_copied` before any candidate XIC attempt that uses a copied ASCII work directory. If the `.wiff.scan` file is not next to the WIFF, pass it explicitly with `--raw-scan`; do not rely on TIC opening as proof that XIC can read the raw stream. If the manifest reports `missing_scan_for_peakview_xic`, stop the PeakView GUI route until the matching `.wiff.scan` is supplied or located. If it reports `complete_peakview_gui_window_probe`, use the captured controls/screenshots to implement deterministic export actions. If it reports `blocked_peakview_window_not_found`, `blocked_pywinauto_import_failed`, or another blocked state, keep PeakView GUI automation blocked and do not count the GUI route as evidence. Store machine-specific GUI probe failures in the probe manifest, not in this reusable skill file.

If computer-control tooling is available in the active Codex session, the GUI route must include a real Windows-app attempt after `complete_peakview_gui_window_probe` or after PeakView is confirmed installed. The attempt must open the active WIFF, load one small targeted candidate subset first, export/print one validated candidate XIC artifact, and only then scale to the remaining required candidates. If the one-candidate validation fails, stop the GUI route and record `blocked_peakview_candidate_xic_gui_validation_failed`; do not waste time pretending a full batch will work. If it succeeds, batch the remaining targets and validate coverage against `peakview_gui_xic_targets.csv`.

For feature-detector cross-validation, compare MS-DIAL and MZmine/vendor feature tables before final promotion:

```powershell
python {SKILL_DIR}\scripts\cross_validate_feature_tables.py --primary <msdial_feature_table.csv> --secondary <mzmine_or_vendor_feature_table.csv> --primary-label MSDIAL --secondary-label MZmine --out-dir <analysis\feature_cross_validation> --ppm 10 --rt-tolerance-min 0.10
```

Required outputs are `feature_cross_validation_matrix.csv` and `feature_cross_validation_summary.json`. Rows marked `cross_validated_mz_rt` are stronger feature evidence. Rows marked `primary_only_review` or `secondary_only_review` are recall/review candidates and must not be promoted solely because one tool found them. The method-completeness audit must count this route only after both cross-validation artifacts exist.

SCIEX/MZmine no-GUI vendor route rule:
- Official SCIEX MS Data Converter 2.0 route: when installed, use `SciexMSDataConverter.exe <input> --output:<output.mzML> --sample:1 --centroid --mzMLIndexed` to convert the active SCIEX `wiff`/`wiff2` data to mzML and record the exact command, log, and output mzML. This is a conversion route, not a candidate-level PeakView XIC review route. It counts as `complete_conversion_artifact_written` only when `sciex_ms_data_converter_probe.json` records a non-empty mzML written for the active raw file. If the converter executable is found but no mzML is written, set `blocked_missing_artifact` and keep the blocking log path.
- `mzmine_wiff2_api_capabilities.json` can prove only that MZmine contains WIFF2 gRPC classes such as `GetScanXicRequest`, `GetMrmXicRequest`, `GetExperimentTicRequest`, and `DataProviderGrpc`.
- `mzmine_sciex_wiff2_service_probe.json` is required to prove whether the service starts on the workstation.
- If the service log contains `The provided license file does not exist` or `_mzmine.license` is missing, set `vendor_route_status=blocked_method_or_license`.
- Do not write `SCIEX API used`, `MZmine WIFF2 vendor route used`, or `PeakView fast route complete` unless `vendor_xic_export.csv` or an equivalent candidate-level vendor TIC/XIC export exists, is non-empty, and is merged into the evidence chain.
- If XIC Manager manual extraction reports `complete_manual_extracted_no_cli_batch_route_found`, treat XIC Manager as a GUI/add-in route only. Do not call it no-GUI automation.
- `sciex_ms_data_converter_probe.json` must record whether SCIEX MS Data Converter is installed in common paths and under `<tools_dir>\sciex_ms_data_converter`. If it is missing, set the converter route to `blocked_missing_artifact`. If it is found but the active raw file is missing, set `usable_partial_converter_found_no_raw_input`. If it is found and the active raw file is supplied, the wrapper must run conversion; do not leave it as probe-only. If conversion fails to write mzML, set `blocked_missing_artifact`.

Vendor-software evidence rule: installed software is availability, not evidence. Do not write `PeakView used`, `Analyst reviewed`, or promote a row because an executable or COM object exists. Vendor review counts only when one of these auditable artifacts exists and is merged into the evidence chain:
- exported EIC/XIC, MS1, MS2, peak-list, formula/library, or report files from PeakView/SCIEX OS/Analyst;
- screenshots that show EIC, precursor MS1, and MS2 at the same RT window;
- a filled `peakview_manual_review_template.csv` with export/screenshot paths and conservative decisions.

Analyst/PeakView COM note: COM or API routes count as attempted routes only until they write validated candidate-level TIC/XIC/MS1/MS2 export files. A successful TIC export proves raw opening/global chromatogram access only. Direct COM candidate review is complete only when `analyst_com_vendor_probe.json` reports `complete_candidate_xic_export` and the exported candidate XIC is validated. If open/export hangs, fails, or produces no candidate-level files, record `peakview_raw_open_failed`, `peakview_gui_unstable`, or `vendor_export_missing` and fall back to mzML-derived EIC surrogate evidence conservatively.

Required PeakView GUI export artifacts for a reviewed candidate:
- Open raw WIFF in PeakView and export TIC via `File > Export > Data as Text...`.
- For SCIEX WIFF, keep `.wiff` and matching `.wiff.scan` together before opening PeakView. If a copied GUI work directory is used, copy both files before launching PeakView; adding `.scan` after the file is already open is invalid because PeakView caches the missing scan stream in the active session. The error text `Could not open data stream. Is a required 'scan' file missing?` means the vendor XIC route was attempted with an incomplete raw pair, not that the candidate m/z was chemically invalid.
- Treat TIC export as raw-open/global chromatogram evidence only. TIC export alone is not candidate-level PeakView peak evidence and must be recorded as `usable_partial` for PeakView review.
- Open `Show > Extract Ions Using Dialog (XIC)` or `Ctrl+E`; select the MS1 survey experiment, not an MS2 product experiment.
- Enter candidate precursor center m/z and width, for example center `611.000` and width `0.040` for `611.000 +/- 0.020 Da`.
- Export the XIC via `File > Export > Data as Text...`.
- Save a screenshot of the PeakView XIC window showing sample, experiment, center m/z, width, and visible trace.
- Validate the exported files before saying PeakView evidence was used:
```powershell
python {SKILL_DIR}\scripts\validate_peakview_vendor_exports.py --out-dir <analysis\peakview_review\validated_vendor_exports> --raw-wiff <sample.wiff> --tic-export <peakview_tic.txt> --xic-export <peakview_xic.txt> --screenshot <peakview_xic.png>
```
- Required outputs are `peakview_vendor_export_manifest.json` and `peakview_vendor_export_index.csv`. PeakView/vendor evidence is complete only if the manifest status is `complete_vendor_exports_present` and the export rows are `pass_nonempty_peakview_export`.
- Candidate-level PeakView evidence is complete only when the manifest or filled review table contains XIC/MS1/MS2/screenshot evidence for the candidate rows being promoted or explicitly reviewed. If the manifest contains only TIC, do not write `PeakView used` without the qualifier `TIC-only usable_partial`.
- Merge the validated export paths and screenshot paths into `templates\peakview_manual_review_template.csv`; then merge the review table into the evidence matrix. A validated TIC/XIC export proves peak-reality support only. It still does not prove blank cleanliness, QC stability, DAD/PDA lambda max, Level 1 identity, or exact positional isomer.
- Coverage rule: one or a few validated PeakView exports count only as row-level vendor support. Do not mark PeakView/vendor manual review as workflow-complete unless the filled vendor review table covers all manuscript-main candidates or the analysis explicitly documents that only those rows required vendor review. If review coverage is partial, report `usable_partial` and list reviewed row count versus manuscript-main row count.

Before visual review:
- If mzML is available, export EIC/XIC PNGs:
```powershell
python {SKILL_DIR}\scripts\extract_eic_peak_images.py --mzml <sample.mzML> --features <feature_or_candidate_table.csv> --out-dir <analysis\eic_peak_images> --mz-abs-tolerance 0.01 --ppm-tolerance 10 --rt-window-min 1.0
```
- Use `eic_peak_image_audit.csv` and the PNG traces as an automated visual peak-review layer. It can flag weak signal, broad peaks, apex RT mismatch, and sparse peak points.
- It cannot by itself prove coelution absence, blank cleanliness, or QC stability unless blank/QC mzML files or comparable exported traces are also processed.
- If PeakView/SCIEX OS/Analyst is not installed or cannot be automated, run the formal no-human export wrapper:
```powershell
python {SKILL_DIR}\scripts\export_peakview_surrogate_evidence.py --mzml <sample.mzML> --features <step4_feature_table.csv> --out-dir <analysis\peakview_surrogate_export>
```
- This wrapper exports or reuses EIC images/audits, builds `automated_peakview_surrogate_review.csv`, and writes `peakview_surrogate_export_manifest.json`. Treat it as `usable_partial`: it can support conservative tentative rows and demotions, but it is not a vendor PeakView/SCIEX OS export and cannot by itself prove no coelution, no blank signal, or Level 1 identity.
- After this wrapper succeeds, merge the surrogate review into the evidence matrix before final reporting:
```powershell
python {SKILL_DIR}\scripts\merge_peakview_surrogate_review.py --candidates <evidence_matrix.csv> --surrogate-review <automated_peakview_surrogate_review.csv> --out <evidence_matrix_with_peakview_surrogate.csv>
```
  The merged file is required before saying the surrogate review was used. The surrogate can conservatively demote rows or record review need; it must not promote rows to Level 1 or replace vendor/manual PeakView confirmation.

After surrogate and any vendor PeakView review are merged, build a PeakView escalation plan before the method-completeness audit:

```powershell
python {SKILL_DIR}\scripts\build_peakview_escalation_plan.py --evidence-matrix <evidence_matrix_with_peakview.csv> --vendor-review <peakview_vendor_review.csv> --out-dir <analysis\peakview_escalation_plan>
```

Mark PeakView peak-review coverage complete only when `peakview_escalation_plan.json` has `status=complete_review_plan`, every current manuscript-main row has surrogate peak-review pass or vendor/manual review, and unresolved escalation rows are zero. This means peak-shape review coverage is complete for tentative reporting; it still does not create Level 1 confirmation, blank/QC filtering, DAD/PDA lambda max, or standards evidence.

Before GUI review, when GUI review is available:
- Discover PeakView, SCIEX OS, or Analyst from Start Menu shortcuts and `Program Files`.
- Record a session row in `templates\peakview_operator_session_template.csv`.
- Use the automated candidate table to choose peaks for review: all manuscript-main candidates, all borderline supplementary candidates, all exact-isomer calls, all repeated-name groups, and any row whose promotion depends on peak shape, blank signal, or MS1-MS2 alignment.
- Create an evidence folder such as `<analysis>\peakview_review\exports` and `<analysis>\peakview_review\screenshots`.

Codex-operated GUI workflow:
1. Open PeakView/SCIEX OS and load the matching raw `.wiff` file or vendor project.
2. For each candidate, extract the precursor EIC/XIC using the candidate m/z, RT, polarity, and a documented mass tolerance.
3. Inspect peak apex, baseline, shoulders/split peaks, saturation, blank/QC signal when files exist, and coelution.
4. Open the MS1 spectrum and MS2 spectrum at the same RT window; verify that precursor and MS2 event align near the EIC apex.
5. Export or screenshot the EIC, MS1, MS2, library/formula panels, and any blank/QC comparison used for a decision.
6. Fill `templates\peakview_manual_review_template.csv` with observations, screenshot/export paths, reviewer as `Codex`, review date, and a conservative `manual_decision`.
7. Merge the filled PeakView table into the evidence workbook before final gating.

If GUI operation fails, record the exact blocking state and fall back conservatively:
- If software is not installed or not licensed, report `peakview_software_not_found` or `peakview_license_or_project_blocked`.
- If the raw file cannot open, check that `.wiff` and `.wiff.scan` are together and matching.
- If UI automation is unstable, use vendor exports supplied by the user or skip PeakView evidence with `peakview_gui_unstable`.
- If only screenshots or exports are supplied, parse them as manual-review support but keep the limitation visible.

Accept PeakView/SCIEX OS exports or screenshots as fallback evidence when GUI operation is blocked:
- EIC/XIC peak area table
- MS/MS peak list
- library search results
- Formula Finder results
- screenshots showing EIC, precursor MS1, and MS2 at the same RT
- blank/QC PeakView tables

Record manual review in `templates/peakview_manual_review_template.csv`.

Required checks for each reviewed peak:
- EIC peak shape: pass/question/fail
- baseline: clear or unstable
- coelution: yes/no/unknown
- shoulder/split peak: yes/no
- saturation: yes/no
- blank peak visible: yes/no/unknown
- MS1 precursor and MS2 event aligned at the same RT
- MS2 collected near the EIC apex, not from a shoulder or nearby contaminant
- standard RT/MS2 match if standards exist

Interpretation rules:
- PeakView `pass` supports keeping a row as tentative, but does not create Level 1 without authentic standards.
- PeakView evidence can demote a row when EIC is poor, coelution is clear, MS2 is off-apex, or blank signal is visible.
- If PeakView confirms standard RT and MS2 for the same method, upgrade only then to `confirmed`.
- If only screenshots are supplied, cite them as manual review support and keep exact observations in the evidence workbook.
- If PeakView and automated MS2 evidence conflict, use the raw chromatographic evidence as controlling evidence and demote until resolved.

### PDA/DAD Lambda Max Review

Use PDA/DAD as supporting evidence, not as standalone identification. Fill `templates\dad_pda_evidence_template.csv` from the same LC method when the instrument exported UV spectra or lambda maxima.

Rules:
- Anthocyanins require measured visible-region PDA/DAD support for visible-absorbance claims. Without same-method PDA/DAD, keep positive-ion anthocyanin calls conservative unless MS2 plus standards or same-method RT anchors are strong; do not fill lambda max from literature.
- Flavonols, flavones, phenolic acids, and ellagitannins can receive UV class support when lambda maxima fit the class and MS2 chemistry agrees.
- If the LC-MS/MS raw file has no PDA/DAD channel, leave lambda max blank and record `no_pda_dad`.
- Never copy literature lambda max into the table as if it were measured in this dataset.

### MGF Fallback

Use MGF fallback for fast qualitative MS2 mining when MS-DIAL/MZmine fails or is unavailable:

```powershell
python {SKILL_DIR}\scripts\discover_from_mgf.py --mgf .\analysis\mgf\sample_ms2.mgf --out-dir .\analysis\mgf_discovery --source-file sample.wiff --sample-group sample --ppm 10 --fragment-tol 0.03 --ion-mode <POS_or_NEG_from_mzML> --ion-mode-source mzML_scan_metadata
```

Immediately score MGF fallback feature quality:

```powershell
python {SKILL_DIR}\scripts\score_mgf_feature_quality.py --features .\analysis\mgf_discovery\mgf_all_features.csv --out .\analysis\mgf_discovery\mgf_all_features_scored.csv --summary .\analysis\mgf_discovery\mgf_quality_summary.json
```

MGF fallback is MS2-scan qualitative evidence, not peak proof. It is weaker than a full feature table because chromatographic peak integration, blank subtraction, QC filtering, isotope grouping, adduct grouping, and apex alignment are incomplete. Use MGF quality grades as screening gates only: `A_high_mgf_confidence` and `B_usable_with_support` can seed candidate annotation and EIC review; `C_review_only` belongs in supplementary/review unless other evidence is strong; `D_do_not_report_from_mgf_alone` stays internal. No MGF-only row can enter manuscript-main without peak-first evidence from a feature table, EIC audit, or PeakView/manual review.

### Database and Evidence Source Inventory

Before annotation, create or update a database manifest from `templates\database_evidence_manifest_template.csv`. Record every database actually used, its local file or URL, download/version date when known, match settings, and output fields. Do not imply that an online database, SIRIUS run, or local library was used unless it produced written output.

Use evidence sources in this priority order:
1. Same-method authentic standards and in-house RT-MS2 libraries: strongest evidence; can confirm Level 1 only when RT, precursor, and MS2 match.
2. Raw feature evidence: precursor m/z, RT, MS2 fragments/losses, isotope/adduct grouping, peak shape, blank/QC behavior.
3. PeakView or SCIEX OS manual review: EIC quality, coelution, apex alignment, formula/library panels, and screenshots/exports.
4. Public experimental MS/MS libraries: support tentative annotation when precursor error, MS2 similarity, shared fragments, polarity, and adduct agree.
5. SIRIUS/CSI:FingerID/CANOPUS and MetFrag: second-layer formula/structure/class support; never proof by themselves.
6. PubChem: formula, exact mass, CID, synonyms, structures, and linked experimental MS/MS spectral sections. CID/structure/formula support name normalization and MS1/adduct checks only; PubChem MS/MS spectra support candidate ranking only after row-level spectral matching output exists.
7. Q1 literature: matrix/class/fragment/RT plausibility support after quartile verification; never identify a peak by occurrence alone.
8. Legacy paper or supervisor target lists: reference targets only, not ground truth and not the whole search universe.

Use literature in two layers:
- `literature_exploratory_layer`: any relevant paper, thesis, review, species paper, or supervisor literature table can seed expected compound classes, diagnostic fragments, adducts, neutral losses, and RT/DAD clues. Use `templates/literature_target_audit_template.csv`. This layer helps prevent missed candidates, but cannot support final manuscript claims by itself.
- `q1_literature_evidence_layer`: only papers with verified Q1 status in a relevant category/year can support final manuscript evidence. Use `templates/q1_literature_evidence_template.csv` and preserve DOI, quartile source, category, and evidence use.

Local public-library files normally live outside the skill at `<project>\tools\libraries`:
- `GNPS-LIBRARY.mgf`: broad GNPS experimental library; use with strict precursor/MS2 filters and class plausibility checks.
- `GNPS-NIH-NATURALPRODUCTSLIBRARY.mgf`: natural-product focused GNPS/NIH support; useful for plant phenolics, flavonoids, glycosides, and related metabolites.
- `MASSBANK.mgf` and `MASSBANKEU.mgf`: curated experimental spectra; prioritize when precursor/adduct/polarity and diagnostic fragments agree.
- `RESPECT.mgf`: plant metabolite library; useful for flavonoids, phenolic acids, and secondary metabolites.
- `HMDB.mgf`: biological metabolite library; useful for organic acids and common metabolites; demote human-only or biologically implausible hits.
- `MONA.mgf`: broad MoNA experimental/in-silico aggregate; use only if the file exists locally, and record whether each match is experimental, predicted, or not declared.
- `GNPS-SCIEX-LIBRARY.mgf`: SCIEX-platform spectral support; useful when polarity/adduct and instrument context match.
- Pharmacology/FDA/vendor drug libraries such as `GNPS-NIH-SMALLMOLECULEPHARMACOLOGICALLYACTIVE.mgf`, `GNPS-SELLECKCHEM-FDA-PART1.mgf`, or `MONA.partial.mgf`: do not use for manuscript metabolite calls by default; keep them for contaminant checks or exploratory review only.

For every library or database hit, preserve at minimum: source database/file, hit name, accession/CID/InChIKey or `not_available`, precursor m/z, theoretical/adduct m/z, ppm error, polarity/adduct, MS2 match score or cosine, shared fragments, top matched fragments, and the reason for promotion/demotion. If those fields are missing, keep the hit in review rather than the manuscript-main table.

### Public MS/MS Libraries

Use strict public-library matching as support:

```powershell
python {SKILL_DIR}\scripts\match_public_mgf_library.py --features .\analysis\mgf_discovery\mgf_all_features.csv --libraries .\tools\libraries\GNPS-LIBRARY.mgf .\tools\libraries\GNPS-NIH-NATURALPRODUCTSLIBRARY.mgf .\tools\libraries\MASSBANK.mgf .\tools\libraries\MASSBANKEU.mgf .\tools\libraries\RESPECT.mgf .\tools\libraries\HMDB.mgf .\tools\libraries\MONA.mgf .\tools\libraries\GNPS-SCIEX-LIBRARY.mgf --out-dir .\analysis\public_library --top-features 0 --top-fragments 30 --min-relative 0.01 --precursor-ppm 15 --bin-size 0.05 --min-cosine 0.70 --min-shared 3 --top-matches-per-feature 3 --similarity-backend matchms --matchms-mode cosine
```

Reject or demote obvious non-sample classes such as drugs, detergents, nitrophenols, surfactants, irrelevant lipids, and pharmacology library artifacts unless the user is specifically looking for contaminants.

After library matching, audit precursor/adduct/polarity consistency before any public-library hit can enter a manuscript-main table:

```powershell
python {SKILL_DIR}\scripts\audit_precursor_adduct_consistency.py --candidates <candidate_or_library_merged_table.csv> --out <analysis\adduct_audit\precursor_adduct_audit.csv> --polarity NEG --main-ppm 5 --review-ppm 10
```

Interpretation:
- `pass_main_precursor_adduct`: allowed to continue to the normal evidence gate.
- `review_precursor_adduct_borderline`: keep high-priority review unless orthogonal evidence is strong.
- `conflict_opposite_polarity_adduct` or `conflict_no_plausible_adduct`: block from manuscript-main even when cosine/shared fragments look good.
- `not_checked_missing_mz_or_formula`: do not promote from the library name alone; add formula/PubChem/SIRIUS/standard evidence first.

Known trap example: Rutin/quercetin rutinoside has formula `C27H30O16`. In NEG mode, the expected primary precursor is `[M-H]-` at about `609.146`; in POS mode, `[M+H]+` is about `611.161` and `[M+Na]+` is about `633.143`. A NEG table row at about `633` must not be reported as rutin unless the raw file is proven to be POS/mixed-polarity and the adduct/ppm/MS2 evidence is explicitly documented.

If `matchms` is not installed, rerun with `--similarity-backend custom`. When a project-local virtual environment such as `<project>\.venv-ms` exists, use that Python executable for matchms/pymzML/pyOpenMS-enabled scripts.

Build a local MS2 similarity network with the same backend discipline:

```powershell
python {SKILL_DIR}\scripts\build_ms2_similarity_network.py --features .\analysis\mgf_discovery\mgf_all_features.csv --out-dir .\analysis\ms2_network --top-n 1200 --top-fragments 20 --bin-size 0.05 --min-cosine 0.65 --min-shared 3 --similarity-backend matchms --matchms-mode cosine
```

### Spec2Vec / MS2DeepScore Auxiliary Similarity

Use Spec2Vec and MS2DeepScore only as an auxiliary review and prioritization layer after conventional MS2 feature discovery, public-library matching, and local MS2 networking. These ML scores can suggest structurally related spectra or rescue candidates for human review, but they cannot confirm compound identity, exact isomers, or manuscript-main status by themselves.

First run a preflight. If no model files are supplied, the script must write a limitation instead of fake scores:

```powershell
{PYTHON} {SKILL_DIR}\scripts\build_ml_similarity_evidence.py --features <mgf_all_features.csv> --out-dir <analysis\ml_similarity> --preflight-only
```

When trained models are available, run scoring on a bounded set of high-information spectra:

```powershell
{PYTHON} {SKILL_DIR}\scripts\build_ml_similarity_evidence.py --features <mgf_all_features.csv> --out-dir <analysis\ml_similarity> --top-n 300 --top-fragments 30 --min-score 0.70 --spec2vec-model <spec2vec_word2vec.model> --ms2deepscore-model <ms2deepscore_model.pt>
```

When `--ms2deepscore-model` is supplied, also pass the raw polarity as `--ion-mode positive` or `--ion-mode negative`. Do not run MS2DeepScore with unknown ion mode; write `blocked_missing_ion_mode` instead.

Required interpretation:
- Output `ml_similarity_edges.csv` is a review-prioritization table, not an identification table.
- Use ML edges to find molecular families, prioritize PeakView/SIRIUS/manual review, and explain why a review-only candidate deserves attention.
- Do not promote a row solely from Spec2Vec/MS2DeepScore. Promotion still requires raw precursor/MS2 evidence plus public library, SIRIUS, PeakView, DAD/PDA, RT anchor, or standard support.
- If models are absent, record `ml_similarity_model_missing` and continue with conventional `matchms`/network evidence.

### Positive-Ion Anthocyanin Route

Always process positive-ion files separately when they exist. Berry anthocyanins are often stronger in ESI positive mode; a negative-only workflow must record anthocyanin coverage as polarity-limited.

Required checks:
- Build a POS MGF and mzML just like NEG.
- Mine anthocyanin aglycone fragments: cyanidin 287, pelargonidin 271, peonidin 301, delphinidin 303, petunidin 317, and malvidin 331.
- Use precursor-to-aglycone neutral losses to annotate sugar class: hexose, pentose/xyloside, acetylhexose, sambubiose, rutinoside, sophorose/dihexose, xylosylrutinoside, and glucosylrutinoside.
- For flavylium anthocyanins in positive mode, include the molecular cation `[M]+` as an allowed ion form. Do not force all positive anthocyanins through neutral-molecule `[M+H]+`; doing so can falsely reject correct anthocyanin features.
- For m/z 611 positive-ion anthocyanins, explicitly distinguish `Delphinidin-3-rutinoside` from `Cyanidin-3-sophoroside/dihexoside`: delphinidin needs aglycone 303, cyanidin needs aglycone 287; if both/ambiguous, report `anthocyanin glycoside isomer` and flag same-m/z conflict.
- Run `scripts/audit_same_feature_name_conflicts.py` after rule/library annotation. If the same feature receives multiple exact names, keep the row at family/isomer level until diagnostic fragments, DAD/PDA, standards, RT anchors, or PeakView resolve it.
- Keep exact glycoside position unresolved unless authentic standards, same-method RT anchors, or trusted same-method literature order are available.
- Merge DAD lambda max and PeakView review before promoting anthocyanins to the manuscript-main table.

### SIRIUS / CSI:FingerID / CANOPUS

Use SIRIUS as a second-layer validation and rescue route after raw QA and open MS2 feature discovery. First verify account and license:

```powershell
.\tools\sirius\sirius\sirius.exe login --limits
python {SKILL_DIR}\scripts\check_sirius_preflight.py --sirius-exe .\tools\sirius\sirius\sirius.exe --out .\analysis\sirius_preflight.json
```

Proceed only when the output shows an active license and no `TERMS ERROR`, `No login`, or 403 error. Every new run must pass preflight because refresh tokens, local versions, terms acceptance, and license states are runtime conditions.

Run SIRIUS on a bounded candidate set first, not blindly on every MS2 spectrum from a large raw file:

```powershell
python {SKILL_DIR}\scripts\run_sirius_validation.py --sirius-exe .\tools\sirius\sirius\sirius.exe --mgf <candidate_or_full_ms2.mgf> --project <analysis\sirius\sample.sirius> --summary-dir <analysis\sirius\summary> --profile qtof --structure-db BIO --max-spectra 300 --cores 2 --buffer 2 --timeout-minutes 120
```

If ToS/Privacy is not accepted but local formula computation still works, use a bounded formula-only run as partial formula evidence. This does not count as CSI:FingerID, CANOPUS, structure search, or full SIRIUS validation:

```powershell
python {SKILL_DIR}\scripts\run_sirius_validation.py --formula-only --selection-mode first --sirius-exe .\tools\sirius\sirius\sirius.exe --mgf <candidate_or_full_ms2.mgf> --project <analysis\sirius_formula_only\sample.sirius> --summary-dir <analysis\sirius_formula_only\summary> --profile qtof --max-spectra 10 --min-peaks 4 --ppm 10 --candidates 3 --compound-timeout 20 --ion-type <[M+H]+_or_[M-H]-> --cores 1 --buffer 1 --timeout-minutes 10
```

Use `--selection-mode first` for stable chunking and `--selection-mode richest` only for a small high-information test; richest spectra run slower. Formula-only evidence is usable only when `formula_identifications.csv` has rows and `sirius_validation_status.json` records `evidence_status=formula_only_available`. Keep the limitation visible until CSI:FingerID/CANOPUS/structure summary rows exist.

On memory-limited desktops or after any Java/pagefile/memory failure, switch immediately to chunked SIRIUS rather than skipping SIRIUS:

```powershell
python {SKILL_DIR}\scripts\run_sirius_chunked_validation.py --sirius-exe .\tools\sirius\sirius\sirius.exe --mgf <candidate_or_full_ms2.mgf> --out-dir <analysis\sirius_chunked> --profile qtof --structure-db BIO --max-spectra 60 --chunk-size 5 --candidates 5 --cores 1 --buffer 1 --timeout-minutes 45
```

Chunked SIRIUS outputs are the required rescue route when a full batch fails. Use `<analysis\sirius_chunked\merged_summary>` as the SIRIUS summary directory only if merged CSV files exist. If no merged summary CSV exists, report SIRIUS as attempted but blocked, with the chunk status JSON and logs as the reason.

Interpretation rules:
- Promote confidence only when precursor/formula, CSI structure/class, raw diagnostic fragments, and RT plausibility agree.
- Use CANOPUS class to support class-level or family-level annotation when specific isomers remain unresolved.
- Demote rows where SIRIUS formula/class conflicts with raw MS2 chemistry, public libraries, or plausible sample chemistry.
- Do not use SIRIUS alone as Level 1 or as proof of exact positional isomer.
- Record SIRIUS failures separately: login/license blocked, timeout, no summary files, or no confident formula.
- On memory-limited desktops, keep SIRIUS bounded and low-memory first: use `--max-spectra 5-20`, `--candidates 3-5`, `--cores 1-2`, and `--buffer 1-2`. Do not run a large candidate batch with default all-core settings until a smaller batch has produced summary CSV files. If the bounded test succeeds, continue by chunked batches and merge summaries so SIRIUS contributes evidence to more than a token test subset.
- If SIRIUS is usable, merge its summary CSV with `scripts\merge_external_evidence_and_refine.py`; promote only when formula, CSI structure/class, raw fragments, RT plausibility, and public-library/PubChem evidence agree.

### PubChem Support

Use PubChem as an external evidence index and optional experimental MS/MS support layer, not as proof:

```powershell
python {SKILL_DIR}\scripts\query_pubchem_ms_spectral_info.py --input-table <candidate_table.csv> --name-column "annotation" --out <with_pubchem.csv> --proxy-url <optional_proxy_url>
```

Required interpretation:
- PubChem CID, synonym, formula, exact mass, structure, and InChIKey are identity-index fields. Use them to normalize names, collapse exact synonyms, calculate allowed POS/NEG adduct masses, and catch MS1/formula conflicts.
- PubChem linked MS/MS sections are public experimental spectral references only when the output preserves the PubChem CID/accession or source URL, spectrum type, instrument or collision-energy metadata when declared, ion mode/adduct when declared, reference fragment list, observed fragment list, shared fragments, and a row-level match score or fragment-overlap decision.
- A PubChem MS/MS match can demote false candidates when the observed fragments disagree, and can prioritize a candidate when precursor/adduct, same-peak raw evidence, diagnostic fragments, and plant/tissue plausibility agree.
- PubChem MS/MS must not by itself promote a row to Level 1, resolve positional isomers, replace PeakView/EIC same-peak evidence, replace blank/QC review, or override standards/DAD conflicts.
- When one feature has many rule-derived names, use PubChem formula/adduct and PubChem MS/MS overlap to reduce the candidate list. If multiple PubChem spectra remain plausible for the same feature, report a conservative family/isomer name and keep the exact names in review.
- If PubChem has no MS/MS section for the candidate, write `pubchem_msms_unavailable` in the evidence table rather than leaving the field blank.
- If PubChem MS/MS metadata lacks polarity/adduct, collision energy, instrument, or fragment list, keep the hit as `usable_partial_pubchem_msms_metadata_incomplete`.
- PubChem online evidence counts as used only when `<with_pubchem.csv>` or a downstream `pubchem_msms_match_audit.csv` is non-empty and merged into the evidence matrix, count ladder, or workflow manifest. A searched webpage, CID lookup, or structure image alone is not a landed MS/MS evidence layer.

Minimum row-level fields for PubChem MS/MS use:
- `pubchem_cid`
- `pubchem_name_or_synonym`
- `pubchem_formula`
- `pubchem_exact_mass`
- `pubchem_spectrum_source_or_url`
- `pubchem_spectrum_ion_mode_or_adduct`
- `pubchem_reference_fragments`
- `observed_top_fragments`
- `pubchem_shared_fragments`
- `pubchem_msms_score_or_overlap`
- `pubchem_msms_evidence_status`

Keep PubChem CID, MS sections, instruments, accession IDs, source URLs, and MS/MS match scores separate from raw-data MS2 evidence.

### Literature Evidence Intake and Q1 Support

Use literature as a search guide and audit layer before final reporting:

```powershell
python {SKILL_DIR}\scripts\filter_q1_literature_evidence.py --literature <q1_literature_evidence.csv> --out-dir <analysis\q1_literature>
```

For user-provided PDFs, DOI lists, screenshots, or supervisor literature tables, first extract rows into `templates/literature_target_audit_template.csv`. Then search each literature target back against the raw feature universe and public-library/rule layers. Record whether it is exact/synonym, family-unresolved, same-m/z conflict, raw-found-unannotated, or not found.

When the user provides new literature for this skill, process it immediately and persist useful rules into the skill:
- Read or search the article metadata and confirm whether it is SCI Q1/high-impact or exploratory support. If quartile cannot be verified immediately, mark `quartile=unverified` and do not use it as final-table support.
- Extract plant/species, tissue/part, method, ion mode, compound names, conservative family names, formulas when present, precursor m/z, adduct, diagnostic MS2 fragments, neutral losses, RT/elution clues, DAD/PDA lambda max, standards/RT-anchor status, and DOI/URL.
- Append literature metadata to `templates/plant_literature_evidence_template.csv` when the article contains reusable plant-specific rule evidence.
- Append usable LC-MS/MS target rows to `references/plant_literature_targets.csv` only when the article gives enough chemical evidence to guide raw-feature searching.
- Update `references/plant_specific_lcmsms_rules.md` only for durable plant-level conclusions such as priority classes, tissue cautions, or high-impact manuscript-priority sources.
- Keep uncertain exact names conservative. If the article supports only a class, write a class/family target rather than a specific isomer.
- After editing references or templates, run CSV parsing checks and at least one `select_plant_literature_targets.py` test for the affected plant package.

Use literature as supporting evidence, not as raw-data proof. Verified SCI Q1 / high-impact-factor literature is the first-choice literature layer for final manuscript support, but journal quartile is not a chemical-identification gate. Non-Q1 papers, official documentation, software papers, standards papers, and species-specific reports are valid for method design, target expansion, software behavior, reporting standards, and exploratory notes; keep them out of final identity support unless the user explicitly wants exploratory evidence. Use `templates/q1_literature_evidence_template.csv` for manuscript-supporting Q1 evidence.
For plant-specific rule packages, record curated literature into `templates/plant_literature_evidence_template.csv` before citing it as final-table support.
Use `references/plant_literature_targets.csv` as a seed target table only. It expands and audits candidate search; it does not replace open feature discovery. Exact masses and diagnostic fragments in the seed table are literature-guided checks; final reporting still requires matching current raw evidence.

```powershell
python {SKILL_DIR}\scripts\filter_q1_literature_evidence.py --literature <q1_literature_evidence.csv> --out-dir <analysis\q1_literature>
```

Rules:
- Accept only records with `quartile=Q1`, `quartile_source` as SCImago/JCR, category, year, URL, DOI, and article title.
- Use papers from high-impact food chemistry, phytochemistry, analytical chemistry, metabolomics, and plant-specialized journals first when multiple Q1 sources are available.
- Re-check journal quartile and impact-factor context at the time of analysis; do not hardcode old IF values as permanent truth.
- Use Q1 literature to support plausible class, matrix occurrence, diagnostic fragments, and RT behavior.
- Do not use literature occurrence alone to identify a peak.
- Do not use non-Q1 papers as final-table support unless the user explicitly asks for exploratory notes; keep them out of the manuscript evidence chain.

### Human-Like Plausibility and Peak-Conflict Gates

After the evidence matrix has route, feature, EIC/PeakView, library/rule, and target-backsearch columns, run the plant/tissue plausibility gate. This is the machine version of asking whether a candidate makes sense for the plant, tissue, polarity, and literature package:

```powershell
python {SKILL_DIR}\scripts\build_plant_tissue_plausibility_gate.py --candidates <evidence_matrix.csv> --route <analysis_route.json> --literature-targets {SKILL_DIR}\references\plant_literature_targets.csv --out-dir <analysis\plant_tissue_plausibility_gate> --max-ppm 10
```

Interpretation:
- `strong_route_plausibility` and `moderate_route_plausibility` support tentative reporting only if raw peak/MS2 gates pass.
- `weak_route_plausibility` belongs in supplementary review unless strong raw evidence, standards, or same-method RT anchors support it.
- `low_route_plausibility` must not be promoted without new literature, standards, or manual review.
- This gate is a plausibility/demotion layer, not proof of identity.

Then run the peak/coelution/isomer gate before final promotion:

```powershell
python {SKILL_DIR}\scripts\build_peak_coelution_isomer_gate.py --candidates <evidence_matrix.csv> --out-dir <analysis\peak_coelution_isomer_gate> --snr-pass 10 --neighbor-max 2 --rt-link-max 0.10 --isomer-rt-gap 0.20
```

Rules:
- Rows with neighbor dominance, coelution, shoulder/split peak, weak or ambiguous MS2 linkage, or off-apex MS2 cannot be promoted to exact manuscript names.
- Same m/z with multiple RTs must be treated as possible isomers; do not merge them unless standards or validated RT anchors prove they are the same compound.
- Same name across separated RTs remains separate isomer-level rows unless standards, DAD/PDA, or same-method RT anchors resolve the exact structure.
- Weak fragment support allows class/family wording but blocks exact positional isomer names.

### Structure Images

Draw only candidates with exact external identifiers such as PubChem CID, trusted SMILES, or InChIKey:

```powershell
python {SKILL_DIR}\scripts\download_pubchem_structure_images.py --input-table <table_with_pubchem.csv> --out-dir <structure_images> --name-column "annotation" --proxy-url <optional_proxy_url>
```

For rows labeled `isomer`, `glycoside group`, or `position unresolved`, label the structure as representative only.

### Isomer Handling

Use `templates/isomer_rt_anchor_template.csv` to collect same-method standards, validated RT anchors, and diagnostic fragments for positional/stereochemical isomers.

Rules:
- Do not assign exact positions such as 3-/4-/5-caffeoylquinic acid without standard RT or a same-method validated RT anchor.
- If MS2 supports a family but not the exact position, report the family or unresolved group, e.g. `caffeoylquinic acid isomer`.
- Include trihydroxycinnamoylquinic acid candidates in phenolic-acid screening around negative-ion m/z 371 with quinic-acid fragment 191, but keep one-fragment calls in review unless RT/library/SIRIUS/standard evidence supports them.
- If a PubChem CID is drawn for an unresolved isomer, label the structure as representative.
- Keep separate chromatographic peaks as separate rows; do not merge repeated tentative names.
- If duplicate review groups same-name features as possible isomers, assign an `isomer_group_id` and report them as separate rows unless standards or RT anchors prove they are the same compound.

### Evidence Audit

Run this before final reporting:

```powershell
python {SKILL_DIR}\scripts\make_peak_evidence_audit.py --all-table <paper_style_all_peak_level.csv> --pubchem-table <rule_matches_with_pubchem.csv> --library-table <public_library_feature_matches.csv> --network-nodes <ms2_network_nodes.csv> --out-dir <evidence_audit>
python {SKILL_DIR}\scripts\audit_precursor_adduct_consistency.py --candidates <paper_style_all_peak_level.csv> --out <evidence_audit\precursor_adduct_audit.csv> --polarity <NEG_or_POS>
python {SKILL_DIR}\scripts\audit_ms1_ms2_identity_consistency.py --candidates <paper_style_all_peak_level.csv> --features <mgf_all_features.csv> --adduct-audit <evidence_audit\precursor_adduct_audit.csv> --out-dir <evidence_audit\ms1_ms2_identity>
python {SKILL_DIR}\scripts\apply_latest_evidence_gates.py --audit-all <evidence_audit_all.csv> --mgf-scored <mgf_quality.csv> --adduct-audit <evidence_audit\precursor_adduct_audit.csv> --identity-audit <evidence_audit\ms1_ms2_identity\ms1_ms2_identity_consistency_audit.csv> --out-dir <latest_gates>
```

Use the audit reasons to explain why rows were promoted, demoted, or blocked.

If a PeakView manual review file exists, merge its columns into the evidence workbook before final reporting and use `manual_decision` as an override only in the conservative direction unless standards are present:

```powershell
python {SKILL_DIR}\scripts\merge_peakview_manual_review.py --candidates <latest_all_candidates.csv> --peakview-review {SKILL_DIR}\templates\peakview_manual_review_template.csv --out <latest_all_candidates_with_peakview.csv>
```

- `keep`: keep current bucket
- `demote`: move main-table rows to supplementary high-priority review
- `do_not_report`: move to do-not-report
- `promote`: allowed only when the row already has strong MS2 evidence; cannot become Level 1 without standards

## Blue Honeysuckle Legacy Dataset Notes

For the original BL/LJL/WL data:

- `BL`, `LJL`, `WL` are cultivar folders. Current known labels:
  - `BL`: Beilei
  - `LJL`: Lanjingling
  - `WL`: Wulan
- File pattern: `YJX_YYYYMMDD_(POS|NEG)_(BL|LJL|WL)(1-5).wiff`.
- In that dataset, `1-5` are fruit development stages, not biological replicates.
- Historical BL/LJL/WL interpretation: `POS` was used mainly for anthocyanin-focused data.
- Historical BL/LJL/WL interpretation: `NEG` was used mainly for non-anthocyanin organic acids and phenolics.

For non-BL/LJL/WL datasets, infer sample groups from metadata or filenames only when unambiguous. If uncertain, label the group as unknown.

## Quantification

Skip quantification when the user asks for qualitative identification only.

Absolute quantification requires:
- standard curves
- sample mass
- extraction volume
- dilution factor
- integration method
- blank/QC handling

Without those, do not output mg/g or mg/100g.

## Common Blocking States

- `no_standards`: no Level 1.
- `no_blank`: no background subtraction.
- `no_qc_or_replicates`: no CV/stability filtering.
- `no_pda_dad`: no lambda max.
- `msdial_timeout`: use MGF fallback and label weaker.
- `mzmine_no_valid_batch`: MZmine not used as validation.
- `conversion_audit_fail`: converted mzML/MGF failed integrity checks; do not use for final reporting.
- `conversion_audit_warning`: converted mzML/MGF is usable with explicit limitations and manual review.
- `mgf_mzml_ms2_count_mismatch`: MGF MS2 count does not agree with mzML MS2 count; inspect conversion logs before trusting MS2 coverage.
- `database_manifest_missing`: create a database manifest before final reporting; database names, local files/URLs, dates, and match parameters must be auditable.
- `public_library_file_missing`: the named MGF library was not available locally; do not cite it as evidence.
- `database_match_without_parameters`: demote hits when precursor tolerance, cosine/score, shared fragments, polarity/adduct, or source accession are missing.
- `online_database_not_reached`: PubChem/GNPS/SIRIUS/MetFrag online support was not used; keep the limitation visible.
- `pubchem_msms_unavailable`: PubChem had no usable MS/MS spectrum for the candidate; use CID/formula/synonyms only for indexing and MS1 checks.
- `usable_partial_pubchem_msms_metadata_incomplete`: PubChem had MS/MS-like spectral information but missing polarity/adduct, instrument, collision-energy, source URL/accession, fragment list, or row-level match score; keep the row in review.
- `sirius_not_logged_in_or_no_subscription`: SIRIUS/CSI/CANOPUS not used as validation.
- `sirius_terms_not_accepted`: accept SIRIUS Terms of Service / Privacy Policy before using web validation.
- `sirius_no_summary_output`: do not cite SIRIUS evidence until summary files are written and parsed.
- `sirius_large_full_mgf`: run bounded candidate batches first; full MGF is slow and creates over-annotation risk in noisy spectra.
- `mgf_quality_low`: MGF-only feature is review/internal unless supported by library, PubChem spectral evidence, SIRIUS, or RT anchor.
- `feature_table_without_qc_audit`: feature table exists but cannot be treated as fully paper-grade until blank/QC/missingness audit is run.
- `peakview_not_reviewed`: no manual EIC/MS1-MS2 review; keep borderline rows conservative.
- `peakview_software_not_found`: PeakView/SCIEX OS/Analyst could not be found locally; use vendor exports if supplied, otherwise do not cite PeakView evidence.
- `peakview_license_or_project_blocked`: software exists but license/login/project selection blocks review; ask the user only for that blocked action.
- `peakview_raw_open_failed`: raw `.wiff` could not open; verify matching `.wiff.scan`, file integrity, and vendor version compatibility.
- `peakview_gui_unstable`: GUI automation could not finish reliable review; use exported tables/screenshots only when supplied, and keep the limitation visible.
- `peakview_bad_peak_shape`: demote or do not report.
- `peakview_coelution_or_off_apex_ms2`: demote until raw evidence is manually resolved.
- `peakview_blank_signal_visible`: require blank/QC/background filtering before main-table reporting.
- `q1_literature_not_verified`: literature cannot support final evidence until Q1 source/category/year/URL are recorded.
- `only_one_diagnostic_fragment`: supplementary/review unless other evidence is strong.
- `isomer_no_rt_anchor`: report unresolved isomer group, not a specific positional/stereochemical name.
- `duplicate_review_missing`: repeated names/features exist but no duplicate/isomer review table was produced.
- `candidate_count_ladder_missing`: final report/table was produced without counts at each evidence layer.
- `curation_gap_audit_missing`: formatted table omitted credible candidates but no exclusion/recovery audit was produced.
- `manual_target_backsearch_missing`: a manual/senior-student/screenshot/literature target table was supplied, but no raw target-backsearch audit was produced.
- `citrus_specific_rule_package_missing`: citron/citrus/xiangyuan/peel samples were routed without loading the citrus/citron rule package.
- `curated_table_misreported_as_total`: a strict manuscript-main or formatted table was incorrectly described as the total reportable candidate count.
- `possible_duplicate_needs_review`: evidence is insufficient to merge without risking loss of real isomers.
- `same_name_different_rt`: keep separate as possible isomers unless standards or validated RT anchors resolve them.
- `small_organic_acid_late_rt`: suspect coelution, in-source fragment, or same-mass interference; require standard/blank/QC before main table.
- `isomer_unresolved`: keep tentative and representative structure only.
