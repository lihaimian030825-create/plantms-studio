---
name: blue-honeysuckle-ms-analysis
description: Analyze plant and fruit LC-MS/MS qualitative data from raw files with mandatory sample-intake gates, raw-evidence-first discovery, feature/MS1-MS2/EIC audits, conservative identification tiers, PeakView/SIRIUS/MZmine/ProteoWizard integration, and manuscript/review outputs. Use for new raw-data analysis, reruns, disputed identifications, PeakView validation, manual-result comparison, workflow audits, or improvements to this LC-MS/MS skill.
---

# Plant LC-MS/MS Execution Agent

Use this skill as an execution Agent backed by deterministic scripts. Preserve two separate responsibilities:

- The Agent collects context, selects routes, handles blocked tools, and explains evidence.
- Scripts enforce entry gates, execute repeatable analysis, and write auditable artifacts.

Never replace a failed program gate with prose reasoning.

## Authority

Use this conflict order:

1. Current raw evidence and current-run artifacts.
2. `references/strict_execution_enforcement.md`.
3. `references/final_pipeline_contract_v1.md`.
4. `references/analysis_execution_contract_v3.md`.
5. `references/agent_deterministic_boundary_contract.md`.
6. Task-specific references listed below.
7. This file.

Use placeholders instead of machine paths:

- `{SKILL_DIR}`: this skill directory.
- `{PROJECT_DIR}`: active workspace.
- `{ANALYSIS_DIR}`: current sample analysis directory.
- `{TOOLS_DIR}`: local software/tools directory.
- `{PYTHON}`: active Python executable.

## Mandatory Intake

For every new raw dataset, collect all of:

- plant/species or stable plant code;
- plant part;
- anthocyanin state: present or absent (transported as legacy `flower` / `nonflower` values until the CLI schema is migrated);
- `POS` or `NEG`;
- raw file;
- matching `.wiff.scan` companion for SCIEX WIFF.

If any field is missing, run only the Agent intake controller. It must write `lcmsms_agent_state.json` with `status=blocked_missing_sample_metadata`, then stop. Do not convert, preflight software, extract features, annotate compounds, or generate tables.

If a non-English plant name is not in the Agent alias table, stop with `blocked_invalid_sample_metadata` and ask for a stable ASCII plant code or an alias-table update. Do not replace an unknown plant name with a generic placeholder such as `plant_sample`.

```powershell
{PYTHON} {SKILL_DIR}\scripts\run_lcmsms_analysis_agent.py `
  --raw-file <sample.wiff> `
  --raw-scan-file <sample.wiff.scan> `
  --plant <plant> `
  --plant-part <part> `
  --flower-state <flower_for_anthocyanin_present_or_nonflower_for_absent> `
  --polarity <POS_or_NEG> `
  --out-dir <analysis_dir>
