# Final LC-MS/MS Pipeline Contract v1

Use this contract when the user asks for a new analysis, rerun, manual comparison, manuscript-count answer, or challenge that previous skill steps did not execute.

## Authority Basis

The workflow follows these external method principles:

- MZmine untargeted LC-MS workflow: convert raw LC-MS data into detected feature lists; feature processing builds EICs and resolves overlapping chromatographic peaks before downstream identification.
- GNPS feature-based molecular networking / reproducible molecular networking: use feature tables and associated MS/MS spectra as the basis for annotation and networking, not isolated names.
- Metabolomics Standards Initiative / chemical-analysis reporting: report identification confidence according to evidence; standards are required for confirmed Level 1 identity.
- MS-DIAL-style processing: perform feature detection, deconvolution/alignment, MS/MS annotation, and evidence export as auditable processing stages.

## Mandatory Final Pipeline

For every full rerun or disputed result, execute the final orchestrator:

```powershell
{PYTHON} {SKILL_DIR}\scripts\run_final_lcmsms_pipeline.py --analysis-dir <analysis_dir> --out-dir <analysis_dir\final_pipeline_v1> --agent-state <analysis_dir\lcmsms_agent_state.json> --entry-gate-manifest <analysis_dir\00_strict_entry_gate\strict_entry_gate_manifest.json> --raw-file <sample.wiff> --mdmsp <sample.mdmsp> --polarity <POS_or_NEG> --mgf <sample_ms2.mgf> --mzml <sample.mzML> --library-matches <public_library_feature_matches.csv> --sirius-formulas <formula_identifications.csv> --literature-target-audit <target_backsearch_audit.csv> --ppm 10
```

The final orchestrator must reject a missing, blocked, incomplete, reused, raw-file-mismatched, or polarity-conflicting Agent state / entry-gate manifest before reading candidate inputs. A new raw analysis must create these artifacts through `scripts/run_lcmsms_analysis_agent.py`; do not manufacture or hand-edit a passing state or manifest.

When no accepted `--feature-table` is supplied, the default general-install route must run OpenMS MS1 feature detection from `--mzml`, write `openms_features_standard.csv`, `openms_features.featureXML`, and `openms_feature_detection_manifest.json`, link the feature table to `--mgf`, and only then build the candidate universe. `--disable-openms-feature-detection` is a legacy/debug fallback and its MGF rule output is `screening_only`.

When high-recall/manual targets are present, the orchestrator must run targeted EIC rescue for targets absent from the peak-first linked pool. Rescue `pass/review` rows must be landed in the final review evidence chain, while EIC failures are rejected and any row without a verified same-RT MS2 link remains supplementary review.

After peak-first linkage, the orchestrator must land a public-library route manifest, bounded PubChem results for exact named candidates, bounded literature discovery results, and `substance_reference_evidence.csv`. Missing local public libraries must land as `blocked_missing_input` without stopping peak discovery. Unknown/family names must not be submitted as exact PubChem name queries. Literature discovery rows remain provenance leads until paper-specific chemical evidence is extracted.

For the optional desktop pre-gate review, add `--stop-after identity_evidence`. The orchestrator must write `identity_evidence_checkpoint_manifest.json` with `scientific_gates_executed=false` and `final_reporting_executed=false`, then exit successfully before precursor/adduct, identity-consistency, blank/QC, human-like review, or final-reporting gates. The desktop must build the identity overview and wait for local approval. The approved full run must use the already accepted feature table and feature-MS2 linkage audit; checkpoint artifacts remain in a separate revision directory.

When an accepted `feature_mgf_ms2_link_audit.csv` already exists, pass `--feature-ms2-link-audit <feature_mgf_ms2_link_audit.csv>`. Otherwise, pass `--mgf <sample_ms2.mgf>` and the orchestrator must build `01a_feature_mgf_ms2_link_audit\feature_mgf_ms2_link_audit.csv` from the fresh candidate table.

