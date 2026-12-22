# Strict Execution Enforcement

Use this file before any new analysis, rerun, manuscript-count answer, human/manual comparison, official-method comparison, or skill-quality audit. This file has priority over looser wording in older notes.

## Wording Policy

Execution gates must use hard words: `must`, `required`, `stop`, `block`, `demote`, `do_not_report`, `screening_only`, `complete`, `usable_partial`, or `blocked_*`.

Do not use `should`, `may`, `usually`, `when available`, `if available`, `recommended`, `try`, or `prefer` to define an execution gate. These words are allowed only in explanatory scientific context, historical notes, or optional second-layer exploration. If one of these words affects whether a row is promoted, counted, or called paper-ready, rewrite it as a hard gate.

Scientific uncertainty is allowed for identity wording. Execution uncertainty is not allowed. A compound identity can be tentative; the workflow state must be explicit.

## Artifact Status Policy

Every method, tool, or evidence layer must be classified as exactly one of:

- `complete`: required output files exist and are merged into the evidence chain.
- `usable_partial`: output exists and can support screening, demotion, row-level review, or prioritization, but cannot satisfy the full evidence claim.
- `blocked_missing_input`: required sample files, metadata, blank/QC, standards, PDA/DAD, or raw companion files are missing.
- `blocked_missing_artifact`: the tool was installed/prepared/attempted but did not write the required evidence artifact.
- `blocked_method_or_license`: method file, batch XML, trained model, account, license, GUI route, or export route is missing or blocked.
- `not_used_optional`: optional cross-check was not run and is not required for the current claim.

Installed software, login success, prepared commands, screenshots of installed programs, and failed attempts are not evidence unless an output artifact is written and merged.

## No Silent Skip Policy

For every rerun, disputed result, manuscript-count answer, or "why did this not run" audit, the workflow must create an execution ledger before the final answer. The ledger must list every required function from the active route, the expected artifact, the actual artifact path, and one status from the Artifact Status Policy. A function cannot be skipped because it is slow, inconvenient, GUI-based, or previously failed. If the full version is too expensive, run the required bounded or targeted version and record the full version as `usable_partial`, `blocked_method_or_license`, or `not_used_optional` according to the claim being made.

## 100% Landing Policy

Every required part must land as a current run artifact or a current blocked state before the workflow can call that part complete. A landed artifact must be a non-empty file written in the active analysis directory and consumed by a later evidence table, count ladder, audit, or manifest. A landed block must be a row in the execution ledger and workflow gate manifest with one of the approved `blocked_*`, `usable_partial`, or `not_used_optional` statuses.

The following do not count as landed: installed software, remembered prior outputs, planned commands, copied screenshots that are not linked to row-level evidence, GUI windows, login success, API discovery, old result folders from a different run, or assistant prose.

If any required part lacks a landed artifact or landed block, set workflow status to `blocked_step_not_landed`, stop final-count and paper-ready wording, and list the missing part before any summary.

Required rerun functions for plant LC-MS/MS qualitative analysis:

1. route inference;
2. raw conversion and conversion audit;
3. high-recall target set and independent candidate universe;
4. feature table route from MS-DIAL, MZmine, vendor export, OpenMS/XCMS, or explicit blocked state;
5. feature-to-MS2 linkage audit;
6. MS2 acquisition-gap list and bounded targeted-MS2 queue for every accepted feature table;
7. candidate-to-feature same-peak audit;
8. targeted EIC/PeakView/surrogate peak-review package for the active candidate table;
9. precursor/adduct and MS1-MS2 identity consistency audits;
10. plant/tissue plausibility and peak/coelution/isomer gates;
11. candidate count ladder and curation-gap audit;
12. tool integration gap diagnosis;
13. method execution completeness audit;
14. workflow gate manifest.

The general-install desktop route must use OpenMS MS1 feature detection when no accepted external feature table is supplied. MGF rule screening is a legacy `screening_only` fallback and must not claim a formal feature table. Targeted EIC rescue can recover feature-detector misses into supplementary review, but cannot satisfy strict MS1-MS2 same-feature linkage when same-RT MS2 is absent.

If any required function does not produce its expected artifact, stop paper-ready wording and report the exact blocked or partial state. Do not wait for the user to ask whether it ran.

## Final Reporting Stop Rule

Do not answer a final count, paper-ready count, official-completeness score, or human-comparison result unless these artifacts exist or have explicit blocked states:

1. `analysis_route.json`.
2. raw conversion/QA audit, or explicit raw-read block.
3. high-recall target set for unfamiliar, plant-specific, or disputed datasets.
4. independent raw candidate universe before reference-table comparison.
5. target back-search audit when manual/literature/screenshot targets exist.
6. feature table or explicit feature-table blocked state.
7. feature-level MS1-MS2 linkage audit and candidate-to-feature same-peak audit for feature-table, MGF-derived candidate, or peak-first claims.
8. `ms2_acquisition_gap_list.csv`, `ms2_targeted_acquisition_top.csv`, and `ms2_acquisition_gap_summary.json` for every accepted chromatographic feature table.
9. EIC/PeakView/surrogate peak-review artifact for manuscript-main or disputed peaks; when PeakView is requested or claimed, candidate-level XIC export, screenshot, or filled PeakView/manual review is required, and TIC-only export is `usable_partial`.
10. candidate evidence matrix built from the high-recall/open-discovery union.
11. precursor/adduct audit and MS1-MS2 identity consistency audit.
12. plant/tissue plausibility gate for plant samples.
13. peak/coelution/isomer gate before exact-name promotion.
14. candidate count ladder.
15. curation-gap audit.
16. workflow gate manifest.
17. `substance_reference_evidence.csv` after peak/MS2 linkage, with PubChem entity state, experimental-library state, and literature-evidence state preserved into the final master table and count ladder.