```

Continue only when:

- `lcmsms_agent_state.json` says `entry_gate_passed_ready_for_conversion`;
- `00_strict_entry_gate/strict_entry_gate_manifest.json` says `status=pass`;
- `continue_allowed=true`;
- `analysis_route.json` contains plant, real plant part, anthocyanin state, and polarity.

Do not hand-edit a blocked manifest into a pass.

## Required Reading

Before every new analysis, rerun, manual comparison, manuscript-count answer, or workflow audit, read:

- `references/strict_execution_enforcement.md`
- `references/analysis_execution_contract_v3.md`

Also read:

- Full rerun or disputed result: `references/final_pipeline_contract_v1.md`
- Unknown/generalization challenge: `references/generalization_protocol_v4.md`
- Peak, EIC, MS1-MS2, or PeakView problem: `references/feature_linkage_eic_hardening_protocol.md`
- Tissue and plant routing: `references/tissue_matrix_routing.md`
- Compound naming/promotion: `references/compound_class_msms_rules.md`
- Skill improvement: `references/skill_quality_standards.md`
- Product or paper positioning: `references/agent_product_paper_positioning.md`
- Accuracy improvement or human-gap diagnosis: `references/accuracy_gap_closure_plan.md`
- Software/parser/scoring changes: `references/computational_ms_tooling.md`
- Agent/skill/software boundary or deterministic execution criticism: `references/agent_deterministic_boundary_contract.md`
- Literature intake: `references/user_literature_intake_workflow.md`
- Detailed command not covered by the contracts above: `references/full_operating_manual.md`

For citrus/citron, sea buckthorn, blue honeysuckle, Physalis, mulberry, jaboticaba, or cranberry, also read:

- `references/plant_specific_lcmsms_rules.md`
- `references/plant_tissue_priority_rules.md`
- matching rows from `references/plant_literature_targets.csv`

## Core Workflow

Run the workflow in this order:

1. Pass mandatory intake and strict entry gate.
2. Convert raw data to mzML and MGF; audit both outputs.
3. Infer the route again from raw scan metadata.
4. Run external-tool preflight.
5. Detect MS1 chromatographic features with an accepted vendor table, MS-DIAL, MZmine, or OpenMS; then link MS2 and retain every usable linked feature before annotation.
   When a current DAD/PDA chromatogram and selected wavelengths are supplied, detect DAD peaks independently at those wavelengths, retain every coeluting MS1 feature in the RT window, and link each retained MS1 feature to all passing MS2 scans. Without the chromatogram, land `blocked_missing_input`; a UI wavelength alone did not participate in analysis.
   For SCIEX WIFF on Windows, the desktop must first run `scripts/run_analyst_com_dad_export.py` after the strict intake gate. This route calls registered 32-bit Analyst COM in the background and must write `dad_chromatogram.csv`, `dad_auto_export_manifest.json`, and `dad_auto_export_status.csv`. Automatic mouse or PeakView GUI control is forbidden for the normal DAD route. If COM is unavailable, accept an explicit user-supplied DAD CSV or land `blocked_method_or_license`; never silently substitute TWC for a selected wavelength.
   When the desktop feature-detection checkpoint is selected, run `scripts/build_feature_detection_overview.py` after the feature table lands and before MS2 linkage. The desktop must enter `paused_review`, preserve the feature table, manifest, large overview image, and interval review queue, and wait for local user approval. A parameterized rerun must write a new revision directory instead of overwriting the previous feature table. Approval accepts the feature table for downstream deterministic linkage only; it never confirms a compound identity.
6. Add plant/literature/manual targets as back-search inputs, never as ground truth.
7. Link features to MS2 and audit candidate-to-feature same-peak evidence.
   When the desktop feature-to-MS2 checkpoint is selected, run `scripts/build_ms1_ms2_linkage_overview.py` immediately after `feature_mgf_ms2_link_audit.csv` lands. The desktop must enter `paused_review`, preserve the accepted feature table, linkage audit, large RT/link-error overview, and bounded ambiguity queue, then wait for local approval. A parameterized rerun must write a new revision directory. Approval accepts only the deterministic linkage audit; it never repairs an ambiguous link or identifies a compound.
8. Write `ms2_acquisition_gap_list.csv` and a bounded targeted-MS2 queue for chromatographic features without usable linked MS2; this is a next-run acquisition artifact, never an identity result.
9. Produce EIC/PeakView/surrogate peak evidence.
10. After peak and MS2 linkage land, match configured experimental MS/MS libraries, assign conservative candidates, resolve exact named candidates through PubChem, discover candidate literature, and write `substance_reference_evidence.csv` before scientific promotion gates.
    When the desktop identity-evidence checkpoint is selected, run the final orchestrator with `--stop-after identity_evidence`, then run `scripts/build_identity_evidence_overview.py`. The checkpoint must state `scientific_gates_executed=false`, show bounded high/medium evidence candidates and blockers, and wait for local approval before precursor/adduct, identity-consistency, blank/QC, human-like review, or final-reporting gates execute. Approval permits those deterministic gates to run; it never promotes or confirms a candidate.
11. Run precursor/adduct, MS1-MS2 identity, plant/tissue, coelution, isomer, blank/QC, and human-like review gates.
12. Produce main, supplementary, do-not-report, count-ladder, and curation-gap outputs.
13. Run postflight external-tool, method-completeness, workflow-gate, and script-role audits.

For a target missed by the accepted feature detector, run targeted mzML EIC rescue. Only `local_peak_pass` and `local_peak_review` rows can enter supplementary review. Rescue rows without a verified same-RT MS2 link must state `targeted_eic_peak_present_ms2_not_linked_review` and must never enter manuscript main.

Installed or opened software is not evidence. A route counts only when it writes a non-empty current artifact and that artifact is merged, or when the ledger records an approved `blocked_*`, `usable_partial`, or `not_used_optional` state.

## Agent Boundary

For an embedded LLM or desktop AI Agent, also read `references/ai_agent_orchestration_contract.md`. Keep model context redacted and tool access allowlisted; an AI response must never replace a deterministic artifact or override a hard gate.

The Agent role is limited to route ordering, missing-input requests, blocked-tool diagnosis, literature-target import, and evidence explanation. The Agent must not invent or override deterministic scientific outputs.

When `run_status=paused_review`, the active checkpoint is a local user gate. The AI Agent must expose no downstream execution action. Feature-table approval, feature-to-MS2 linkage approval, and identity-evidence approval have distinct scopes and must never be translated into compound confirmation.

The following decisions must be made only by scripts, validated external-tool exports, or rule-gate artifacts:

- chromatographic peak detection, peak apex, peak area, and peak boundaries;
- feature table acceptance;
- MS1-MS2 same-feature linkage;
- EIC/PeakView/surrogate peak-reality status;
- precursor, adduct, polarity, and ppm/Da consistency;
- MS2 similarity, diagnostic-fragment, neutral-loss, and library evidence scoring;
- SIRIUS/public-library evidence acceptance;
- candidate promotion to manuscript-main, supplementary review, or do-not-report;
- Level 1/confirmed blocking when same-method standards are absent.

If any deterministic layer cannot write its required artifact, the workflow must land an approved `blocked_*`, `usable_partial`, or `not_used_optional` state in the active manifest and ledger. Assistant prose, screenshots of opened software, remembered outputs, or "AI judgment" must never satisfy these gates.

## Final Pipeline

Every full or disputed run must use the final orchestrator and the passing entry manifest:

```powershell
{PYTHON} {SKILL_DIR}\scripts\run_final_lcmsms_pipeline.py `
  --analysis-dir <analysis_dir> `
  --out-dir <analysis_dir\final_pipeline_v1> `
  --agent-state <analysis_dir\lcmsms_agent_state.json> `
  --entry-gate-manifest <analysis_dir\00_strict_entry_gate\strict_entry_gate_manifest.json> `
  --raw-file <sample.wiff> `
  --mdmsp <sample.mdmsp> `
  --polarity <POS_or_NEG> `
  --mgf <sample_ms2.mgf> `
  --mzml <sample.mzML>
```