When accepted peak evidence already exists, pass `--peak-evidence <feature_peak_evidence_audit.csv>` and optionally `--targeted-peak-evidence <targeted_peak_evidence\feature_peak_evidence_audit.csv>`. Otherwise, pass `--mzml <sample.mzML>` so the orchestrator can create targeted EIC images, `eic_peak_image_audit.csv`, and merged `feature_peak_evidence_audit.csv`. If a filled PeakView/manual review table exists, pass `--peakview-review <peakview_manual_review.csv>` so it is converted into row-level peak evidence before refinement.

Omit optional evidence files only when they do not exist. Keep missing optional evidence absent in the manifest and do not describe it as used.

The final orchestrator must run postflight strict landing audits by default. Do not use `--skip-postflight-audits` for real data analysis. The final run is not reportable until `final_pipeline_manifest.json` contains:

- `postflight_audits.external_tool_landing` with `external_tool_landing_ledger.csv`, `external_tool_landing_summary.json`, and route-level `*_landing_status.json` files for ProteoWizard, SIRIUS, MZmine, and PeakView/SCIEX OS/Analyst;
- `postflight_audits.method_execution_completeness` with `method_execution_completeness.csv` and `.json`;
- `postflight_audits.workflow_gate_manifest` with `workflow_gate_manifest.csv` and `.json`;
- `postflight_blockers` when any strict gate is blocked.

When the user asks for PeakView, vendor review, official-style peak evidence, or says every step must be strict, include `--peakview-required`. If candidate-level PeakView/vendor XIC, screenshot, or filled manual review is absent, the orchestrator must set `status=blocked_postflight_workflow_gate` and the workflow gate must show `strict_peakview_candidate_xic_review=blocked_peakview_candidate_xic_missing`.

When a manual, senior-student, screenshot, supervisor, or literature target table exists, the command must also include:

```powershell
--manual-targets <manual_or_screenshot_targets.csv> --raw-feature-universe <raw_feature_universe_mgf_plus_feature_table.csv>
```

These arguments are mandatory for manual comparison. The run must write `00_manual_target_backsearch\target_backsearch_audit.csv`, `00_high_recall_target_union\high_recall_targets_with_manual_union.csv`, `00_merged_target_backsearch_audit\target_backsearch_audit_merged.csv`, and `manual_target_false_negative_audit.csv`. A run missing these files is not a manual-comparison run.

When a full raw feature/MS2 universe exists, the command must include `--raw-feature-universe <raw_feature_universe_mgf_plus_feature_table.csv>` even when no manual table exists. The final pipeline must run `00_independent_full_raw_target_rescue` against the active high-recall target set and append raw-recovered targets as `high_priority_manual_or_peakview_review` or another conservative review tier. This solves the failure mode where a small linked-feature MSP file is treated as the whole candidate universe.

## Required Outputs

The run is complete only when all files exist and are non-empty:

