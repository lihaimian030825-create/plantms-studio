# Compound-Class MS/MS and Adduct Rules

Use this file after `analysis_route` is available and before manuscript-table promotion. These rules convert common plant LC-MS/MS expert checks into explicit gates. They support tentative annotation only; they do not create confirmed identities without standards.

## Common Adduct Rules

Core ESI rule:
- In positive mode, first check `[M+H]+`; then review `[M+Na]+`, `[M+K]+`, `[M+NH4]+`, water-loss ions, and dimers only when chemistry and coelution support them.
- In negative mode, first check `[M-H]-`; then review formate/acetate/chloride adducts, water-loss ions, and dimers only when solvent/additive context supports them.
- If mzML metadata gives POS or NEG, use that polarity for all adduct checks. Do not let filename AUTO inference override mzML polarity.
- A candidate cannot enter the manuscript-main table if observed precursor m/z does not match any allowed adduct for the raw polarity.
- If both a neutral formula/adduct and an in-source fragment explain a feature, keep it in review until chromatographic evidence resolves it.

Common monoisotopic mass shifts to check:
- POS `[M+H]+`: +1.007276
- POS `[M+Na]+`: +22.989218
- POS `[M+K]+`: +38.963158
- POS `[M+NH4]+`: +18.033823
- NEG `[M-H]-`: -1.007276
- NEG `[M+Cl]-`: +34.969402
- NEG `[M+HCOO]-`: +44.998201
- NEG `[M+CH3COO]-`: +59.013851

Sources:
- Analytical and Bioanalytical Chemistry adduct annotation review: https://doi.org/10.1007/s00216-020-03019-3
- Waters common ESI adduct table: https://support.waters.com/KB_Chem/Other/WKB67428_What_are_common_adducts_in_ESI_Mass_Spectrometry

## Anthocyanins

Best route:
- POS mode and measured DAD/PDA visible absorbance support when a same-method PDA/DAD artifact exists. Without that artifact, keep lambda max blank and rely on MS/MS evidence only.
- For flavylium anthocyanins, include molecular cation `[M]+` where chemically appropriate; do not force every POS anthocyanin into neutral `[M+H]+`.

Diagnostic aglycone ions:
- pelargonidin: m/z 271
- cyanidin: m/z 287
- delphinidin: m/z 303
- peonidin: m/z 301
- petunidin: m/z 317
- malvidin: m/z 331

Common neutral losses:
- hexose: 162.0528
- deoxyhexose: 146.0579
- pentose: 132.0423
- glucuronic acid: 176.0321
- rutinoside: 308.1107
- sambubiose/disaccharide isomer: 294.0951 or class-specific equivalent
- acetylhexose: 204.0634
- coumaroylhexose: 308.0896

Promotion rule:
- Manuscript-main requires precursor/adduct consistency plus the correct anthocyanidin fragment or strong same-method/DAD/library support.
- If aglycone fragment is absent or conflicting, report a broader `anthocyanin glycoside isomer` or demote to review.
- Keep glycoside position unresolved without standards, DAD/RT anchors, or strong same-method literature.

Sources:
- LC-MS anthocyanin quantification method chapter: https://doi.org/10.1007/978-1-0716-3826-2_10
- Sensitive LC-MS method for anthocyanins and common anthocyanidins: https://www.mdpi.com/2297-8739/3/2/18

## Flavonol and Flavonoid Glycosides

Expected aglycone/class fragments:
- quercetin aglycone: commonly m/z 301 in NEG and m/z 303 in POS-related fragment logic.
- kaempferol aglycone: commonly m/z 285 in NEG and m/z 287 in POS-related fragment logic.
- isorhamnetin aglycone: commonly m/z 315 in NEG and m/z 317 in POS-related fragment logic.
- myricetin aglycone: commonly m/z 317 in NEG and m/z 319 in POS-related fragment logic.
- apigenin aglycone: commonly m/z 269 in NEG and m/z 271 in POS-related fragment logic.
- luteolin aglycone: commonly m/z 285 in NEG and m/z 287 in POS-related fragment logic.

Common sugar/acyl losses:
- hexose: 162.0528
- deoxyhexose/rhamnose: 146.0579
- pentose: 132.0423
- glucuronic acid: 176.0321
- rutinoside/neohesperidoside: 308.1107
- caffeoyl: 162.0317
- coumaroyl: 146.0368
- feruloyl: 176.0473

Promotion rule:
- A named flavonoid glycoside must match precursor/adduct and show either expected aglycone fragment or strong experimental library/standard/RT evidence.
- If precursor formula implies disaccharide but name says hexoside, rename conservatively or demote.
- Do not resolve 3-O/7-O position, sugar identity, or linkage from mass alone.

Sources:
- Systematic characterization of flavonoid fragmentation: https://www.mdpi.com/1420-3049/29/22/5246
- LC-MS/DIA flavonoid profiling example: https://pubs.rsc.org/en/content/articlehtml/2024/ra/d4ra01384k

## Phenolic Acids and Hydroxycinnamates

Priority NEG-mode logic:
- Phenolic acids often annotate best in NEG as `[M-H]-`.
- Small organic acids and phenolic acids need careful RT review; late RT for very polar acids suggests coelution or wrong assignment.

Useful fragments and losses:
- quinic acid fragment: m/z 191
- caffeic acid-related: m/z 179 and 135
- ferulic acid-related: m/z 193 and 134/149 depending spectrum
- p-coumaric acid-related: m/z 163 and 119
- gallic acid-related: m/z 169 and 125
- protocatechuic acid-related: m/z 153 and 109
- chlorogenic/caffeoylquinic acid candidates: require m/z 191 plus caffeoyl-related evidence or RT/library support.