If any required item is missing, report `screening_only` or the exact `blocked_*` state. Do not call the result final or paper-ready.

For `strict_final_tables`, a single formatted review table is not enough. The gate must find all three final-output categories before final manuscript-style reporting is allowed: a main/manuscript-main table, a supplementary/review table, and a do-not-report table. If any category is missing, set `blocked_final_tables_missing`.

## Missing Evidence Policy

Missing support evidence must be visible, not silently omitted:

- no standards -> no Level 1 confirmation.
- no blank -> no background-clean claim.
- no QC/replicates -> no reproducibility/CV-filtered claim.
- no PDA/DAD -> lambda max must be blank or `-`; no measured UV claim.
- no feature table or EIC/PeakView artifact -> no manuscript-main peak claim.
- no candidate-to-feature same-peak audit -> no row-level manuscript-main claim.
- PeakView TIC-only export without candidate XIC/manual review -> PeakView is `usable_partial`, not `complete`.
- SCIEX/MZmine WIFF2 API class discovery, XIC Manager manuals, installed DLLs, and running PeakView windows are availability evidence only. They are not vendor peak evidence.
- SCIEX/MZmine no-GUI vendor route is `complete` only when a non-empty candidate-level `vendor_xic_export.csv` or equivalent TIC/XIC/MS1/MS2 export exists and is merged into the evidence chain.
- Analyst COM route is `complete` only when `analyst_com_vendor_probe.json` reports `complete_candidate_xic_export` and the candidate-level XIC export is non-empty and validated. A validated TIC-only export is `usable_partial_tic_only_candidate_xic_blocked`; it proves raw opening/global chromatogram export only and must not satisfy the PeakView candidate-review gate.
- If `Clearcore2.SampleData.DataAccessApi.exe` reports `The provided license file does not exist` or `_mzmine.license` is missing, set `vendor_route_status=blocked_method_or_license` and use targeted mzML EIC as the landed surrogate route.
- SCIEX MS Data Converter counts as landed only when `sciex_ms_data_converter_probe.json` reports `complete_conversion_artifact_written` and the named mzML is non-empty for the active raw file. Converter detection, installer extraction, help text, or logs without a generated mzML are availability or failure evidence only. The converter is a raw-conversion route; it is not candidate-level PeakView/XIC review.
- no SIRIUS summary CSV -> no SIRIUS evidence.
- no trained Spec2Vec/MS2DeepScore model -> no ML similarity score.

Final tables must keep the column, fill it with `-` or `not_available`, and record the blocked claim.

## Main-Table Hard Gate

A row can enter `manuscript_main_tentative` only when all conditions are true:

1. route matches plant/sample, real plant part, anthocyanin state, and polarity.
2. raw QA is pass or warning with no fatal MS1/MS2 linkage block.
3. a chromatographic feature or EIC/PeakView/surrogate peak-reality artifact exists.
4. MS2 is linked to the same feature by precursor m/z and RT in both the feature-level link audit and the candidate-to-feature same-peak audit; off-apex, missing, weak, or ambiguous links are demoted.
5. precursor/adduct/polarity consistency passes at the declared tolerance.
6. diagnostic MS2 or experimental library evidence supports the conservative class/name.
7. peak/coelution/isomer gate does not mark the row as fatal or unresolved exact-name conflict.
8. plant/tissue plausibility is `moderate` or `strong`, or a clear raw-data reason keeps it in review.

Rows failing any condition must move to supplementary review or do-not-report. External databases, PubChem CIDs, SIRIUS predictions, literature occurrence, or a manual table cannot override a failed raw peak or failed MS1-MS2 linkage.

## Substance Reference Order

The identity-reference chain must execute only after chromatographic feature detection and feature-to-MS2 linkage have landed. Its order is candidate generation, configured experimental MS/MS library matching, exact-name/CID PubChem resolution, bounded literature discovery, then conservative identity/reference closure. A missing local MassBank/GNPS/MoNA-style library must land as `blocked_missing_input`; it must remain visible in the ledger and must not block upstream peak discovery. PubChem and literature must never create a feature, repair an MS1-MS2 link, or promote a failed same-peak row.

## Strictness Audit

After editing this skill, run:

```powershell
python {SKILL_DIR}\scripts\audit_skill_strictness.py --skill-dir {SKILL_DIR} --out-dir <audit_out>
```

The audit must produce `skill_strictness_audit.csv` and `skill_strictness_summary.json`. Disallowed findings in `SKILL.md`, `analysis_execution_contract_v3.md`, `lcmsms_workflow_v2.md`, `feature_linkage_eic_hardening_protocol.md`, or `skill_quality_standards.md` must be fixed before claiming the skill is strict.

