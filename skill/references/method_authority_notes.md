# Method Authority Notes

Use these notes to justify workflow choices and explain limitations in reports.

## Priority Sources

- Core method and matrix references are listed in `core_lcmsms_literature.md`; use them to design target layers, explain evidence levels, and justify workflow choices.
- Computational tooling, GitHub projects, and reusable code patterns are listed in `computational_ms_tooling.md`; read it before adding parsers, matchers, library cleaning, network, ML similarity, or pipeline scripts.
- MSI / Chemical Analysis Working Group minimum reporting standards: metabolite confidence levels require clear distinction between confirmed, putatively annotated, class-level, and unknown features.
- GNPS Feature-Based Molecular Networking documentation: use feature tables plus MS/MS spectral summaries/MGF; spectral library and network support are evidence layers, not final proof.
- MS-DIAL documentation: use LC-MS feature detection/alignment and annotation exports when they exist; treat them as stronger than MGF fallback after QC audit.
- MZmine documentation: use chromatogram/feature extraction, alignment, isotope/adduct review, and exportable feature evidence when a validated batch exists.
- SIRIUS/CSI:FingerID/CANOPUS documentation: use formula, structure, and class predictions as second-layer support, not Level 1 confirmation.
- Anthocyanin HPLC-DAD-ESI-MS literature: berry anthocyanins are commonly characterized with ESI positive mode plus DAD/UV-visible absorbance and MS/MS aglycone fragments; exact sugar position still needs standards, RT anchors, or strong same-method evidence.

## Practical Consequences

- Negative-only raw data will under-report or demote anthocyanins.
- MGF-only discovery can find candidates, but cannot replace chromatographic feature tables, blank/QC filtering, or manual EIC review.
- DAD/PDA lambda max supports class calls but cannot be copied from literature into a dataset-specific table.
- Exact positional isomers and glycoside linkage/position require standards or validated RT anchors.
- High-priority review candidates can move to the main table only after independent evidence layers agree.
- Fruit and leaf samples need different default rule packages because tissue chemistry and matrix interferences are not the same.
- Manual, supervisor, or prior Excel tables must be audited against raw features and must never define the whole candidate universe by themselves.
- Literature targets must expand and audit the search space, but they cannot confirm current-sample peaks without matching raw RT, m/z, MS/MS, and standards or orthogonal evidence for exact claims.
