# Agent Product and Paper Positioning

Use this file when deciding what this skill is, what it can sell, and what it can publish.

## Required Positioning

This project must be positioned as an evidence-grounded plant LC-MS/MS annotation agent, not as an automatic compound-confirmation engine.

The product claim must be:

- automatic candidate discovery;
- feature/MS1-MS2/EIC evidence audit;
- conservative candidate identity assignment;
- missing-evidence disclosure;
- manual-review prioritization.

The product claim must not be:

- automatic true-compound confirmation;
- Level 1 identification without same-method authentic standards;
- background-clean or reproducible result without blank/QC;
- measured UV or lambda max without PDA/DAD.
- public-library exact-name automation while the versioned identity release policy remains blocked or its thresholds are not frozen.

## Identity Release Gate

Public experimental spectra can be sold as candidate-ranking and evidence-audit support before exact-name validation passes. The displayed result must remain a formula, class, structure candidate, or unresolved isomer when `resources/identity_release_policy_v1.json` disables exact-name promotion. Library names can remain visible in expert audit fields.

Enable tentative exact-name automation only after a compound-isolated development/calibration/blind benchmark passes its versioned precision and recall gates. A benchmark of spectral matching does not validate raw conversion, peak detection, RT linkage, blank/QC behavior, or Level 1 identity.

## Architecture

The executable architecture has three layers:

1. Software shell: upload raw files, collect sample metadata, show status lights and reports.
2. Agent controller: decide which route is active, stop on missing metadata, record blocked tools, ask the user only when required evidence cannot be inferred.
3. Deterministic scripts: write feature tables, MS1-MS2 linkage audits, EIC/PeakView evidence, candidate identities, evidence gates, and final reports.

Do not sell or publish a pure chat agent. A claim counts only when a current artifact exists or a current block is recorded.

## Publishable Unit

The paper unit is the workflow, not a single prompt or standalone skill file.

Required paper evidence:

- at least one stable feature-table route from MZmine, MS-DIAL, vendor export, OpenMS, XCMS, or a landed blocked state;
- candidate identity assignment from targets, MS/MS library, SIRIUS/CSI/CANOPUS, or explicit blocked state;
- candidate-level EIC/PeakView/surrogate peak evidence;
- false-negative audit against manual or literature targets when such targets exist;
- benchmark against MGF-only, feature-table-only, and manual/reference-table comparison routes;
- row-level evidence tables and a reusable analysis package.

## Commercial Unit

The first commercial product must be a screening and review-acceleration service or local software, not a certified identification service.

Allowed commercial deliverables:

- candidate table with RT, precursor m/z, MS2 fragments, EIC/peak evidence, and confidence tier;
- feature and target coverage report;
- candidate identity evidence card;
- standards priority list;
- gaps report for missing blank/QC, DAD/PDA, standards, SIRIUS, library, or vendor review.

Certification, regulatory, health, or confirmed-compound claims require a separate validated method with standards and controls.