Promotion rule:
- Report caffeoylquinic, coumaroylquinic, or feruloylquinic acid isomers as unresolved unless standards or same-method RT anchors resolve 3-/4-/5-position.
- One diagnostic fragment alone is review, not manuscript-main, unless supported by strong library, SIRIUS/formula, and RT plausibility.

Sources:
- LC-MS/MS polyphenol review: https://pmc.ncbi.nlm.nih.gov/articles/PMC7346120/
- PhenolicsDB authentic phenolics MS/MS data resource: https://www.cooperstonelab.com/PhenolicsDB/index.html

## Proanthocyanidins / Procyanidins

Expected fragmentation families:
- quinone methide cleavage;
- heterocyclic ring fission;
- retro-Diels-Alder fragmentation;
- benzofuran formation in some PA spectra.

Common class logic:
- Catechin/epicatechin monomer has m/z 289 in NEG `[M-H]-`.
- B-type procyanidin dimers often appear around m/z 577 in NEG.
- A-type procyanidin dimers are typically 2 Da lower than corresponding B-type due to the additional ether linkage.
- Higher oligomers and galloylated forms require conservative class naming unless fragmentation and charge state are clear.

Promotion rule:
- Do not assign exact linkage type, stereochemistry, or degree of polymerization from weak library name alone.
- A-type/B-type wording needs precursor mass and PA fragmentation support.
- Large oligomers without clean MS2 stay review or class-level.

Sources:
- Procyanidin comprehensive review: https://pmc.ncbi.nlm.nih.gov/articles/PMC5891158/
- PA fragmentation examples: https://www.ncbi.nlm.nih.gov/pmc/articles/PMC8037856/
- Advanced oligomeric PA analysis: https://doi.org/10.1007/s11101-021-09764-2

## Hydrolyzable Tannins / Ellagitannins

Expected reporter ions:
- ellagic acid-related reporter: m/z 301
- additional ellagitannin reporter ions can include m/z 249 and 275 depending structure and fragmentation.
- galloyl/gallic acid-related fragments can include m/z 169 and 125.

Promotion rule:
- Use `ellagitannin-like`, `galloyl-HHDP-glucose-like`, or `hydrolyzable tannin` when exact structure is not resolved.
- Do not collapse multiple ellagitannin isomers into one exact compound without standards, MSn, NMR, or strong same-method anchors.
- In jaboticaba, cranberry, sea buckthorn non-fruit, and other tannin-rich matrices, keep same-m/z isomers as separate peak-level rows unless proven duplicates.

Sources:
- Targeted ellagitannin screening using reporter ions: https://pmc.ncbi.nlm.nih.gov/articles/PMC6039434/
- Ellagic acid and ellagitannin analytical review: https://www.mdpi.com/2297-8739/11/6/174

## Chlorophylls, Pheophytins, and Chlorophyll Catabolites

Best route:
- Leaf/nonflower green-tissue route; stronger in lipid-soluble extraction and positive or mixed MS conditions depending method.
- DAD/PDA visible-region support is usable only when a same-method PDA/DAD artifact exists.

Route cautions:
- Chlorophyll-related ions can dominate leaf data but are not proof of phenolic identity.
- Demote chlorophyll-like calls without isotope/adduct review, RT plausibility, and MS/MS support.
- Do not report chlorophyll derivatives as manuscript-main in non-leaf routes unless sample matrix and extraction justify them.

Sources:
- Chlorophyll/chlorophyllin LC-HRMS analysis: https://www.mdpi.com/1420-3049/28/10/4012
- Chlorophyll pigment HPLC-MS protocol: https://doi.org/10.1007/978-1-0716-4678-6_27

## Plant Lipids and Waxes

Priority classes:
- fatty acids;
- glyceroglycolipids such as MGDG, DGDG, and SQDG;
- glycerophospholipids;
- sphingolipids;
- cuticular wax and phytosterol-like features.

Promotion rule:
- Use lipid class/family wording unless acyl-chain fragments, adduct family, isotope pattern, and RT behavior support exact species.
- In leaf data, lipids are valid matrix features; in fruit/flower phenolic workflows, keep broad lipid hits as review unless the user asks for lipidomics.
- Require blank/QC review for plasticizers, detergents, and surfactant-like lipid hits.

Sources:
- Plant lipidomics review: https://doi.org/10.1007/s44307-024-00017-9
- State of the art in plant lipidomics: https://academic.oup.com/molecular-omics/article/17/6/894/8286612
- Plant galactolipid/sulfolipid LC-ESI-MS/MS example: https://www.ncbi.nlm.nih.gov/pmc/articles/PMC9965601/

## Manuscript-Table Evidence Gate

Promote to manuscript-main tentative only when all applicable conditions hold:
- route is clear and not blocked;
- raw polarity and adduct are consistent;
- precursor m/z error is within the selected main-table tolerance;
- MS/MS contains class-appropriate diagnostic fragments or a strong experimental library match;
- RT and tissue/matrix plausibility are not contradictory;
- no major formula/name conflict appears from SIRIUS, PubChem, library, or known formula checks;
- support limitations are stated: no standards means no Level 1; no blank means no background-clean claim; no QC means no reproducibility claim; no DAD/PDA means no measured lambda max.

Demote to supplementary/review when:
- only one weak diagnostic fragment supports the name;
- exact isomer, sugar linkage, or acyl position is unresolved;
- public library gives a specific name but precursor/adduct or formula evidence is incomplete;
- literature occurrence is the main support;
- feature is MGF-only without chromatographic review.

Do not report when:
- precursor/adduct conflicts with raw polarity;
- MS1 formula and MS2 identity contradict the proposed name;
- peak has contaminant/background evidence and no blank/QC/manual evidence rescues it;
- no MS2 or class-diagnostic evidence is present for a named compound.
