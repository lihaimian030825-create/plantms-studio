# User Literature Intake Workflow

Use this workflow whenever the user provides a new paper, DOI list, PDF, screenshot, or supervisor literature table for plant LC-MS/MS qualitative analysis.

## Goal

Turn user-provided literature into durable skill resources:

- literature evidence metadata;
- plant/tissue priority rules;
- LC-MS/MS target rows with precursor m/z, adduct, ion mode, and diagnostic fragments;
- explicit limitations and demotion rules.

Do not treat literature occurrence as proof that the current sample contains a compound.

## Intake Steps

1. Identify the article.
   - Record title, journal, year, DOI, URL, plant/species, tissue, and method.
   - Check SCI Q1/high-impact status when possible. Record quartile source, category, and check date.
   - If status is unverified, mark it as `quartile=unverified` and keep it out of final-table support.

2. Extract chemical evidence.
   - Plant/species and plant part.
   - Sample matrix and extraction context.
   - Ion mode: POS, NEG, or both.
   - Compound names and conservative family names.
   - Formula, precursor m/z, adduct, MS/MS fragments, neutral losses.
   - RT or elution order if same-method relevant.
   - DAD/PDA lambda max if measured in the article.
   - Standards, RT anchors, NMR, or MSn confirmation if present.

3. Classify evidence use.
   - `manuscript_support`: Q1/high-impact and chemically relevant.
   - `exploratory_support`: useful but not verified as strong final support.
   - `method_design`: software, workflow, standards, or broad analytical guidance.
   - `do_not_use_for_identity`: weak, ambiguous, or unrelated.

4. Append durable rows.
- Add metadata rows to `templates/plant_literature_evidence_template.csv` only when the paper has reusable evidence.
   - Add target rows to `references/plant_literature_targets.csv` only when the paper gives enough LC-MS/MS evidence to guide raw-data searching.
   - Add narrative priority/caution rules to `references/plant_specific_lcmsms_rules.md` only for stable plant-level conclusions.

5. Validate.
   - Parse modified CSV files with Python `csv.DictReader`.
   - Run `scripts/select_plant_literature_targets.py` on an example `analysis_route.json` for the affected plant package.
   - Report row counts and any limitations to the user.

## Writing Rules

- Keep all stored code and reference files in English.
- Use conservative names such as `quercetin hexoside isomer`, `caffeoylquinic acid isomer`, or `procyanidin dimer isomer` when exact position/linkage is unresolved.
- Never promote a literature target to a final compound name unless current raw precursor/adduct/polarity/MS2 evidence matches.
- Do not copy literature lambda max into the current result table unless the current dataset has same-method PDA/DAD evidence.

## Bulk Literature Corpus And Feature Matching

For a class-targeted expansion request, use `scripts/build_targeted_literature_queues.py` to create DOI-deduplicated
review queues before any full-text acquisition. The command must preserve one primary category per DOI, exclude
existing library DOIs, and write the per-category counts and cross-category duplicate count into its manifest.
Completing a queue is metadata discovery only; it does not admit a paper into the MS matching library.

After Europe PMC exact-DOI resolution, use `scripts/resolve_open_access_fulltexts.py` only for queue DOIs that still
lack a legal open full text. The resolver must emit explicit open-PDF URLs returned by the configured source and must
leave absent URLs as `blocked_no_explicit_open_pdf`. It must not guess publisher attachment paths or treat an article
landing page as a PDF. Downloaded content still requires normalization, bounded extraction, and the four-field gate.

Use `scripts/build_literature_corpus.py` to build the DOI/title metadata catalog. The current bundled catalog is
`resources/literature_corpus_v2/plant_lcms_literature_corpus.csv`; its manifest must report the total paper count,
Food Chemistry count, query errors, and structured-MS-evidence seed count.

Metadata rows remain `metadata_only_pending_full_text_extraction`. They support discovery and prioritization only.
They become current-feature literature evidence only after a structured evidence row provides precursor m/z,
polarity, and diagnostic fragments.

Use `scripts/match_feature_literature_ms_evidence.py` after candidate identity assignment. It matches by current
`feature_id`, precursor tolerance, polarity, and fragment overlap, then joins DOI/title metadata. The downstream
merge must use `feature_id` only for MS evidence; candidate-name fallback is forbidden because it propagates one
paper match to unrelated same-name peaks.

The final result must expose the literature candidate, DOI, title, precursor error, matched fragments, and the
algorithm-versus-literature name relation. A strong literature match is support, not confirmation, and unresolved
isomers remain unresolved without standards.

Use `scripts/harvest_open_literature_ms_evidence.py` only as a release-maintenance task after metadata discovery:

```powershell
python {SKILL_DIR}\scripts\harvest_open_literature_ms_evidence.py `
  --out-dir {SKILL_DIR}\resources\literature_ms_evidence_v3 `
  --max-articles 500 `
  --existing-evidence {SKILL_DIR}\references\plant_literature_targets.csv `
  --commercial-only
```

The harvester must admit a row only when all of these fields are present in the paper table: DOI, compound name,
precursor m/z, and at least one lower-mass MS2 product ion. It must reject method-only papers, missing-MS2 tables,
collision-energy or fragment-voltage columns mistaken for product ions, and high-precision precursor values that
conflict with a parseable formula and adduct. Use `--existing-harvest-dir` to extend a clean prior audit without
redownloading reviewed PMCIDs. The final evidence CSV must preserve PMCID, full-text URL, table ID, table row,
license, XML SHA-256, and formula/precursor validation state.

