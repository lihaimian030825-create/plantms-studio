# Plant-Specific LC-MS/MS Literature Rule Packages

Use this file after filename routing and before annotation when the parsed plant/sample prefix matches one of the plants below. These rules are literature-derived target-expansion and plausibility rules. They do not confirm identities in the current dataset. Raw RT, precursor m/z, adduct, polarity, MS/MS fragments, peak evidence, and evidence gates remain authoritative.

## Common Use Rules

- Use plant-specific rules to prioritize candidate classes, diagnostic fragment review, and literature-target back-search.
- Use SCI Q1 and high-impact-factor food chemistry, phytochemistry, analytical chemistry, metabolomics, and plant-specialized journals first for manuscript-supporting rules.
- Record journal, year, DOI/URL, quartile source, and quartile check date before using a paper as final-table support.
- Use lower-quartile papers, theses, broad reviews, official software docs, and database pages only for exploratory target expansion, method design, or gap checking unless the user explicitly asks otherwise.
- Do not use plant occurrence in literature as proof that the current raw feature is the same compound.
- Keep exact isomer, sugar linkage, acylation position, and polymerization degree unresolved unless standards, same-method RT anchors, DAD/PDA, NMR, or strong orthogonal evidence are available.
- If plant-specific rules conflict with raw polarity, precursor/adduct, or MS/MS evidence, raw evidence wins.
- If the tissue/matrix route is leaf, stem, root, seed, flower, peel, pulp, or nonflower, apply both the tissue rules and the plant-specific rules; the stricter demotion rule wins.

## Citron / Citrus Peel

Package id: `citrus_citron_literature_rules`

Aliases:
- `citron`
- `citrus`
- `citrus_medica`
- `xiangyuan`
- `fructus_citri`
- `medical_citron`

Priority classes:
- flavanone glycosides in peel and fruit, especially naringin/narirutin, hesperidin/neohesperidin, eriocitrin, and related rutinoside/neohesperidoside isomers;
- flavone and flavonol glycosides, including apigenin/luteolin/quercetin/kaempferol glycoside families and C-glycoside/O-glycoside conflicts;
- polymethoxyflavones and methoxyflavone review candidates when the method and polarity support them;
- coumarins and furocoumarins as citrus-peel review classes;
- phenolic acids and glycosides, including caffeoylquinic, feruloylquinic, p-coumaroylquinic, gallic/protocatechuic/caffeic/ferulic/sinapic acid families;
- limonoids such as limonin/nomilin-like candidates as review unless precursor/adduct and MS2 agree strongly;
- small organic acids such as citric, malic, quinic, and succinic acids when early RT and MS/MS are plausible.

Route cautions:
- Citrus peel has many same-mass isomers. Do not choose naringin vs narirutin, hesperidin vs neohesperidin, or exact glycoside position without standards, same-method RT anchors, or strong literature RT order under a comparable method.
- In NEG mode, rutin/quercetin rutinoside is expected around `[M-H]-` 609.146, while hesperidin/neohesperidin are around `[M-H]-` 609.181. These are different formulas and must not be merged.
- If a senior/manual table contains citrus targets, run target back-search before open-discovery gating so known citrus peel targets are not lost.
- Treat polymethoxyflavones, limonoids, and coumarins as high-priority review when MS2 is weak, because public library hits are often isomeric or method-dependent.

Manuscript-priority source strategy:
- Use recent Food Chemistry, Journal of Agricultural and Food Chemistry, Phytochemistry, Journal of Chromatography A/B, and Journal of Pharmaceutical and Biomedical Analysis citrus peel LC-MS/MS papers first when adding final support.
- Verify Q1/JCR/SCImago status at analysis time before using a paper as final manuscript support.
- Use broad citrus reviews and non-Q1 papers for target expansion only unless the user asks for exploratory support.

## Sea Buckthorn

Package id: `sea_buckthorn_literature_rules`

Aliases:
- `seabuckthorn`
- `sea_buckthorn`
- `sea-buckthorn`
- `hippophae`
- `hippophae_rhamnoides`
- `shaji`

Priority classes:
- flavonol glycosides, especially isorhamnetin, quercetin, and kaempferol glycoside families;
- phenolic acids and hydroxycinnamates;
- organic acids and sugar acids in fruit;
- proanthocyanidins and tannins when MS/MS supports them;
- ellagitannins or hydrolyzable tannin-like features, especially in non-fruit tissues;
- leaf/stem review classes: chlorophyll-related ions, lipids, waxes, lignans/lignin-related compounds, terpenoids, and contaminants/background.

