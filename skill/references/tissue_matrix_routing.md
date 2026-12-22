# Tissue and Matrix Routing Rules

Use this file before annotation for any new LC-MS/MS dataset. The goal is to prevent the workflow from forcing fruit/flower/anthocyanin assumptions onto leaves, roots, stems, seeds, non-flower extracts, unknown plant tissues, or non-plant samples.

## Scientific Basis

- MSI minimum reporting standards require sample preparation, experimental analysis, quality control, metabolite identification, and preprocessing metadata to be documented before strong claims are made. Source: Sumner et al. 2007, DOI https://doi.org/10.1007/s11306-007-0082-2.
- Schymanski-style confidence reporting separates confirmed structures, probable/tentative structures, classes, and unknowns. Source: Schymanski et al. 2014, DOI https://doi.org/10.1021/es5002105.
- GNPS feature-based molecular networking builds annotation on chromatographic feature detection/alignment, not on names alone, and helps preserve isomers. Source: Nothias et al. 2020, DOI https://doi.org/10.1038/s41592-020-0933-6.
- MZmine LC-MS workflows convert complex raw data into feature lists with signal intensities before downstream identification or library search. Source: MZmine documentation, https://mzmine.github.io/mzmine_documentation/workflows/lcmsworkflow/lcms-workflow.html.
- MS-DIAL workflows emphasize raw import/conversion, peak detection/deconvolution, alignment, and annotation as a processing chain. Source: MS-DIAL documentation, https://systemsomicslab.github.io/mtbinfo.github.io/MS-DIAL/tutorial.html.
- SIRIUS/CSI:FingerID/CANOPUS provide formula, structure, and class support, but not Level 1 confirmation. Source: SIRIUS documentation, https://v6.docs.sirius-ms.io/ and Duehrkop et al. 2019, DOI https://doi.org/10.1038/s41592-019-0344-8.
- matchms supports metadata harmonization, peak filtering, and spectral similarity workflows, but similarity is an evidence layer, not identity proof. Source: matchms documentation, https://matchms.readthedocs.io/.

## Required Filename Convention Before Annotation

For new raw LC-MS/MS data, require the file name or nearest folder name to state the sample identity before analysis. This is the simplest and strongest way to avoid routing mistakes.

Required pattern:

`plant_part_flowerstate_polarity_sampleid`

Examples:

- `seabuckthorn_leaf_nonflower_POS_001.wiff`
- `seabuckthorn_stem_nonflower_NEG_001.wiff`
- `seabuckthorn_flower_flower_POS_001.wiff`
- `bluehoneysuckle_fruit_nonflower_NEG_BL_stage1.wiff`

Required fields:

- plant or sample prefix, such as `seabuckthorn`;
- plant part, such as fruit, leaf, root, stem, branch, seed, flower, peel, or pulp;
- anthocyanin state, encoded by legacy `flower` (present) or `nonflower` (absent) values;
- polarity, POS or NEG;
- sample id, batch id, stage, or replicate id.

If the filename/folder does not contain these fields, `scripts/infer_analysis_route.py` must set `filename_schema_status=warning_missing_fields`, `continue_allowed=false`, and `stop_reasons=unclear_filename`. Stop the analysis before any downstream step and tell the user the file name is unclear. Do not continue if any of the four fields cannot be parsed.

If the filename/folder contains contradictory real plant-part fields, `scripts/infer_analysis_route.py` must set `filename_schema_status=warning_conflicting_fields`, `continue_allowed=false`, and `stop_reasons=filename_conflict`. Anthocyanin state must not be treated as a plant-part conflict.

Treat `flower` and `nonflower` only as legacy anthocyanin-state fields. Neither value is a plant part. A name such as `seabuckthorn_nonflower_POS_001.wiff` is incomplete because it does not say whether the material is leaf, stem, fruit, root, seed, flower, or another real part.

Do not use file naming as chemical evidence. It is only routing metadata. If mzML scan metadata contradicts the filename polarity, mzML wins.

## Required Data Readiness Check

The first step must also check file completeness and support materials.

Required readiness fields:

- `raw_pair_status`: pass, fail, or unknown.
- `support_status`: complete, partial, or none.
- `support_missing`: standard, blank, qc, and/or pda_dad.
- `standard_available`: true or false.
- `blank_available`: true or false.
- `qc_available`: true or false.
- `pda_dad_available`: true or false.

Rules:

