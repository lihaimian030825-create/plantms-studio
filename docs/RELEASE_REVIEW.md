# Review context for release 0.14.44

Recent local changes:

- Bounded chromatographic apex selection and explicit distinction between observed apex, algorithm feature RT and MS2 acquisition RT.
- Revalidation of cached feature-MS2 links against current scan metadata and full fragment content.
- Conservative retraceability admission; complete numerical match evidence retained; candidate names remain tentative.
- Peak-grouped result view with explicit selection of a concrete evidence row before manual acceptance or exclusion.
- Current task versions shown by default, with historical versions recoverable from a view-only switch.
- Three-step analysis form, separate route parameter memory, contextual validation and collapsed optional inputs.
- Inert placeholder tabs hidden; application environment settings moved out of routine analysis setup.

Recorded checks included source-level tests, source GUI render checks, packaged GUI/product smoke tests, and a fresh-profile installer check. These checks do not establish chemical identification accuracy.

The fresh-profile installer check observed 600 usable public reference spectra and 403 usable literature rows, and performed synthetic reference-to-self positive/negative matching. It did not process a real raw experiment. The new personal evidence database started empty.

The local ten-sample repair results and any personal data are not part of this snapshot. Real-data performance and correctness require independently authorized datasets and manually verified reference evidence.

The original dependency lock and development packaging spec are retained for inspection. The release was produced from an installed runtime snapshot plus the current GUI executable; a fully portable clean-room build remains a separate reproducibility question.
