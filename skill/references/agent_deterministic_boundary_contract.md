# Agent and Deterministic Boundary Contract

Use this contract when designing the desktop software, dividing work between agents and scripts, or responding to criticism that the workflow is "AI thinking" instead of reproducible LC-MS/MS analysis.

## Non-Negotiable Boundary

The product is an Agent-controlled deterministic evidence pipeline. It is not an AI-only identifier.

Agents are limited to choosing what to run next and explaining what happened. Agents cannot replace computational mass-spectrometry outputs, vendor exports, or rule gates.

## Allowed Agent Decisions

Allowed Agent tasks:

- collect plant, real plant part, anthocyanin state, polarity, raw-file, and companion-file metadata;
- choose the next configured route from the route graph;
- detect that MZmine, MS-DIAL, SIRIUS, ProteoWizard, or PeakView is blocked;
- choose a declared fallback route when the preferred route lands a blocked state;
- import literature, senior/manual targets, screenshot targets, and knowledge-base targets as search targets;
- prioritize rows for manual or PeakView review;
- summarize why a row is tentative, review-only, or do-not-report.

Every Agent decision that changes the run must be written to a current JSON/CSV artifact in the analysis directory.

## Forbidden Agent Decisions

Agents must not decide these by prose, memory, or visual intuition:

- whether a chromatographic peak exists;
- peak apex retention time;
- peak start/end boundary;
- peak area;
- feature-table validity;
- MS1-MS2 same-peak status;
- EIC/PeakView peak-review pass/fail status;
- precursor/adduct/polarity consistency;
- MS2 similarity or diagnostic-fragment score;
- whether SIRIUS, PubChem, or a public library supports the current feature;
- whether a row enters manuscript-main;
- whether an identity is confirmed or Level 1.

For literature scanning, an Agent or small extraction model may locate candidate table text and map explicit fields.
It must not admit a literature row, repair a missing DOI/precursor/product ion, or convert literature occurrence into
current-sample identity evidence. Deterministic private-library admission and current-feature matching own those
decisions.

These must come from scripts, validated external-tool exports, or rule-gate outputs.

## No Failed Route Policy

External-tool blocking conditions include missing method files, licenses, accounts, GUI exports, or input files. The workflow must not leave those conditions unresolved.

Each route must end in exactly one landed state:

- `complete`: required current artifact exists, is non-empty, and is merged downstream;
- `usable_partial`: bounded artifact exists and supports only the explicitly limited claim;
- `blocked_missing_input`: required user/data input is missing;
- `blocked_missing_artifact`: the route ran or was prepared but did not produce the required artifact;
- `blocked_method_or_license`: method, batch XML, project file, account, license, GUI route, or export route is unavailable;
- `not_used_optional`: the route is optional for the current claim and was not run.

Unhandled failure, silent skip, and AI-prose replacement are invalid states.

## Three-Layer Peak-Finding Ownership

Layer 1: Global feature detection Agent

- Agent responsibility: choose MZmine, MS-DIAL, vendor, OpenMS/XCMS, or blocked route based on available configured artifacts.
- Deterministic responsibility: produce accepted feature table, feature QC, and feature-to-MS2 linkage audit.
- Forbidden: report MGF-only spectra as real chromatographic peaks.

SCIEX DAD/PDA source layer:

- Agent responsibility: request selected wavelengths and choose the registered background Analyst COM route or an explicit user-supplied CSV.
- Deterministic responsibility: `run_analyst_com_dad_export.py` writes validated XWC traces, a merged chromatogram, and a route manifest before DAD peak detection.
- Forbidden: automatic mouse control, an opened PeakView window, TWC-only output, or a wavelength value stored only in UI state.

Layer 2: Targeted EIC back-search Agent

- Agent responsibility: build the target queue from manual, literature, screenshot, knowledge-base, and high-priority unknown targets.
- Deterministic responsibility: extract mzML/PeakView EIC evidence, local apex, boundaries, and target back-search audit.
- Forbidden: call a target recovered from m/z alone when RT and peak evidence fail.

Layer 3: PeakView/manual review Agent

- Agent responsibility: select conflict, weak, coeluted, off-apex, and isomer-sensitive rows for review.
- Deterministic responsibility: validate candidate-level XIC/MS1/MS2 export or merge filled manual review rows into peak evidence.
- Forbidden: treat opened PeakView, TIC-only exports, or screenshots without row-level linkage as complete candidate evidence.

Judgment layer: Evidence Judge Skill

- Agent responsibility: explain the rule result.
- Deterministic responsibility: apply gates for same-peak, precursor/adduct, identity consistency, plant/tissue plausibility, coelution/isomer state, missing standards, missing blank/QC, missing DAD/PDA, and final reporting permission.
- Forbidden: promote a row because it "looks likely" when a hard gate failed.

## Software UI Requirement

The desktop software must show each active route as a state-machine step, not as a vague progress message. Each step must display:

- route name;
- current command or external tool;
- expected artifact;
- landed state;
- row count or reason;
- next action.

If a route is blocked, the UI must show the exact blocking state and the allowed fallback. It must not show a generic success animation for a blocked route.
