# PlantMS Studio Architecture Contract

**Status:** implemented architecture for the 0.14.x desktop line  
**Decision:** retain the Qt desktop shell and use a modular monolith with explicit ports.

`PlantMSAgent` is the composition root and top-level run orchestrator. It creates and resumes
runs, orders application services, and exposes compatibility entry points to the desktop UI.
It does not implement DAD extraction, input conversion, checkpoint algorithms, pipeline command
construction, metadata normalization, strict intake, report packaging, or process polling.

Current ownership is explicit:

| Component | Responsibility |
|---|---|
| `domain.sample_request` | canonical request, aliases, wavelength and threshold validation |
| `domain.run_record` | persisted run value object |
| `domain.workflow_state` | run and checkpoint state names |
| `application.run_repository` | atomic JSON state, history, events, stale-worker recovery |
| `application.run_preparation_service` | environment audit, metadata normalization, strict intake |
| `application.conversion_service` | WIFF conversion, MGF parsing, review-only MSP generation |
| `application.dad_service` | Analyst COM DAD acquisition, wavelength plan, DAD-MS linkage |
| `application.checkpoint_service` | generation of the three scientific review checkpoints |
| `application.checkpoint_review_service` | acceptance and parameterized rerun decisions |
| `application.pipeline_service` | final pipeline command, route targets, step import |
| `application.private_literature_service` | private MS evidence attachment and provenance |
| `application.report_package_service` | final artifacts, demo report, user package |
| `application.command_service` | logged commands, heartbeat, pipeline progress |
| `application.desktop_tool_service` | bounded DAD diagnostics and UI support tools |
| `infrastructure.process_executor` | the only generic subprocess creation adapter |

The old `plantms_agent.agent_core.SampleRequest`, `RunRecord`, and report-copy helper remain
compatibility re-exports. New code must import the owning domain or application module directly.

## 1. Chosen framework

PlantMS uses a **modular monolith with Clean/Hexagonal boundaries**:

```text
presentation (PySide6)
        |
application (use cases, task state, checkpoints, cancellation)
        |
domain (features, spectra, evidence, identity, assays, models)
        |
ports (reader, runner, evidence store, model service)
        |
adapters / infrastructure
  SQLite | mzML/WIFF | Analyst COM | SIRIUS | literature | model runtimes
```

Long-running work runs in a separate worker process. The UI communicates through a
versioned job request and event protocol; it never imports vendor COM code or runs a
scientific script directly.

This is intentionally not a microservice architecture. PlantMS is a local desktop
application with local files, optional vendor software, and a single evidence database.
Process isolation gives responsiveness and crash recovery without creating a network
deployment problem.

## 2. Product workspaces

The application has two workspaces with one shared evidence store:

1. **Analysis:** intake -> MS analysis -> manual review -> evidence-backed result -> report.
2. **Research:** literature import/audit -> MS evidence -> pure-compound activity -> mixture
   composition/activity -> dataset package -> model evaluation/registration.

The two workspaces share IDs and provenance, but a research import can never silently
change a completed sample result. Every import and analysis has an immutable manifest.

## 3. Domain objects and identity rules

The domain layer owns `Feature`, `Spectrum`, `Compound`, `Evidence`, `Identification`,
`Sample`, `Fraction`, `Assay`, `ActivityObservation`, and `ModelRun`.

`InChIKey` is the preferred compound identity anchor. Unresolved names use a temporary
ID and remain separate from confirmed structures. MS1/MS2 supports identity evidence;
it does not by itself prove biological activity. Pure-compound activity links to a
`compound_id`; extract/fraction activity links to a `sample_id`/`fraction_id`.

## 4. Module ownership

| Layer | Owns | Must not own |
|---|---|---|
| Presentation | navigation, tables, plots, review controls | scientific scoring, subprocess details |
| Application | use-case order, checkpoints, retries, job lifecycle | vendor-specific parsing |
| Domain | validation rules, evidence levels, identity joins | Qt widgets, filesystem paths |
| Ports | stable interfaces and DTOs | implementation details |
| Adapters | WIFF/mzML/DAD, literature, libraries, SIRIUS, model backends | UI state |
| Infrastructure | SQLite, file manifests, worker IPC, logging | naming decisions |
| Research | extraction, audit, model packages, training/evaluation | changing sample results silently |

## 5. Script policy

Scripts are adapters or maintenance tools, not the product architecture. A script is
production-owned only when it has at least one of: a registered module entry, a worker
orchestrator call, a test, or a documented public maintenance command. One-off trials
belong outside `skill/scripts` and must not be loaded by the desktop release.

New functionality must first be added as a domain/application use case and a tested
adapter. A new script is allowed only when it is a separately runnable adapter with a
declared input/output contract and provenance manifest.

## 6. Release gate

Before a release, run:

- source import and desktop smoke test;
- module registry script-existence check;
- worker command contract tests;
- evidence-store migration and backup test;
- literature source-replay tests;
- packaged executable smoke test.

The source release gate also verifies that `agent_core.py` contains no scientific script names
and that the presentation module contains no direct `subprocess.run` or `subprocess.Popen` call.

Generated caches, `__pycache__`, `.pyc`, temporary test folders, and old PyInstaller
`build/` output are rebuildable and may be removed. Real raw files, evidence databases,
literature documents, manifests, and audit reports are data and are not cleanup targets.
