# Computational MS Tooling and Code Patterns

Use this file when improving scripts, choosing Python libraries, designing reproducible workflows, adding spectral similarity methods, or borrowing implementation ideas from open-source MS projects. Use mature libraries over handwritten parsers when they fit the local workflow. Do not copy code blindly; check licenses, preserve citations, and adapt patterns only when they fit the local workflow.

## Core Open-Source Projects and Papers

1. matchms  
   Paper: Huber et al. 2020, Journal of Open Source Software. DOI: https://doi.org/10.21105/joss.02411  
   Code: https://github.com/matchms/matchms  
   Borrow: spectrum import/export, metadata cleaning, peak filtering, cosine-style similarity workflows, reproducible MS/MS comparisons.

2. matchms library cleaning pipeline  
   Paper: de Jonge et al. 2024, Journal of Cheminformatics. DOI: https://doi.org/10.1186/s13321-024-00878-1  
   Code/citation path: https://github.com/matchms/matchms  
   Borrow: standardize public libraries before matching; keep raw and cleaned library versions separate; log every cleaning/filtering step.

3. Spec2Vec  
   Paper: Huber et al. 2021, PLOS Computational Biology. DOI: https://doi.org/10.1371/journal.pcbi.1008724  
   Code: https://github.com/iomega/spec2vec  
   Borrow: embedding-based spectral similarity as a rescue/review layer for structurally related candidates, not as confirmation.

4. MS2DeepScore  
   Paper: Huber et al. 2021, Journal of Cheminformatics. DOI: https://doi.org/10.1186/s13321-021-00558-4  
   Code: https://github.com/matchms/ms2deepscore  
   Borrow: learned structural-similarity scoring as optional second-layer prioritization when enough local spectra or pretrained models are available.

5. OpenMS / pyOpenMS  
   Papers: Röst et al. 2014, Proteomics. DOI: https://doi.org/10.1002/pmic.201300246; Pfeuffer et al. 2024, Nature Methods. DOI: https://doi.org/10.1038/s41592-024-02197-7  
   Code: https://github.com/OpenMS/OpenMS  
   Docs: https://pyopenms.readthedocs.io/  
   Borrow: feature maps, mzML handling, chromatographic feature extraction, reproducible command-line pipelines, and PSI-format discipline.

6. pymzML  
   Paper: Bald et al. 2012, Bioinformatics. PMID: https://pubmed.ncbi.nlm.nih.gov/22302572/  
   Code: https://github.com/pymzml/pymzML  
   Borrow: direct mzML random access and spectrum-level audits when vendor software or feature tables are unavailable.

7. Pyteomics  
   Code: https://github.com/levitsky/pyteomics  
   Docs: https://pyteomics.readthedocs.io/  
   Borrow: lightweight readers and mass-calculation utilities when only simple mzML/MGF/mass-table support is needed.

8. MZmine  
   Code: https://github.com/mzmine/mzmine  
   Docs: https://mzmine.github.io/mzmine_documentation/  
   Borrow: batch-parameter discipline, feature detection/alignment concepts, isotope/adduct grouping, MS2 scan pairing by precursor m/z and retention time, and exportable feature evidence. Use batch XML as a reproducibility artifact; do not claim MZmine evidence until exported feature rows are available.

9. MS-DIAL / MsdialWorkbench  
   Site/docs: https://systemsomicslab.github.io/compms/msdial/main.html  
   Code: https://github.com/systemsomicslab/MsdialWorkbench  
   Borrow: vendor/mzML import coverage, untargeted metabolomics/lipidomics workflow structure, deconvolution outputs, and explicit scan-matching logic. Treat method/project files and exported tables as required evidence, not optional convenience files.

10. ProteoWizard  
   Code: https://github.com/ProteoWizard/pwiz  
   Site: https://proteowizard.sourceforge.io/  
   Borrow: conversion manifests, vendor-format conversion discipline, mzML/MGF dual-route conversion, and conversion QA.

11. GNPS workflows and documentation  
   Docs: https://ccms-ucsd.github.io/GNPSDocumentation/  
   Code: https://github.com/CCMS-UCSD/GNPS_Workflows  
Borrow: feature-based molecular networking export expectations, public-library accession/USI preservation, and workflow transparency. Preserve feature ID, precursor m/z, RT, and linked MS2 spectrum ID so every library/network hit traces back to a chromatographic feature.

## Engineering Rules to Adopt

- Use structured readers for mzML/MGF/MSP whenever available; avoid ad hoc string parsing except as a fallback with audit output.
- Keep raw, cleaned, matched, and curated tables as separate files. Never overwrite upstream evidence.
- Every script must expose CLI arguments for input tables, tolerances, output directory, and optional metadata.
- Every matching step must write parameters: precursor tolerance, fragment tolerance/bin size, minimum shared fragments, score threshold, polarity/adduct handling, library file, and database version/date when known.
- Use at least two complementary similarity layers for difficult cases: conventional cosine/modified cosine plus optional Spec2Vec/MS2DeepScore/network support.
- Treat ML similarity as prioritization and clustering support, not identification proof.
- Do not cite Spec2Vec or MS2DeepScore scores unless trained model files were supplied and `scripts/build_ml_similarity_evidence.py` wrote score rows. Package installation alone is only a preflight state.
- Build tests on small MGF/mzML snippets and known expected counts before trusting a new parser or matcher.
- Preserve feature IDs through every table so formatted paper rows can always be traced back to raw spectra.
- When feature tables and MGF spectra are generated separately, run an explicit RT+m/z link audit before annotation. Do not let a high-scoring MS2 spectrum name a different chromatographic MS1 feature.
- Use both absolute Da and ppm tolerances for feature-to-MS2 linking when possible. A conservative default is 0.01 Da or 10 ppm plus about 0.20 min RT tolerance; change it only when instrument/method validation supports a different window.
- External GUI/console tools are evidence only after they write auditable outputs. Installed software, a successful preflight, or a prepared command is not evidence for a compound.
- Do not invent MS-DIAL, MZmine, or OpenMS feature-picking parameters. Use validated method files, batch XML, project exports, or clearly label the route as blocked/configuration-required.
- Keep a reusable feature-extraction parameter profile table for matrix/tissue/polarity-specific starting values, but never treat the profile as proof that peak picking was correct.
- Required reproducible pipeline outputs: manifest JSON, count ladder CSV, curation-gap audit CSV, and human-readable report.
- After peak detection and MS1-MS2 linkage, execute reference enrichment in this fixed order: experimental MS/MS library match, PubChem exact-entity resolution, then bounded literature discovery. Preserve stable feature IDs, library accession/USI, PubChem CID/URL/formula agreement, DOI/URL, and whether paper-specific chemical fields were actually extracted.
- PubChem is a chemical entity registry, not an experimental MS/MS spectral library. CrossRef is discovery metadata, not compound evidence. Exact names without a PubChem entity or a strong experimental-library match must be demoted to an isomer/family candidate.
- Manage local experimental libraries with `manage_spectral_library.py`. Preserve source/version/license metadata, original and normalized files, spectrum usability counts, and SHA-256; never silently replace an older library version.
- Every full peak-first run must emit an MS2 acquisition-gap list from the accepted feature table and feature-MS2 linkage audit. Rank it for targeted MS2 or iterative-exclusion DDA, but label that rank as acquisition priority rather than identity confidence.
- When a GitHub project has a tested implementation that fits the task, use its package/API or copy the design pattern with attribution instead of rewriting the algorithm from memory.