- If raw files are incomplete, set `continue_allowed=false` and `stop_reasons=incomplete_raw_files`.
- If standards are missing, block Level 1 claims.
- If blank and QC are missing, block background-clean and reproducibility-filtered claims.
- If PDA/DAD is missing, block measured lambda max claims.
- Missing support materials must remain visible in the route output and final report.

## Required Routing Before Annotation

Every new dataset must receive a route record before any paper-style table is generated:

- `sample_matrix`: fruit, flower, nonflower_broad_plant, leaf, root, stem_branch, seed, processed_product, unknown_plant, nonplant, or mixed.
- `route_basis`: filename_fields or fallback_text_score.
- `raw_pair_status`: pass, fail, or unknown.
- `support_status`: complete, partial, or none.
- `support_missing`: missing support materials that limit reporting.
- `metadata_confidence`: explicit, inferred_from_filename, inferred_from_folder, or unknown.
- `plant_rule_packages`: matched plant-specific literature rule packages, such as `sea_buckthorn_literature_rules` or `cranberry_literature_rules`.
- `plant_rule_aliases`: exact aliases that triggered plant-specific rules.
- `plant_rule_basis`: no_plant_specific_package, plant_prefix_or_text_alias, or multiple_plant_specific_packages.
- `polarity_from_raw`: POS, NEG, MIXED, or unknown, from mzML/run metadata after conversion audit.
- `mzml_ms1_count`, `mzml_ms2_count`, `mgf_ms2_count`, and `mgf_to_mzml_ms2_ratio`: conversion audit counts used to prove that MS1 and MS2 evidence are readable and internally consistent.
- `conversion_status` and `conversion_flags`: conversion audit outcome and any warnings that must be carried forward.
- `processing_strength`: feature_table_route, mzml_plus_mgf_route, mgf_screening_only, or blocked_conversion.
- `allowed_rule_packages`: rule packages permitted for use.
- `downweighted_rule_packages`: rule packages allowed only as review/support, not as dominant naming.
- `blocked_claims`: claims that cannot be made, such as Level 1, background-clean, lambda max, quantification, or final paper-grade table.
- `route_warnings`: conflicts such as filename polarity disagreement, tissue ambiguity, non-flower with anthocyanin-dominant output, or missing blank/QC.
- `filename_schema_conflicts`: hard-stop naming conflicts such as flower/nonflower contradiction or multiple plant part signals.

If the route is missing, the analysis is incomplete. If `continue_allowed=false`, stop and report the stop reason. If the route is `unknown_plant`, `nonflower_broad_plant`, or `nonplant`, do not use a narrow fruit/anthocyanin table as the final result.

If `plant_rule_packages` is not empty, read `plant_specific_lcmsms_rules.md` before annotation. Use the matching plant package for expected chemical classes, tissue cautions, and literature-target expansion. If `plant_rule_basis=multiple_plant_specific_packages`, stop because the sample prefix is ambiguous or mixed.

After `audit_dual_conversion.py` writes `dual_conversion_audit.json`, rerun `infer_analysis_route.py` with `--conversion-audit`. If mzML polarity contradicts the filename polarity, mzML polarity wins for all later adduct, fragment, library, SIRIUS, and manuscript-table checks. This prevents NEG features from being interpreted as POS sodium adducts, or POS features from being forced into NEG `[M-H]-` logic.

## Route Packages

### Fruit

Use for berries, fruit pulp, peel, pomace, juice, and fruit developmental stages.

Expected classes:
- organic acids and sugar acids;
- phenolic acids and hydroxycinnamates;
- flavonol/flavone/flavanonol glycosides;
- flavanols and procyanidins;
- anthocyanins in positive mode when tissue/color/method supports them;
- ellagitannins, stilbenes, and other fruit phenolics when fragments support them.

Anthocyanins are normal positive-ion targets in fruit, but still require diagnostic aglycone fragments, adduct/formula consistency, and DAD/PDA or standards for exact naming.

### Flower

Use only when metadata or file naming clearly says flower, petal, blossom, floral tissue, or equivalent.

Expected classes:
- anthocyanins and acylated anthocyanins;
- flavonol/flavone glycosides;
- phenolic acids;
- pigments and co-pigments;
- volatile or specialized flower metabolites only when the method/data support them.

Flower mode prioritizes anthocyanins in POS only when raw evidence supports them; exact glycoside position still requires standards, same-method RT anchors, DAD/PDA, or strong orthogonal evidence.