Route cautions:
- Do not let anthocyanin or flower-pigment calls dominate nonflower, leaf, stem, root, seed, or unknown-plant tables without independent support.
- Do not assign exact flavonol glycoside sugar position/linkage from literature alone.
- Treat repeated flavonol glycoside names at different RTs as possible isomers unless standards or same-method RT anchors resolve them.

Manuscript-priority high-impact sources:
- Journal of Agricultural and Food Chemistry: enhanced LC-MS/MS profiling of sea buckthorn fruit flavonol glycosides. DOI: https://doi.org/10.1021/jf304604v
- Journal of Agricultural and Food Chemistry: structural investigations of sea buckthorn pomace flavonol glycosides by NMR and HPLC-ESI-MSn. DOI: https://doi.org/10.1021/jf0306791
- Journal of Agricultural and Food Chemistry: lipophilic and hydrophilic bioactive compounds in sea buckthorn berries. DOI: https://doi.org/10.1021/acs.jafc.5b00564
- Journal of Agricultural and Food Chemistry: proanthocyanidin profiling in wild sea buckthorn berries. DOI: https://doi.org/10.1021/jf502056f

Representative sources:
- Pop et al. 2013. UHPLC/PDA-ESI/MS analysis of the main berry and leaf flavonol glycosides from Hippophae rhamnoides varieties. DOI: https://doi.org/10.1002/pca.2460
- Roesch et al. 2004. Structural investigations of flavonol glycosides from sea buckthorn pomace by NMR and HPLC-ESI-MSn. DOI: https://doi.org/10.1021/jf0306791
- Zheng et al. 2019. Branches, berries, and leaves of Hippophae rhamnoides by UHPLC-ESI-QTOF-MS. DOI: https://doi.org/10.1177/1934578X19871404
- Review: https://pmc.ncbi.nlm.nih.gov/articles/PMC9366820/

## Blue Honeysuckle / Haskap

Package id: `blue_honeysuckle_literature_rules`

Aliases:
- `bluehoneysuckle`
- `blue_honeysuckle`
- `haskap`
- `lonicera`
- `lonicera_caerulea`
- `lanjingguo`
- `lanjingling`

Priority classes:
- anthocyanins in fruit, especially cyanidin glycosides in positive-ion or DAD-supported routes;
- hydroxycinnamic acids and caffeoylquinic/chlorogenic acid isomers;
- flavonols, flavones, and flavan-3-ols;
- procyanidins when oligomer MS/MS evidence is present;
- iridoids, triterpenes, organic acids, and ascorbic-acid-related context as review classes.

Route cautions:
- Fruit anthocyanin calls are plausible, but exact glycoside position remains unresolved without standards, DAD/PDA, or same-method RT anchors.
- Negative-only data can under-report anthocyanins; do not infer absence from NEG alone.
- For non-fruit blue honeysuckle tissues, demote fruit anthocyanin-dominant outputs unless raw and matrix evidence support them.

Manuscript-priority high-impact sources:
- Journal of Agricultural and Food Chemistry: characterization and quantification of blue honeysuckle anthocyanins and phenolics by HPLC-DAD. DOI: https://doi.org/10.1021/jf030509o
- Journal of Agricultural and Food Chemistry: variability of phytochemical properties and bioactive compounds in blue honeysuckle fruit. DOI: https://doi.org/10.1021/jf404109t
- Journal of Agricultural and Food Chemistry: phenolic composition and antioxidant properties of Polish blue honeysuckle. DOI: https://doi.org/10.1021/jf2039839
- Journal of Agricultural and Food Chemistry: constituents and antimicrobial properties of blue honeysuckle. DOI: https://doi.org/10.1021/jf8026233

Representative sources:
- Chaovanalikit et al. 2004. Characterization and quantification of anthocyanins and phenolics of blue honeysuckle genotypes by HPLC-DAD. DOI: https://doi.org/10.1021/jf030509o
- Phenolic profiles and antioxidant activity of Lonicera caerulea: https://pmc.ncbi.nlm.nih.gov/articles/PMC7830503/
- Blue honeysuckle fruit from eastern Russia with HPLC-DAD-ESI/MS: https://pubblicazioni.unicam.it/retrieve/e0ff0075-04db-9bac-e053-1705fe0af019/Food%20and%20Function%2C%20post%20print.pdf

## Physalis / Cape Gooseberry / Guniang

Package id: `physalis_literature_rules`

