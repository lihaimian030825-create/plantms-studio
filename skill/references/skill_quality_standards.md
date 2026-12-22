# Skill Quality Standards for LC-MS/MS Analysis

Use this file when improving this skill, responding to workflow-quality criticism, or deciding whether the current rules are rigorous enough.

Before editing or judging strictness, read `strict_execution_enforcement.md`. That file controls hard wording, required artifact states, stop rules, and final-reporting blocks.

## Principle 1: Make Rules Executable

Do not write only advisory prose such as "use SIRIUS" or "check EIC." Write rules as gates:
- trigger condition;
- required input artifact;
- script/tool command;
- required output artifact;
- pass/fail/block status;
- how the status changes final reporting.

Installed software is not evidence. A tool counts only when its output file is present and merged into the evidence chain or explicitly listed as blocked.

## Principle 2: Recall First, Precision Second

For unfamiliar plant data, first build a high-recall candidate universe, then apply evidence gates.

High-recall means unioning:
- raw MS2/open-discovery features;
- plant/part/polarity-specific literature targets;
- manual/senior-student/screenshot targets;
- diagnostic neutral-loss and aglycone mining;
- public experimental MS/MS library matches;
- SIRIUS/CSI/CANOPUS/MetFrag support only when summary/output files exist;
- MS2 similarity network families;
- EIC/PeakView/manual/surrogate peak review only when review artifacts exist.

Run `scripts/audit_skill_strictness.py` after substantial edits. A strictness audit with disallowed findings in critical workflow files means the skill is not finished.

Do not report a strict manuscript-main table as the full discovery result. Always keep separate counts for total searched features, high-recall candidates, review candidates, and final manuscript-main candidates.

## Principle 3: Human-Like Unknown-Data Routine

When a dataset is unfamiliar, behave like a careful analyst:
1. Identify plant/sample, part, flower state, polarity, and raw completeness.
2. Ask what compounds are expected for that plant and part.
3. Build a target list before trusting automated names.
4. Search every target back against raw m/z, RT, MS2, and EIC evidence.
5. Keep conflicts visible instead of silently deleting them.
6. Only after recall is audited, decide what is paper-main, supplementary, review-only, or not reportable.

## Principle 4: Negative Controls for the Skill

Every rerun must actively look for false negatives:
- targets found by humans but absent from the strict table;
- plant-specific literature targets absent from the candidate table;
- same m/z / different name conflicts;
- RT-shifted possible matches;
- MS1-only peaks lacking diagnostic MS2;
- candidates demoted by SIRIUS despite raw diagnostic fragments.

If the false-negative audit is missing, the skill has not proved it can find enough compounds.

## Principle 5: Evidence Is Layered

No single tool is the final answer:
- EIC/PeakView supports peak reality and MS1-MS2 timing.
- Feature tables support chromatographic feature boundaries and linking.
- MS/MS libraries support spectral similarity.
- SIRIUS supports formula/class/structure plausibility.
- Literature supports target expansion and matrix plausibility.
- Standards support Level 1 confirmation.

Rows become stronger only when layers agree. When layers disagree, demote or keep review.

## Principle 6: Plain-Language Accountability

Every final answer about a dataset must say:
- what was used;
- what was only installed or attempted;
- what was blocked;
- what was found in high-recall mode;
- what survived strict evidence gates;
- why human/manual rows were included, excluded, or still unresolved.