Add current evidence inputs only when they exist. Use `--peakview-required` whenever the user requests PeakView/vendor evidence, disputes peak reality, or requires every strict step.

The final pipeline must reject:

- missing or blocked entry manifest;
- missing or blocked Agent state;
- Agent-state/entry-manifest mismatch;
- entry-manifest/raw-file mismatch;
- missing route fields;
- entry-manifest/pipeline polarity conflicts;
- missing required current artifacts;
- manual targets without raw back-search;
- final tables that bypass human-like review;
- postflight workflow blockers.

Use `final_pipeline_manifest.json`, `final_count_ladder.csv`, and `final_master_evidence_table.csv` as final authorities. Do not report a final or paper-ready count when the manifest contains landing or postflight blockers.

## Identification Rules

- Raw peak evidence controls over database names.
- An MGF spectrum is not a chromatographic peak.
- Exact names require precursor/adduct/polarity consistency and diagnostic MS2 support.
- MS1 and MS2 must link to the same feature by m/z and RT.
- Separate RT peaks remain separate possible isomers.
- SIRIUS, PubChem, libraries, and literature support candidates; none alone confirms identity.
- Level 1/confirmed identity requires same-method authentic standards.
- Without blank/QC, do not claim background-clean or QC-stable.
- Without PDA/DAD, keep lambda max blank or `-`.
- Without standards, blank, or QC, continue conservative qualitative analysis and use only: `credible real peak`, `tentative annotation`, `family/isomer candidate`, `unknown feature`, or `do_not_report`.

PubChem local cache discipline:

- Use `scripts/build_pubchem_local_cache.py` for project-level PubChem CID/property/MS-section caching.
- PubChem local cache is database support only; it is not current-sample evidence unless linked to the current feature's MS1/MS2/EIC evidence by downstream gates.
- Offline cache hits must preserve `pubchem_local_cache_db`, `pubchem_cid`, and cache status columns so stale or missing entries remain visible.
- A full PubChem mirror is optional infrastructure and must be distinguished from the project-level SQLite cache.
- Query only exact named or explicit-CID candidates. Unknown features and unresolved family/isomer labels must not be forced onto a single PubChem CID.
- An exact candidate name without a PubChem entity or strong experimental MS/MS library reference must be demoted to an isomer/family candidate.
- CrossRef/PubMed discovery metadata is not chemical identity evidence until plant, tissue, ion mode, precursor, fragments, RT, and confirmation method are extracted into a current artifact.

