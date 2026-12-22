# PlantMS Studio application

The supported release entry point is:

```text
PlantMS-Studio.exe
```

The development entry point is `python -m plantms_agent.desktop_launcher`.
The application starts without selecting historical data, keeps sample intake
separate from results and diagnostics, and delegates scientific decisions to the bundled
`blue-honeysuckle-ms-analysis` skill.

Version 0.14.5 embeds literature scanning in the main navigation and removes the
separate executable mode, package command, and Start menu entry. The embedded
page keeps the main Planner model separate from the fixed `gpt-5.4-mini`
extraction model, requires confirmation before sending bounded PDF/TXT/MD
snippets, and sends structured HTML/XML/CSV/TSV files only through local exact
parsers. Every candidate still passes deterministic private-library admission.
The scanner now recognizes `[M+HCOO]-` and `[M-2H]2-` and stops before changing
the library when a history or audit output is locked.

Version 0.11.1 blocks stereoisomer and same-structure/multiple-name collisions
from exact-name promotion. The corrected blind split has no surviving exact-name
call, so exact public-library names remain expert-audit fields.

Version 0.11.0 added a versioned public-library identity release gate. Until the
compound-isolated blind benchmark passes both precision and recall thresholds,
the result page shows formula, structure, class, or unresolved-isomer candidates
and keeps the matched exact library name only in expert audit fields. The public
MassBank installer reports background progress, and new-analysis sample metadata
starts blank instead of reusing specimen defaults.

Version 0.10.4 compacts the result overview and displays actual top MS2
fragments with MS2 scan RT in the review table. Version 0.10.3 added background SCIEX DAD/PDA extraction through registered
32-bit Analyst COM. Selected wavelengths are read directly from WIFF without
starting PeakView or controlling the mouse; manual DAD CSV remains an explicit
compatibility input. Version 0.10.2 added responsive desktop refresh guards,
lazy environment inspection, and a first-class DAD/PDA input section. Version 0.10.1 added default-on checkpoints after feature detection, after MS1-MS2
linkage, and after identity/reference evidence but before scientific gates. Each
checkpoint renders a focused overview and bounded review queue. Parameterized
feature and linkage reruns keep immutable revision directories, and the AI Agent
cannot bypass local checkpoint approval.

Version 0.8.0 includes an optional OpenAI-compatible Responses API orchestration layer. API keys
are read from `PLANTMS_OPENAI_API_KEY`, `OPENAI_API_KEY`, or Windows Credential
Manager and are never serialized into PlantMS configuration. Only redacted status
summaries are available to the initial read-only Agent tools; raw spectra and full
result tables remain local.

The AI Agent page accepts a custom HTTPS API base URL, reads the service's current
model list, and lets the user select or enter the model ID used for planning.

The Agent Planner reads a deterministic ten-stage evidence state and may propose
one allowlisted deterministic action for the selected run. Each proposal records
its evidence gap, next stage, target scripts, expected artifacts, and stop
conditions in `planner_decision.json`.
The proposal never executes automatically: the user must confirm it in the desktop
UI, after which PlantMS creates a new run through `PlantMSAgent` and writes
`ai_action_authorization.json`. The model cannot edit peaks, scores, evidence tiers,
or final manifests.

The Planner route is contiguous and peak-first: feature detection must land before
MS2 linkage, and both must land before experimental-library, PubChem, literature,
identity, or final-reporting actions. Missing public MGF libraries are shown as a
blocked evidence source and do not cause peak discovery to be skipped.

Version 0.8.0 adds a validated local MGF/MSP library center and a mandatory MS2
acquisition-gap stage. Every full run separates features with usable linked MS2
from missing, weak, or ambiguous MS2 links and exports a bounded next-run target
queue. That queue is an acquisition plan, not an identity-confidence result.

Accepted and rejected proposals are appended to a local expert-feedback log.
`plantms-planner-export` joins those labels with decision artifacts to create a
reviewed JSONL trajectory set. `app/evals/evaluate_planner_routes.py` evaluates the
fixed route policy and can audit model predictions for unsafe actions.

Before proposing execution, the Agent now reads a module-capability report that
checks registered script files and exposes each module's real output contract,
readiness, limitation, and executor scope. Intake is independently bounded; later
stage proposals are carried out by the guarded full-pipeline orchestrator rather
than by direct arbitrary script calls.

Credential presence is not reported as successful authentication. The AI page
keeps saved credentials in an unverified state until the user runs the explicit
connection test. User-visible API errors are redacted before rendering, and likely
API keys pasted into chat are blocked locally.

Startup no longer restores the newest completed run automatically. The overview
remains unselected until the user creates a run or opens one from the History tab.

Legacy Tk and HTTP shells were removed in version 0.2.0 so the supported Qt
interface and its release tests remain the only application surface.