Aliases:
- `physalis`
- `guniang`
- `cape_gooseberry`
- `goldenberry`
- `groundcherry`
- `physalis_peruviana`
- `physalis_pubescens`
- `physalis_alkekengi`

Priority classes:
- withanolides, physalins, and steroidal lactone-like features;
- phenolic acids and flavonoids;
- carotenoid/lipid-soluble and terpenoid-like review classes when the method supports them;
- organic acids, sugars, vitamins, and small polar fruit metabolites when chromatographic evidence is available;
- husk/calyx route: prioritize phenolics and withanolide-like specialized metabolites above pulp-only assumptions.

Route cautions:
- Do not assign exact withanolide or physalin names from mass or public-library name alone; standards, NMR, or strong literature-fragment support are needed.
- Distinguish fruit/pulp from husk/calyx/leaf because Physalis tissues differ strongly.
- Keep steroidal lactone calls in review unless precursor, adduct, isotope/formula, and MS/MS evidence agree.

Manuscript-priority high-impact sources:
- Journal of Agricultural and Food Chemistry: UPLC-Q-Orbitrap-MS/MS-guided isolation of bioactive withanolides from Physalis fruits. DOI: https://doi.org/10.1021/acs.jafc.3c04311
- Journal of Natural Products: withanolides from Physalis peruviana. DOI: https://doi.org/10.1021/acs.jnatprod.6b01129
- Journal of Agricultural and Food Chemistry: carotenoids and carotenoid esters of red and yellow Physalis. DOI: https://doi.org/10.1021/acs.jafc.7b02514
- Journal of Agricultural and Food Chemistry: glycosidically bound flavor compounds of cape gooseberry fruit. DOI: https://doi.org/10.1021/jf0011743

Representative sources:
- QTOF-ESI MS characterization of Physalis peruviana fruits and husks: https://www.mdpi.com/1420-3049/27/13/4238
- LC-ESI/LTQOrbitrap/MS metabolite profiling of Physalis: https://pmc.ncbi.nlm.nih.gov/articles/PMC10741110/
- Physalis peruviana fruit review: https://repositorio.uchile.cl/bitstream/handle/2250/121543/PUENTE_2011.pdf

## Mulberry

Package id: `mulberry_literature_rules`

Aliases:
- `mulberry`
- `morus`
- `morus_alba`
- `morus_nigra`
- `sangshen`

Priority classes:
- anthocyanins in dark/purple/black fruits, especially cyanidin and pelargonidin glycoside families;
- flavonols and flavonoid glycosides such as quercetin, kaempferol, and rutin-family candidates;
- phenolic acids and hydroxycinnamates;
- flavan-3-ols and procyanidins when MS/MS supports them;
- leaf route review: flavonoids, phenolic acids, alkaloid-like sugar mimics, chlorophyll/lipid background, and contaminants.

Route cautions:
- Anthocyanin dominance depends on fruit color and maturity; do not force anthocyanins into white or immature fruit without raw evidence.
- Keep exact anthocyanin glycoside positions unresolved without standards or same-method DAD/RT support.
- For leaves, demote fruit-pigment assumptions and prioritize leaf phenolics plus background review.

Manuscript-priority high-impact sources:
- Journal of Agricultural and Food Chemistry: review of characteristic components and health benefits of Morus alba fruit. DOI: https://doi.org/10.1021/acs.jafc.7b03614
- Journal of Agricultural and Food Chemistry: phytochemical profiles of different mulberry species. DOI: https://doi.org/10.1021/jf9022228
- Journal of Agricultural and Food Chemistry: quali-quantitative analyses of flavonoids of Morus nigra and related fruits. DOI: https://doi.org/10.1021/jf703709r
- Journal of Agricultural and Food Chemistry: HPLC-FT-ICR MS identification of anthocyanins from berries including mulberry. DOI: https://doi.org/10.1021/acs.jafc.7b02550

Representative sources:
- Morus alba plant bioactive-compound review: https://pmc.ncbi.nlm.nih.gov/articles/PMC8004891/
- Identification of bioactive phytochemicals in mulberries: https://pmc.ncbi.nlm.nih.gov/articles/PMC7023076/
- Mulberry fruit phytochemical changes by ripening stage: https://www.mdpi.com/2311-7524/8/12/1146

## Jaboticaba / Jabuticaba

Package id: `jaboticaba_literature_rules`

Aliases:
- `jaboticaba`
- `jabuticaba`
- `plinia`
- `plinia_cauliflora`
- `myrciaria`
- `myrciaria_cauliflora`
- `jiabao`