For open full texts whose structured tables were not admitted by the deterministic harvester, use
`scripts/prepare_open_literature_ai_inputs.py` to fetch the already-discovered legal open XML and create bounded
local text inputs plus `prepared_inputs.csv`. Only MS-table candidate snippets from those prepared inputs may enter
the `gpt-5.4-mini` staging extractor; every staged row must still pass the private-library four-field gate. A
prepared input, model response, or metadata row is not admitted MS evidence by itself.

Institutionally accessed or otherwise non-redistributable full-text tables must be imported only through
`scripts/build_private_literature_ms_library.py` into the user's configured knowledge-base directory. Every
accepted row must carry `distribution_scope=user_private_local_only` and
`bundled_distribution_allowed=false`. The final orchestrator may join this local evidence at run time with
`--private-literature-ms-evidence`; it must write the union CSV and union manifest inside the current run,
and it must never copy these rows into `skill/resources` or a distributable installer.

Use `scripts/scan_local_literature_ms_tables.py` for a user-selected batch of saved HTML/XML full texts or structured
CSV/TSV tables. The batch must land `literature_ms_scan_manifest.json`,
`private_literature_ms_evidence.csv`, and `private_literature_ms_rejections.csv`. Scanner admission is deterministic;
the AI Agent may explain rejection reasons but must not repair or waive them.

For institutionally accessed publisher pages, use `scripts/download_literature_supplements.py` only with an audited
article-page manifest. Then run `scripts/normalize_literature_supplements.py` on the resulting download manifest.
The downloader must not guess attachment URLs, and the normalizer must preserve the inherited DOI, source URL,
source-file SHA-256, and `user_private_local_only` scope. Structured HTML/XML outputs go to deterministic scanning;
PDF/TXT/MD outputs go only to bounded candidate extraction. Image-only and failed conversions remain blocked and
must not be OCR-admitted as numeric MS evidence. Use the scanner's `--article-manifests` and
`--normalization-manifests` inputs for the current batch so stale directory contents cannot inflate file or row counts.

The desktop literature sidecar may scan PDF/TXT/MD after an explicit transmission confirmation. It must send only
bounded candidate MS-table text snippets to the configured literature-extraction model; raw WIFF/SCAN, mzML, MGF,
full result tables, credentials, unrestricted logs, and unrelated full-text sections must stay local. AI extraction
must land only as staged candidate rows and must then execute `build_private_literature_ms_library.py`. A model row
without a valid DOI, compound name, precursor, and lower-mass MS2 product ion remains rejected. Cache keys must bind
the model ID, source-file SHA-256, source location, and snippet text so a changed file or model cannot reuse stale
output. The sidecar must write `literature_sidecar_manifest.json` with per-file states, model status, sent-snippet
count, cache hits, admitted and rejected counts, private-library total, and `bundled_distribution_allowed=false`.

The current desktop release uses `gpt-5.4-mini` as the dedicated literature-extraction model, independently from the
main planning model. Before every full analysis, the desktop must write `private_literature_integration.json` with the
attached private evidence path, row count, DOI count, SHA-256, scanner model/status, and expected downstream union and
feature-match artifacts. The final pipeline must then write `literature_ms_evidence_union_manifest.json` and
`feature_literature_ms_match_summary.json`. The result UI must expose public/private union counts and current-feature
match counts so users can distinguish library ingestion from evidence actually matched to the sample.

After each admitted private-library update, rebuild `literature_search.sqlite` with
`scripts/build_literature_search_index.py`. The index builder must independently re-enforce the same four-field row
gate: compound name, numeric precursor m/z, at least one lower-mass MS2 product ion, and valid DOI. Use
`scripts/query_literature_search_index.py` for bounded candidate retrieval: precursor-window filtering first,
optional polarity/adduct filtering second, MS2 fragment matching and Top-K ranking last. The Agent may call this
registered identity-evidence tool and explain its DOI-linked results; it must not scan rows itself or promote a hit.

Metadata count, full-text-screened count, admitted literature-MS row count, and current-feature matched count must
always be reported separately. Only current-feature matches with precursor agreement, compatible polarity, and at
least one shared MS2 fragment can enter `feature_literature_ms_matches.csv`.

After each public or private library build, run:

```powershell
python {SKILL_DIR}\scripts\audit_literature_extraction_quality.py `
  --evidence <literature_ms_evidence.csv> `
  --rejections <literature_ms_rejections.csv> `
  --out-dir <quality_audit_dir>
```

For open Europe PMC rows, source replay must reopen the cited XML table and verify the stored DOI, compound name,
precursor, and every admitted MS2 fragment at the recorded table row. For private rows without a redistributable
source URL, use `--no-source-replay`; this reports structural validity only. Structural validity, source replay, and
current-extractor reproducibility are not true extraction accuracy. Exact precision/recall requires
`--gold-standard <independently_curated_rows.csv>`.

To test a configured extraction model without sending whole papers, use only source-verified public table snippets:

```powershell
python {SKILL_DIR}\scripts\benchmark_literature_ai_extraction.py `
  --evidence <literature_ms_evidence.csv> `
  --xml-cache <quality_audit_dir>\source_xml_cache `
  --out-dir <ai_benchmark_dir> `
  --model gpt-5.4-mini `
  --escalation-model gpt-5.6-terra
```

The benchmark sends only the table header and one target row. It compares DOI, name, precursor, product ions,
polarity, adduct, and formula separately. A model result remains staging output; deterministic admission and source
provenance gates still control the library.