Experimental spectral-library discipline:

- Import local MGF/MSP libraries through `scripts/manage_spectral_library.py`; preserve the original file, normalized MGF, source/version/license note, spectrum counts, and SHA-256 catalog.
- A cataloged library is configuration only. It becomes current-sample evidence only after `match_public_mgf_library.py` writes non-empty feature-linked matches that are merged downstream.
- Invalid libraries without a precursor and at least three fragment peaks must be rejected with `blocked_missing_or_invalid_library_input`.
- `resources/identity_release_policy_v1.json` is the release authority for public-library exact-name promotion. The final orchestrator must pass it to candidate assignment and list it in the execution ledger.
- When that policy has `thresholds_frozen=false` or `exact_name_promotion_enabled=false`, a public-library hit remains a formula/structure/isomer screening candidate. The matched library name stays visible only in audit columns and must not become the displayed conservative identity.
- A policy can enable exact tentative public-library names only after independent blind precision and recall both meet the versioned release gates. Editing the policy without a passing benchmark artifact is forbidden.

Literature-MS release maintenance:

- Build DOI/title discovery metadata with `scripts/build_literature_corpus.py`; metadata is never identity evidence.
- Harvest open full-text table rows with `scripts/harvest_open_literature_ms_evidence.py`; require DOI, compound name,
  precursor m/z, and explicit MS2 product ions, and preserve table-level provenance and commercial-use state.
- Reject fragment-voltage/collision-energy columns and formula/precursor conflicts before packaging the literature
  evidence resource.
- Match literature evidence to current features only with `scripts/match_feature_literature_ms_evidence.py`; require
  current precursor agreement and at least one shared MS2 fragment. A literature match remains tentative support.
- Import institutionally accessed or non-redistributable tables with
  `scripts/build_private_literature_ms_library.py` into the user's configured knowledge-base directory only. Join
  them at run time with `--private-literature-ms-evidence`; private rows must never enter `skill/resources` or a
  distributable installer.
- Batch-scan user-saved HTML/XML full text and structured CSV/TSV tables with
  `scripts/scan_local_literature_ms_tables.py`. The scanner must write a per-file admission manifest and a rejection
  table; a row without a valid DOI, name, precursor, and lower-mass MS2 product ion must not enter the private library.
- For an audited publisher-page batch, download only manifest-listed supplementary attachments with
  `scripts/download_literature_supplements.py`, then normalize those attachments with
  `scripts/normalize_literature_supplements.py`. The downloader must preserve DOI, source URL, SHA-256, and private
  distribution state. The normalizer must separate structured HTML/XML inputs from bounded PDF/TXT AI inputs and
  must leave blocked/image-only files visible. Pass the current article and normalization manifests to
  `scripts/scan_local_literature_ms_tables.py`; do not recursively rescan stale files from earlier batches.
- The desktop literature sidecar may send only bounded candidate table snippets from user-selected PDF/TXT/MD after
  explicit confirmation. Its extraction model writes staged candidate rows only; deterministic private-library
  admission remains mandatory. Raw spectra, credentials, full result tables, and private full text must never enter
  the model context or distributable installer.
- Before each full analysis, the desktop must write `private_literature_integration.json`. When an admitted private
  library exists, the artifact must preserve its row count, DOI count, SHA-256, extraction model and source manifest,
  and the final pipeline must merge it with the public literature resource before feature-level matching. The result
  UI must report public/private row counts and current-feature match counts; a DOI remains row-level support only.
- Every admitted public or private literature library must run
  `scripts/audit_literature_extraction_quality.py`. The audit must keep deterministic row validity, cited-source
  DOI/name/MS1/MS2 agreement, deterministic extractor replay, and independent gold-standard precision/recall as
  separate metrics. Automatic gate pass rate and extractor self-replay must never be labeled extraction accuracy.
- Model extraction changes must be benchmarked with `scripts/benchmark_literature_ai_extraction.py` against bounded
  source-verified table snippets. The benchmark must report field-level rates, core DOI/name/MS1/MS2 exact rate,
  full-field rate, cache hits, model calls, and escalation calls. It must not be described as compound-identification
  accuracy or activity-prediction accuracy.

## Product And Paper Stance

This skill is an evidence-grounded plant LC-MS/MS annotation Agent backed by deterministic scripts. It is not an automatic compound-confirmation engine.