Priority classes:
- anthocyanins in peel/skin, especially cyanidin and delphinidin glycosides;
- ellagitannins and hydrolyzable tannins;
- gallotannins, gallic acid, ellagic acid, and ellagic-acid derivatives;
- flavonols such as quercetin/myricetin derivatives;
- seed route: prioritize ellagitannins and proanthocyanidins above pulp anthocyanin assumptions.

Route cautions:
- Peel, pulp, and seed are chemically different; require part-specific route labels when possible.
- Do not collapse ellagitannin isomers or hydrolyzable tannin families into one exact compound without standards or strong MSn evidence.
- Anthocyanin calls are plausible in peel/fruit POS routes, but not sufficient to explain seed/nonflower routes.

Manuscript-priority high-impact sources:
- Journal of Agricultural and Food Chemistry: polyphenol and ellagitannin constituents of jabuticaba. DOI: https://doi.org/10.1021/acs.jafc.6b02929
- Journal of Agricultural and Food Chemistry: metabolite profiling of jaboticaba and related Myrtaceae fruits. DOI: https://doi.org/10.1021/jf301888y
- Journal of Agricultural and Food Chemistry: jaboticabin and related polyphenols from jaboticaba plant parts. DOI: https://doi.org/10.1021/acs.jafc.8b05814
- Food Chemistry: phenolic composition of different jabuticaba species by HPLC-DAD-ESI/MSn. DOI: https://doi.org/10.1016/j.foodchem.2021.129605
- Food Chemistry: flavonols and ellagic acid derivatives in jabuticaba peels by HPLC-DAD-ESI/MSn. DOI: https://doi.org/10.1016/j.foodchem.2018.01.078

Representative sources:
- Polyphenol and ellagitannin constituents of jabuticaba: https://pubs.acs.org/doi/10.1021/acs.jafc.6b02929
- Polyphenols in Jabuticaba peel flours: https://pmc.ncbi.nlm.nih.gov/articles/PMC10094258/
- Identification and quantification of phenolic composition from different Jabuticaba species by HPLC-DAD-ESI/MSn. DOI: https://doi.org/10.1016/j.foodchem.2021.129605
- Flavonols and ellagic acid derivatives in jabuticaba peels by HPLC-DAD-ESI/MSn. DOI: https://doi.org/10.1016/j.foodchem.2018.01.078

## Cranberry

Package id: `cranberry_literature_rules`

Aliases:
- `cranberry`
- `vaccinium_macrocarpon`
- `vaccinium`
- `manyuemei`

Priority classes:
- A-type and B-type proanthocyanidins, especially cranberry PAC review features;
- anthocyanins in fruit, especially cyanidin and peonidin galactoside, arabinoside, and glucoside families;
- flavonols such as quercetin and myricetin derivatives;
- phenolic acids, benzoic acids, hydroxycinnamates, and organic acids;
- peel/cuticle review: triterpenoids and wax/lipid-like features when extraction and LC-MS method support them.

Route cautions:
- Do not assign exact proanthocyanidin linkage type or degree of polymerization from a weak library name alone.
- Anthocyanin profiles are cultivar- and maturity-dependent.
- PAC-rich products/supplements require background/adulteration review; do not assume raw fruit chemistry for processed extracts without metadata.

Manuscript-priority high-impact sources:
- Journal of Agricultural and Food Chemistry: HPLC/MS identification of procyanidins and anthocyanins in blueberries and cranberries. DOI: https://doi.org/10.1021/jf001211q
- Journal of Agricultural and Food Chemistry: phenolics of selected cranberry genotypes. DOI: https://doi.org/10.1021/acs.jafc.6b04291
- Journal of Agricultural and Food Chemistry: nontargeted metabolomic study of phenolic variation in cranberry cultivars. DOI: https://doi.org/10.1021/acs.jafc.8b05029
- Journal of Agricultural and Food Chemistry: screening foods containing proanthocyanidins and A-type proanthocyanidins. DOI: https://doi.org/10.1021/jf034815d

Representative sources:
- Cranberry chemical-constituent systematic review: https://pmc.ncbi.nlm.nih.gov/articles/PMC12525006/
- Cranberry anthocyanin profile in Vaccinium macrocarpon cultivars: https://www.mdpi.com/2076-3921/11/2/250
- Identification of procyanidins and anthocyanins in blueberries and cranberries by HPLC/MS. DOI: https://doi.org/10.1021/jf001211q