- `final_pipeline_manifest.json` with each required step, command, expected output, actual output, status, row counts or `not_count_applicable`, and blocking reason when blocked
- `01_feature_first_fresh_screening/feature_first_fresh_initial_screening_candidates.csv`
- `01a_feature_mgf_ms2_link_audit/feature_mgf_ms2_link_audit.csv` when `--feature-ms2-link-audit` is not supplied and `--mgf` is supplied
- `01a1_ms2_acquisition_gap/ms2_acquisition_gap_list.csv`
- `01a1_ms2_acquisition_gap/ms2_targeted_acquisition_top.csv`
- `01a1_ms2_acquisition_gap/ms2_acquisition_gap_summary.json`
- `01b_candidate_mgf_from_features/candidate_feature_spectra.mgf` when a raw feature universe is supplied
- `01c_targeted_eic_peak_evidence/eic_images_and_audit/eic_peak_image_audit.csv` and `01c_targeted_eic_peak_evidence/merged_feature_peak_evidence/feature_peak_evidence_audit.csv` when `--peak-evidence` is not supplied and `--mzml` is supplied
- `01c_peakview_manual_review_evidence/feature_peak_evidence_audit.csv` when `--peakview-review` is supplied and `--peak-evidence` is not supplied
- `02_candidate_to_feature_same_peak/candidate_to_feature_ms1_ms2_same_peak_audit.csv`
- `03_isotope_adduct_grouping/isotope_adduct_feature_groups.csv`
- `04_strict_same_peak_refinement/strict_same_peak_70_refined_manuscript_readiness.csv`
- `05_paper_gap_audit/paper_gap_audit.csv`
- `06_blank_qc_main_table_gate/final_master_blank_qc_gated.csv`
- `06b_human_like_candidate_review/human_like_reviewed_master.csv`
- `06b_human_like_candidate_review/human_like_candidate_decisions.csv`
- `06b_human_like_candidate_review/human_like_candidate_review_summary.json`
- `06b_human_like_candidate_review/candidate_cards/` when candidate rows exist
- `07_standard_priority_list/standard_priority_list.csv`
- `08_final_reporting_tables/manuscript_main_tentative.csv`
- `08_final_reporting_tables/supplementary_review.csv`
- `08_final_reporting_tables/do_not_report.csv`
- `08_final_reporting_tables/curation_gap_audit.csv`
- `09_final_table_image/final_reporting_table.png`
- `10_manuscript_text/manuscript_methods_results_draft.md`
- `final_master_evidence_table.csv` or the gated master table named in `final_pipeline_manifest.json`
- `final_count_ladder.csv`
- `final_pipeline_manifest.json`
- `99_postflight_strict_landing_audits/external_tool_landing/external_tool_landing/external_tool_landing_ledger.csv`
- `manual_target_false_negative_audit.csv` when manual/screenshot/literature targets exist
- `00_independent_full_raw_target_rescue\target_backsearch_audit.csv` when a full raw feature/MS2 universe exists

## Hard Gates

