# Peak-First Feature Workflow

Use this reference when a run misses human peaks, reports peaks with no visible EIC, or produces an MGF-derived table that disagrees with PeakView/manual review. This file is a hard correction to the old failure mode: an MS2 scan is not a chromatographic peak.

## Method Basis

- MZmine assigns MS2 scans to an existing feature list by precursor m/z and retention time. The feature exists first; MS2 is attached only when it falls within tolerances. Source: MZmine documentation, MS2 scan pairing, https://mzmine.github.io/mzmine_documentation/module_docs/featdet_ms2_scan_pairing/ms2_scan_pairing.html
- GNPS feature-based molecular networking bridges feature-processing tools such as MZmine, OpenMS, MS-DIAL, MetaboScape, XCMS, and Progenesis QI. It requires feature-based outputs rather than loose MS2 names. Source: GNPS FBMN documentation, https://ccms-ucsd.github.io/GNPSDocumentation/featurebasedmolecularnetworking/
- MS-DIAL processing includes peak picking, deconvolution, compound identification, and peak alignment before downstream analysis. Source: MS-DIAL tutorial, https://systemsomicslab.github.io/mtbinfo.github.io/MS-DIAL/tutorial.html
- OpenMS FeatureFinderMetabo assembles mass traces into metabolite features from centroided LC-MS data. Source: OpenMS documentation, https://openms.de/documentation/TOPP_FeatureFinderMetabo.html
- pyOpenMS describes feature detection as detection of 2D features in a series of MS1 scans. Source: pyOpenMS feature detection docs, https://pyopenms.readthedocs.io/en/latest/user_guide/feature_detection.html

## Non-Negotiable Rule

For manuscript-main tentative identification, run the workflow in this order:

1. Create or obtain a chromatographic feature candidate: vendor/PeakView/SCIEX OS export, MS-DIAL, MZmine, OpenMS, or mzML-derived EIC feature evidence.
2. Verify feature reality from MS1/EIC/XIC: target RT signal, apex, peak width, local peak points, and no obvious flat baseline/noise-only trace.
3. Attach MS2 to the feature by precursor m/z and RT/apex proximity. The MS2 event must be near the EIC apex or explicitly marked as off-apex review.
4. Annotate only after the feature and MS2 link pass. Diagnostic fragments, libraries, PubChem, SIRIUS, literature, and networks are evidence layers after the peak exists.

Never promote a row from MGF alone. MGF contains MS2 scan records; it does not prove a chromatographic peak, peak boundary, peak apex, blank behavior, or QC stability.

## Required Artifact Gate

Before any row can enter `manuscript_main_tentative`, at least one peak-reality artifact must exist:

- accepted vendor/PeakView/SCIEX OS feature export with RT, m/z, area/intensity, and MS2 link;
- accepted MS-DIAL/MZmine/OpenMS feature table plus feature-to-MGF link audit;
- mzML-derived `eic_peak_image_audit.csv` with `local_peak_status=local_peak_pass` and no fatal flags;
- filled PeakView/manual review table with EIC pass and MS1-MS2 alignment pass.

For paper-main rows, require one of:

- `eic_status=eic_extracted`, or
- manual PeakView `eic_peak_shape=pass` and `ms2_near_apex=yes`.

Rows with `local_peak_pass` but `eic_status=review` belong in high-priority review unless manual review resolves coelution, neighboring dominant peak, shoulder/split peak, broad peak, or off-apex MS2.

Rows with no EIC signal, flat/noise-only trace, missing target RT peak, or off-apex MS2 must be `do_not_report_without_more_evidence` even if the MS2 fragments look chemically plausible.

## MGF Fallback Interpretation

MGF fallback can:

- mine diagnostic MS2 fragments;
- build a high-recall target universe;
- find candidates for EIC/PeakView review;
- support a row after feature evidence has passed.

MGF fallback cannot:

- create a manuscript-main peak by itself;
- prove a real chromatographic peak;
- prove MS1-MS2 apex alignment;
- provide peak area/quantification;
- replace blank/QC/PDA/DAD evidence.

## Failure Pattern to Catch

If a row was created from an MS2 scan at RT `x`, but the EIC/XIC at precursor m/z around RT `x` is flat, missing, dominated by a neighboring apex, or has no local peak, mark:

- `peak_reality_status=eic_failed_or_no_peak`
- `final_bucket=do_not_report_without_more_evidence`
- `failure_reason=MS2_scan_not_a_chromatographic_peak`

Do not keep polishing the name. Rebuild from peak-first evidence.