Commercial or paper-facing claims must use the wording in `references/agent_product_paper_positioning.md`. A software product is limited to candidate discovery, evidence audit, missing-evidence disclosure, and manual-review prioritization. It must not sell confirmed identity without standards and controls.

For skill maintenance, run `scripts/build_script_role_catalog.py` and use the generated catalog before deleting or merging scripts. A script that is inactive in one dataset is not automatically useless; it is removable only after the catalog shows no active trigger, no required artifact, and no release or paper role.

Before any script consolidation or deletion, run `scripts/build_script_value_audit.py` with current manifests, desktop run records, and fixed benchmark summaries. Compilation, `--help`, documentation references, and one successful invocation do not prove accuracy value. Automatic archive requires no current consumer and evidence from at least three independent raw datasets; otherwise keep the script or mark it for merge review.

Public spectral-library release maintenance must use these auditable commands:

```powershell
{PYTHON} {SKILL_DIR}\scripts\install_massbank_public_library.py --library-dir <library_dir> --out-dir <install_audit> --max-records 600 --download-workers 6
{PYTHON} {SKILL_DIR}\devtools\benchmark_public_spectral_library.py --library <validated_library.mgf> --out-dir <blind_benchmark> --minimum-calibration-precision 0.90 --minimum-blind-recall 0.25
{PYTHON} {SKILL_DIR}\scripts\build_identity_release_audit.py --public-benchmark <public_spectral_benchmark_report.json> --release-policy {SKILL_DIR}\resources\identity_release_policy_v1.json --out-dir <identity_release_audit>
```

The installer must retain only commercially compatible per-record licenses and write progress, source, attribution, and catalog artifacts. The benchmark must isolate chemical structures across development/calibration/blind query splits. The release audit must fail when the benchmark metrics and release policy disagree.

## External Tools

Run `scripts/preflight_analysis_toolchain.py` before claiming ProteoWizard, MZmine, SIRIUS, or PeakView/SCIEX OS/Analyst was used.

- ProteoWizard: conversion is complete only after raw conversion and QA artifacts pass.
- MZmine: complete only after a validated batch writes feature evidence.
- SIRIUS: complete only after login/license/terms preflight and summary CSV output.
- PeakView: complete only with candidate-level XIC/MS1/MS2 export, screenshot, or filled review rows.
- SCIEX selected-wavelength DAD: complete only when the background Analyst COM route or an explicit user CSV writes a non-empty selected-wavelength chromatogram that is consumed by the DAD peak/MS1/MS2 audits. Opened PeakView windows, GUI automation, and TWC-only mzML output do not satisfy this route.
- mzML-derived EIC or PeakView surrogate is `usable_partial`, not vendor completion.
- TIC-only vendor export is `usable_partial`, not candidate-level PeakView evidence.

MZmine formal batch discipline:

- Use `scripts/prepare_mzmine_formal_batch.py` to render a route-specific batch only from a validated MZmine template exported by MZmine or approved for the release.
- The script selects a parameter profile and replaces template tokens only when a validated template is supplied; it must not invent a MZmine module XML from prose.
- `ready_formal_mzmine_batch` means the rendered template is syntactically valid and ready to run; MZmine evidence still counts only after the batch writes a non-empty feature table and the table is linked to MS2.
- `blocked_missing_validated_mzmine_batch_template` is a correct stop state, not a failure to be hidden.

For GUI PeakView work, first prepare targets and run the automation probe. Validate one candidate XIC export before scaling. If it fails, record the exact block and retain targeted mzML EIC as the conservative fallback.

PeakView GUI automation must attempt candidate-level `File > Export > Data as Text...` after each generated XIC unless the run explicitly records a skip flag. A non-empty validated text export is the preferred PeakView completion artifact; screenshots remain an accepted candidate-level fallback only when the text export route records `blocked_*` or `usable_partial`.

## Manual And Literature Inputs

Treat manual, senior-student, supervisor, screenshot, and literature tables as audit targets. Build independent discovery first. Then:

- convert every supplied row into a unique target;
- back-search the raw feature universe;
- merge recovered/conflict rows into review;
- produce `manual_target_false_negative_audit.csv`;
- produce beyond-manual candidates;
- block completeness when raw-recovered manual targets are absent or unnamed in the final master table.

Never optimize the primary result to reproduce a human table.