- Stop if `--agent-state` is missing, is not `entry_gate_passed_ready_for_conversion`, has `continue_allowed` other than true, lacks sample metadata, or does not point to the supplied entry manifest.
- Stop if `--entry-gate-manifest` is missing, is not `status=pass`, has `continue_allowed` other than true, lacks plant/part/anthocyanin-state/polarity fields, conflicts with `--polarity`, or was produced for a different `--raw-file`. The current CLI preserves `flower_state` only as a compatibility field for anthocyanin present/absent.
- Stop if the feature-first summary does not state `old_candidate_table_used_as_input=false`.
- Stop if the feature-MS2 link audit file is missing and no `--mgf` input was supplied to build it automatically.
- Stop if an accepted feature table and feature-MS2 link audit do not produce all three MS2 acquisition-gap artifacts.
- Stop if peak review is required and no accepted `--peak-evidence`, `--peakview-review`, or `--mzml` input exists to produce a current peak-review artifact.
- Stop if fresh screening, same-peak audit, isotope/adduct grouping, strict refinement, or the master table is missing.
- Do not report manuscript-main rows from `fresh_initial_screening_rows`.
- Do not report manuscript-main rows from `strict_ms1_ms2_same_peak_pass` alone.
- Promote a row to `manuscript_main_tentative_candidate` only when strict same-peak MS1/MS2, a specific compound name, diagnostic top-fragment support, strong public-library agreement, and usable peak review agree.
- Treat high cosine library matches with conflicting compound family/name as blockers.
- Treat SIRIUS output as evidence only when it is matched to the current feature by m/z and RT.
- Do not claim Level 1 without same-method standards.
- Every candidate row that remains in a manuscript-facing table must have row-level paper gap fields for missing standards, blank/QC, DAD/PDA, vendor XIC, and unresolved isomers.
- A manuscript-main row without blank/QC support must be demoted by `06_blank_qc_main_table_gate`.
- When standards, blank, or QC are absent, the final pipeline must still run `06b_human_like_candidate_review`. The allowed result language is conservative: `credible real peak`, `tentative annotation`, `family/isomer candidate`, `unknown feature`, or `do_not_report`. It must not claim Level 1, confirmed identity, background-clean status, or QC stability.
- The final pipeline must produce `07_standard_priority_list/standard_priority_list.csv` ranking compounds for authentic-standard follow-up.
- The final pipeline must produce `08_final_reporting_tables/manuscript_main_tentative.csv`, `08_final_reporting_tables/supplementary_review.csv`, `08_final_reporting_tables/do_not_report.csv`, and `08_final_reporting_tables/curation_gap_audit.csv`.
- The final pipeline must produce `09_final_table_image/final_reporting_table.png` and `10_manuscript_text/manuscript_methods_results_draft.md`.
- Do not claim human/manual coverage unless manual targets were passed through `--manual-targets`, back-searched against the raw feature universe, merged into the target union, and audited in `manual_target_false_negative_audit.csv`.
- Set final status to `blocked_manual_target_coverage_gap` when raw-recovered manual targets are absent from the final master table or present only as unnamed features.
- Do not treat the feature-first MSP input as the full discovery denominator when `--raw-feature-universe` exists. The full raw target-rescue audit is the recall backstop; strict feature/MS1-MS2 gates decide reporting tier after recovery.
- Do not call a step landed unless its artifact path is current, non-empty, and recorded in `final_pipeline_manifest.json`.
- Do not call the run complete when any required step is missing both an artifact and a recorded blocked status. Use `blocked_step_not_landed`.
- `final_pipeline_manifest.json` must contain `landing_ledger` and `landing_blockers`. `landing_ledger` must report each required artifact path, required flag, status, row count or `not_count_applicable`, and blocking reason. If `landing_blockers` is non-empty, final status must be `blocked_step_not_landed`.
- `final_pipeline_manifest.json` must contain `human_like_candidate_review` with row counts and call counts. `human_like_review_required_before_final_tables` must be true in `hard_gates`.
- `final_pipeline_manifest.json` must contain postflight method and workflow audits. If the postflight workflow gate has any blocked status, final status must be `blocked_postflight_workflow_gate`, even if the internal feature-first pipeline produced tables.
- `final_pipeline_manifest.json` must contain postflight external tool landing. ProteoWizard, SIRIUS, MZmine, and PeakView/SCIEX OS/Analyst must each have a current row in `external_tool_landing_ledger.csv` and route-level artifacts. Do not describe any one of these tools as used unless the row is `complete`, or `usable_partial` with artifacts merged only for the limited evidence role stated in the row. If the ledger is missing, a route row is missing, ProteoWizard is blocked, or `--peakview-required` is set and PeakView/SCIEX OS/Analyst is not `complete`, set final status to `blocked_postflight_external_tool_landing` unless a stricter workflow-gate blocker also applies.

## Standard Master Schema

Every final run must produce `final_master_evidence_table.csv` with these fields:

- `feature_id`
- `feature_group_id`
- `representative_feature_id`
- `rt_min`
- `precursor_mz`
- `adduct`
- `initial_annotation`
- `top_ms2_fragments`
- `same_peak_status`
- `refined_compound_name`
- `top3_ms2_fragments`
- `diagnostic_fragment_hits`
- `library_match_name`
- `library_cosine`
- `library_name_agreement`
- `literature_call`
- `sirius_formula`
- `peak_review_status`
- `manuscript_tier`
- `blockers`
- `missing_standard`
- `missing_blank_qc`
- `missing_dad_pda`
- `missing_vendor_xic`
- `isomer_unresolved`
- `paper_gap_summary`
- `blank_qc_gate_action`

## Reporting Consequence

Use `final_count_ladder.csv` for counts. Use `final_master_evidence_table.csv` for row-level reasoning. If the final manifest is absent, do not answer with a final count.
