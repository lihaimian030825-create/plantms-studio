# Core LC-MS/MS Literature for the Skill

Use this file when optimizing the skill, deciding evidence levels, building literature target layers, or explaining why a candidate is main-table, supplementary, review-only, or not reportable. These references are evidence guides, not raw-data replacements. Literature occurrence alone never confirms a peak in the current dataset.

## Method and Reporting References

1. Sumner et al. 2007. Proposed minimum reporting standards for chemical analysis: Chemical Analysis Working Group, Metabolomics Standards Initiative. Metabolomics 3:211-221. DOI: https://doi.org/10.1007/s11306-007-0082-2  
   Skill use: require method metadata, sample prep, instrument conditions, standards, raw data provenance, and explicit confidence language.

2. Schymanski et al. 2014. Identifying small molecules via high resolution mass spectrometry: communicating confidence. Environmental Science & Technology 48:2097-2098. DOI: https://doi.org/10.1021/es5002105  
   Skill use: report confidence levels; distinguish confirmed standards, probable structures, tentative candidates, classes, and unknowns.

3. Nothias et al. 2020. Feature-based molecular networking in the GNPS analysis environment. Nature Methods 17:905-908. DOI: https://doi.org/10.1038/s41592-020-0933-6  
   Skill use: preserve feature-level rows before library/network annotation; use molecular networking as an evidence layer, not as final proof.

4. Tsugawa et al. 2015. MS-DIAL: data-independent MS/MS deconvolution for comprehensive metabolome analysis. Nature Methods 12:523-526. DOI: https://doi.org/10.1038/nmeth.3393  
Skill use: use feature extraction/deconvolution and aligned feature tables over raw MGF-only candidate lists when usable outputs exist.

5. Pluskal et al. 2010. MZmine 2: Modular framework for processing, visualizing, and analyzing mass spectrometry-based molecular profile data. BMC Bioinformatics 11:395. DOI: https://doi.org/10.1186/1471-2105-11-395  
   Skill use: treat chromatographic feature detection, visualization, and parameter audit as core evidence before final tables.

6. Duehrkop et al. 2019. SIRIUS 4: a rapid tool for turning tandem mass spectra into metabolite structure information. Nature Methods 16:299-302. DOI: https://doi.org/10.1038/s41592-019-0344-8  
   Skill use: use SIRIUS/CSI support as formula/class/structure prioritization only; do not upgrade to confirmed without standards.

7. Ruttkies et al. 2016. MetFrag relaunched: incorporating strategies beyond in silico fragmentation. Journal of Cheminformatics 8:3. DOI: https://doi.org/10.1186/s13321-016-0115-9  
   Skill use: use in-silico fragmentation and database ranking as a second-layer rescue/prioritization route, not as standalone identification.

## Sea Buckthorn / Plant Matrix References

8. Pop et al. 2013. UHPLC/PDA-ESI/MS analysis of the main berry and leaf flavonol glycosides from different Carpathian Hippophae rhamnoides L. varieties. Phytochemical Analysis 24:484-492. DOI: https://doi.org/10.1002/pca.2460  
   Skill use: for sea buckthorn, prioritize flavonol glycosides, especially isorhamnetin, quercetin, and kaempferol glycoside families; use PDA/ESI/MS evidence as a target layer, not direct confirmation.

9. Roesch et al. 2004. Structural investigations of flavonol glycosides from sea buckthorn pomace by NMR spectroscopy and HPLC-ESI-MSn. Journal of Agricultural and Food Chemistry 52:4039-4046. DOI: https://doi.org/10.1021/jf0306791  
   Skill use: treat sea buckthorn flavonol glycoside sugar position/linkage as unresolved without standards, same-method RT anchors, NMR, or strong orthogonal evidence.

10. Zheng et al. 2019. Analysis on the constituents of branches, berries, and leaves of Hippophae rhamnoides L. by UHPLC-ESI-QTOF-MS and their anti-inflammatory activities. Natural Product Communications. DOI: https://doi.org/10.1177/1934578X19871404  
   Skill use: adapt tissue mode for branches/leaves/berries; expect berries to emphasize flavonol glycosides and leaves/branches to show stronger ellagitannin/phenolic complexity.

## Operating Rules Derived From These Papers

- Start from raw feature evidence, then add library, literature, SIRIUS/MetFrag, PubChem, and manual tables as layers.
- Step 5 and Step 6 must remain connected: Step 5 builds the open candidate universe; Step 6 adds evidence to every candidate or visibly leaves the candidate unsupported. Do not score only a formatted final table.
- Use MSI/Schymanski-style language in Step 6. Without authentic standards, same-method RT, precursor, and MS/MS, a row cannot be called confirmed even if public libraries, SIRIUS, PubChem, and literature agree.
- Public MS/MS library matches support probable/tentative annotation only when precursor tolerance, spectral similarity, shared fragments, polarity/adduct, and source accession are recorded.
- SIRIUS/CSI/CANOPUS and MetFrag support formula, structure ranking, or class calls; they cannot resolve exact positional isomers or create Level 1 confirmation by themselves.
- Molecular networking and Spec2Vec/MS2DeepScore-style similarity support family propagation and review prioritization; they do not identify compounds alone.
- Maintain peak-level rows until standards, RT anchors, or PeakView prove that repeated names are true duplicates.
- Literature can add expected compound families, fragments, adducts, RT order, and matrix plausibility.
- Literature cannot create Level 1 confirmation, cannot fill missing dataset-specific lambda max, and cannot resolve exact isomers alone.
- For sea buckthorn and related plant tissues, screen beyond a narrow flavonoid list: flavonol glycosides, proanthocyanidins, ellagitannins, phenolic acids, organic acids, lipids/chlorophyll-related features in leaves, and contaminant/background candidates.