For every disputed manual/senior-target accuracy comparison, run
`devtools/build_manual_target_accuracy_benchmark.py` after the final pipeline.
Its row-level CSV must separate OpenMS peak detection, strict same-feature
MS1-MS2 linkage, diagnostic-fragment recovery, targeted-EIC rescue, family
agreement, exact-name agreement, unresolved MGF-only evidence, and explicit
evidence-gap demotions. Manual-name agreement is an audit metric, never Level 1
confirmation or permission to override current raw evidence.

### Target back-search RT discipline

`scripts/target_backsearch_raw_features.py` must not promote a same-m/z feature whose RT is grossly distant from the target RT as that target's representative. A precursor-m/z match in a crowded MGF universe routinely collides with unrelated co-isobaric features tens of minutes away. The script applies `--rt-hard-window-min` (default `2.0`): inside the RT tolerance is a normal match, inside the hard window is `target_found_rt_shift_review`, and beyond the hard window the call must be `target_not_found_in_rt_window`, not a recovered hit. Ranking is RT-aware: features inside the RT tolerance rank before hard-window features, which rank before any grossly RT-distant collision. Raise `--rt-hard-window-min` only when RT is genuinely uncalibrated, and record the reason.

### Manual-target evidence merge into the master table

After the RT-hardened back-search, recovered manual/senior/literature targets must be flowed into the gated master table with `scripts/merge_manual_target_evidence_into_master.py` so named evidence is not lost and `literature_or_manual_target_present` is set truthfully:

```powershell
{PYTHON} {SKILL_DIR}\scripts\merge_manual_target_evidence_into_master.py `
  --master <final_master_blank_qc_gated.csv> `
  --backsearch-audit <target_backsearch_audit.csv> `
  --out-dir <analysis\manual_target_evidence_merge>
```

This is a naming/evidence promotion only. It must never force a row into `manuscript_main_tentative`. When the master row peak link is review-grade, the merge sets `manual_target_promotion_readiness=supplementary_named_pending_feature_table_or_eic`, so the row carries a conservative family/isomer name in supplementary review while still honoring the peak-first hard gate. A recovered target that has no matching master row is reported in `recovered_targets_not_matched_into_master`; treat that list as a feature-table/candidate-universe gap, not a naming gap.

### Beyond-manual gate is non-fatal

`beyond_manual_candidates` is a coverage-enhancement claim, not a base deliverable. When it is missing, the workflow gate must emit `warn_beyond_manual_candidates_missing` (non-fatal) and set `beyond_reference_coverage_claim_allowed=false`; it must not zero the main/supplementary/do-not-report tables. The base manuscript tables stay gated by peak reality, MS1-MS2 linkage, precursor/adduct consistency, and the other hard gates, never by the absence of beyond-manual candidates.

The final orchestrator and workflow gate must auto-detect current analysis CSV inputs whose filenames indicate manual, senior-student, screenshot, supervisor, or user targets and whose headers contain both a compound/name field and a precursor m/z field. Auto-detected target inputs must trigger the same mandatory back-search, target-union, false-negative audit, beyond-manual audit, and final-reporting block as explicit `--manual-targets`. Do not allow `manual_targets_present=false` when such a target file exists in the current analysis directory.

## Quality Verification

After modifying this skill, run:

```powershell
{PYTHON} {SKILL_DIR}\scripts\audit_skill_strictness.py --skill-dir {SKILL_DIR} --out-dir <strictness_audit>
{PYTHON} {SKILL_DIR}\scripts\audit_skill_scripts.py --skill-dir {SKILL_DIR} --out-dir <script_audit>
{PYTHON} {SKILL_DIR}\scripts\build_script_role_catalog.py --skill-dir {SKILL_DIR} --out-dir <script_role_catalog>
{PYTHON} {SKILL_DIR}\scripts\build_script_value_audit.py --skill-dir {SKILL_DIR} --project-dir {PROJECT_DIR} --final-manifest <final_pipeline_manifest.json> --run-record <plantms_agent_run.json> --benchmark-summary <manual_target_accuracy_summary.json> --out-dir <script_value_audit>
{PYTHON} -m unittest discover -s {SKILL_DIR}\tests -p "test_*.py" -v
```

Do not claim the skill is finished when:

- strictness has critical disallowed findings;
- any script fails compilation/help checks;
- orphan scripts exist;
- script-role catalog is missing for a script deletion or consolidation claim;
- Agent intake tests fail;
- entry-manifest polarity-conflict tests fail.