### Nonflower Broad Plant

Use when the user says non-flower but does not specify leaf, root, stem, seed, fruit, or processed product.

Default behavior:
- Do not assume flower chemistry.
- Do not allow an anthocyanin-dominant paper table unless the raw evidence and matrix metadata strongly support anthocyanins.
- Treat anthocyanins as `downweighted_rule_package` by default: report them as high-priority review only when diagnostic fragments are strong; they cannot dominate the manuscript-main table without independent support.
- Prioritize broad plant phenolics, organic acids, flavonoid glycosides, tannins, lipids, chlorophyll-related features, terpenoids, alkaloid-like features, and contaminants/background review according to actual MS/MS evidence.

If the result is mostly anthocyanins or flower pigments, trigger `route_bias_warning=anthocyanin_dominant_in_nonflower` and rebuild from the raw feature universe with nonflower routing.

### Leaf

Expected classes:
- phenolic acids and flavonoid glycosides;
- chlorophylls, pheophytins, chlorophyll catabolites, and porphyrin-like ions;
- galactolipids, phospholipids, sphingolipids, fatty acids, and wax/cuticle compounds;
- terpenoids, alkaloids, glucosinolates, plant hormones, and conjugates when botanically plausible;
- pesticides, plasticizers, detergents, solvents, and other background contaminants.

Leaf calls involving lipids/chlorophyll-like species need blank/QC and peak-shape review before manuscript-main promotion.

### Root

Expected classes:
- phenolic acids;
- lignans and lignin-derived phenolics;
- terpenoids, triterpenoid/saponin-like features;
- alkaloids or species-specific defense metabolites when plausible;
- organic acids and sugar conjugates;
- soil/media/background contaminants.

Avoid fruit/flower pigment dominance unless metadata, color chemistry, and MS/MS evidence support it.

### Stem or Branch

Expected classes:
- phenolic acids;
- flavonoid glycosides;
- lignans/lignin-related compounds;
- tannins and condensed phenolics;
- terpenoids and bark/wood defense compounds;
- contaminants from handling or extraction.

Use conservative family names when no tissue-specific standard or literature target layer exists.

### Seed

Expected classes:
- lipids, phospholipids, acylglycerols, fatty acids;
- phenolics, tannins, flavonoids;
- alkaloids, cyanogenic glycosides, glucosinolates, or species-specific storage/defense metabolites when plausible.

Seed lipid-rich calls require blank/QC and adduct grouping before manuscript-main promotion.

### Unknown Plant

Use when the sample is plant-derived but tissue is unknown.

Rules:
- Run broad exploratory discovery.
- Do not produce a narrow tissue-specific final table.
- Keep exact names conservative unless multiple independent evidence layers agree.
- Report expected false negatives and route uncertainty.

### Nonplant or Heavily Different Chemistry

Do not force this plant skill onto pharmacology screens, environmental samples, food adulterants, microbial cultures, mammalian biofluids, or contaminant-only studies. Use only for raw QA and exploratory feature reporting unless a separate domain-specific rule package is created.

## Bias Detection Rules

Trigger a route-bias warning when any of these occur:

- `anthocyanin_dominant_in_nonflower`: more than one third of manuscript-main rows are anthocyanins/pigments in nonflower_broad_plant, unknown_plant, leaf, root, stem_branch, or seed mode without explicit support.
- `single_class_dominance`: one chemical class accounts for more than two thirds of manuscript-main rows while public-library and raw feature layers show broader plausible chemistry.
- `filename_metadata_conflict`: filename/folder suggests one polarity or tissue, but mzML/metadata/user statement indicates another.
- `mgf_only_final_table_risk`: a paper-style table was made from MGF-only screening without feature-table/PeakView/blank/QC support.
- `library_name_overfit`: public-library names are specific, but formula/adduct/MS2/RT evidence supports only a class or family.

When a warning triggers, demote affected rows to supplementary/review and rebuild the manuscript-main table from routed evidence.

## Minimum Route Report

Every final report must include a short route paragraph:

`Route: <sample_matrix>; polarity: <polarity_from_raw>; processing strength: <processing_strength>; dominant allowed packages: <allowed_rule_packages>; downweighted packages: <downweighted_rule_packages>; blocked claims: <blocked_claims>.`

If the user asks for a simple answer, translate this into plain language, e.g. "This is non-flower broad plant data, so flower pigment calls are allowed only as review unless stronger evidence is present."
