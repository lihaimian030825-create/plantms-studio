# Script Disposition

This disposition is based on static references in `app`, `skill`, `docs`, and tests;
it is not a claim that a script's scientific method is accurate.

## Removed from the production script directory

| Script | Reason |
|---|---|
| `benchmark_activity_content_extraction.py` | no production entry, orchestrator call, documentation workflow, or test reference |
| `run_three_route_paper_trial.py` | hard-coded one-paper trial; no production entry, orchestrator call, or test reference; superseded by the reusable literature scanner |

## Retained

All other scripts remain in place because at least one of the following is true:

- registered by `module_registry.py` or required by `config.py`;
- called by `run_final_lcmsms_pipeline.py`, `run_lcmsms_analysis_agent.py`, or a vendor/literature adapter;
- covered by a regression test;
- required for evidence auditing, model-package export, or release maintenance;
- documented as a conditional route such as SIRIUS, DAD/Analyst, PeakView export, MZmine, or literature access.

“Not run in the last sample” is not enough evidence for deletion: conditional routes
must remain available until they are replaced by a tested adapter.

## Cleanup boundary

Safe cleanup is limited to rebuildable output (`build/`, Python bytecode, Playwright
state, and temporary test directories) after the source smoke test passes. The `audit/`
directory is retained because it contains real analysis data and provenance.
