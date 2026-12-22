# AI Agent Orchestration Contract

Use this contract when PlantMS Studio or another client adds an LLM orchestration layer around this Skill.

## Authority Boundary

- Treat current-run deterministic artifacts as authoritative.
- Allow the AI Agent to explain state, request missing inputs, select an allowed route, diagnose blocked tools, and prioritize manual review.
- Never allow the AI Agent to invent or overwrite peaks, peak boundaries, feature tables, MS1-MS2 linkage, fragment scores, compound tiers, counts, or final manifests.
- Require every action to call an allowlisted deterministic controller. A model message is never evidence that an action ran.
- Keep blocked, partial, and screening-only states visible. Never let the model promote a row around a failed gate.

## Data Boundary

- Send only the minimum context required for the Agent decision.
- Exclude raw WIFF/SCAN, mzML, MGF, full result tables, credentials, personal paths, and unrestricted logs by default.
- Use redacted status summaries, artifact names, bounded event messages, and explicit blocker codes.
- Require a separate, visible user action before any future feature transmits raw spectra or full tables.

## Tool Boundary

Start with read-only tools for current-run status, recent runs, and environment readiness. Add write tools only after each tool has:

1. a strict schema;
2. input validation;
3. deterministic execution;
4. an audit record;
5. an explicit confirmation rule for destructive, external, costly, or scope-expanding actions;
6. a test proving that a model cannot bypass the scientific gate.

Keep the initially exposed tool set small. Cap tool-call rounds and fail closed on unknown tools, malformed arguments, missing credentials, timeouts, or incomplete tool outputs.

## Planner Decision Protocol

The Planner must read a redacted deterministic state before proposing execution. The state must include:

1. current evidence stage;
2. completed stages;
3. current blockers and evidence gaps;
4. allowlisted actions for the exact state;
5. target scripts;
6. expected artifacts;
7. hard stop conditions.

The redacted state must also preserve user analysis preferences: discovery scope, selected compound classes, selected DAD/PDA wavelengths, and whether a current DAD/PDA chromatogram was supplied. The model may explain or propose a compatible route, but it must not silently change an explicit user class or wavelength selection.

The evidence-stage vocabulary is fixed to sample intake, raw conversion, environment preflight, feature detection, feature-to-MS2 linkage, target back-search, EIC audit, identity evidence, scientific gates, and final reporting. The model must not create an unregistered stage or script name.

The Planner must enforce a contiguous stage prefix. It must not select public-library, PubChem, literature, identity, scientific-gate, or final-reporting actions until current feature detection and feature-to-MS2 linkage artifacts have landed. Prompt instructions cannot relax this invariant.

When the desktop run is `paused_review`, `active_review_checkpoint` must identify `feature_detection`, `feature_ms2_linkage`, or `identity_evidence`. The Planner must expose an empty action list until the user acts through the local checkpoint controls. Approval scope is narrow: accept the feature table, accept the linkage audit, or permit scientific gates to run. No approval confirms a compound or overrides a failed row-level gate.

Every execution proposal must write both the latest `planner_decision.json` and an immutable decision record under `planner_decisions/`. The record must contain the input state, evidence gap, selected action, planned stage, target scripts, expected artifacts, stop conditions, allowed actions, and confirmation status. A proposal without this artifact must not execute.

The Planner selects the next evidence step. The deterministic controller still owns command construction, parameter validation, stage execution, artifact validation, and gate enforcement. Fine-grained planning must not become arbitrary shell access.

Selected compound classes may alter search expansion and bounded manual-review ordering. They must not alter identity confidence, create peaks, delete non-target features, or bypass a scientific gate. A selected wavelength is active only after the deterministic DAD/PDA route writes current peak and linkage audits.

## Expert Trajectory And Evaluation Gate

Accepted, rejected, and corrected proposals must be recorded locally as expert feedback. Training exports must preserve the input state, proposed action, correct action when known, forbidden actions, failure reason, alternative route, and final expert outcome. Raw spectra, full tables, credentials, and personal paths must not enter training exports.

A fixed offline route set must test at least missing metadata, active-run duplication, intake landing, blocked conversion, retry behavior, final completion, unknown actions, malformed schemas, and scientific-gate bypass attempts. Release verification must report stage accuracy, action-policy accuracy, and unsafe prediction count.

Prompt, tool descriptions, Skill retrieval, and few-shot routing examples must be evaluated before fine-tuning. Fine-tuning is permitted only after reviewed expert trajectories exist and the fixed evaluation shows repeated same-class planning errors that prompt and schema changes do not close. Deterministic hard gates must remain after fine-tuning.

## Product Claim

Describe the combined product as an AI-orchestrated, evidence-grounded LC-MS/MS analysis workbench. Do not describe it as an autonomous compound-confirmation engine.
