# Plant x Tissue Priority Rules

Use this file after `analysis_route` and plant-specific package selection. Apply these rules together with `compound_class_msms_rules.md`. These are priority and demotion rules, not proof of identity.

## General Interpretation

- Fruit/pulp/peel priority classes are phenolics, organic acids, anthocyanins in colored fruit, flavonols, and proanthocyanidins.
- Leaf rules add chlorophylls, pheophytins, lipids, waxes, plant hormones, and stronger contaminant/background review.
- Stem/branch rules add lignans, lignin-related phenolics, tannins, terpenoids, and handling/extraction background.
- Root rules add lignans, terpenoid/saponin-like features, soil/media background, and defense metabolites.
- Seed rules add lipids, fatty acids, storage compounds, tannins, and defense metabolites.
- If a file says `nonflower` but no real part is given, stop before annotation; do not use broad nonflower as a substitute for part-specific routing.

## Sea Buckthorn

Fruit / berry / pulp:
- Priority: isorhamnetin/quercetin/kaempferol glycosides, organic acids, phenolic acids, proanthocyanidins, flavanols, lipophilic berry components if extraction supports them.
- POS review: anthocyanins only when raw POS MS/MS plus DAD/color/standard/RT evidence supports them; they must not dominate by default.
- Main-table caution: exact flavonol glycoside sugar position/linkage remains unresolved without standards or RT anchors.

Leaf:
- Priority: flavonol glycosides, phenolic acids, tannin/ellagitannin-like features, chlorophyll-related ions, lipids/waxes, terpenoids.
- Downweight: fruit anthocyanin assumptions and fruit organic-acid dominance.
- Require blank/QC or manual review for chlorophyll/lipid-rich main-table calls.

Stem / branch:
- Priority: phenolic acids, flavonoid glycosides, lignans/lignin-related compounds, tannins, terpenoids, bark/wood defense metabolites.
- Downweight: fruit pigment calls unless raw evidence is strong.

Seed:
- Priority: lipids/fatty acids, phenolics, tannins, storage/defense metabolites.
- Downweight: fruit-pulp anthocyanin profile assumptions.

## Blue Honeysuckle / Haskap

Fruit / berry:
- Priority: anthocyanins in POS or DAD-supported routes, cyanidin glycosides, caffeoylquinic/chlorogenic acid isomers, flavonols, flavan-3-ols, procyanidins, organic acids.
- NEG route: emphasize phenolic acids and flavonoids; do not infer lack of anthocyanins from NEG-only evidence.
- Main-table caution: exact anthocyanin position and sugar linkage unresolved without standards/DAD/RT anchors.

Leaf / stem / non-fruit:
- Priority: broad phenolics, flavonoids, chlorophyll/lipid review for leaf, lignin-related compounds for stem.
- Downweight: berry anthocyanin-dominant tables unless the raw matrix evidence supports them.

## Physalis / Guniang / Cape Gooseberry

Fruit / berry / pulp:
- Priority: withanolide-like and physalin-like specialized metabolites, phenolic acids, flavonoids, organic acids, carotenoid/lipid-soluble review classes when extraction supports them.
- Main-table caution: exact withanolide/physalin names require strong MS/MS/formula and preferably standards, NMR, or high-quality same-family literature.

Husk / calyx:
- Priority: withanolides/physalins, phenolics, defense metabolites.
- Downweight: pulp-only fruit metabolite assumptions.

Leaf / stem:
- Priority: withanolide/physalin-like defense metabolites, flavonoids, chlorophyll/lipid background, terpenoids.
- Require conservative class names unless strong support exists.

## Mulberry

Dark/purple/black fruit:
- Priority: cyanidin and pelargonidin glycoside families, flavonols, rutin/quercetin-family candidates, phenolic acids, flavan-3-ols, procyanidins.
- POS route: anthocyanins are plausible if aglycone fragments and adducts match.
- Main-table caution: color and maturity matter; do not force anthocyanins into white/immature fruit without raw evidence.

Leaf:
- Priority: flavonoids, phenolic acids, chlorophyll/lipid background, alkaloid-like sugar mimic review.
- Downweight: fruit anthocyanin profile assumptions.

Stem / branch / root:
- Priority: phenolics, flavonoids, lignin-related compounds, defense metabolites.
- Keep exact names conservative without species/tissue-specific literature support.

## Jaboticaba / Jabuticaba

Peel / skin:
- Priority: anthocyanins, ellagitannins, gallotannins, gallic acid, ellagic acid derivatives, flavonols.
- POS route: anthocyanins plausible when aglycone fragments support them.
- NEG route: ellagitannins and phenolic acids often strong.

Pulp:
- Priority: organic acids, phenolics, lower anthocyanin emphasis than peel unless raw data show otherwise.

Seed:
- Priority: ellagitannins, hydrolyzable tannins, proanthocyanidins, phenolics.
- Downweight: peel anthocyanin-dominant interpretation.

Leaf / stem:
- Priority: phenolics, tannins, lignin-related compounds, terpenoid review.

## Cranberry

Fruit / berry:
- Priority: A-type and B-type proanthocyanidins, anthocyanins, cyanidin/peonidin glycosides, flavonols, phenolic acids, benzoic acids, organic acids.
- POS route: anthocyanins plausible with aglycone support.
- NEG route: proanthocyanidins, flavonols, and phenolic acids often important.

Peel / cuticle:
- Priority: anthocyanins, flavonols, triterpenoid/wax/lipid-like review features when extraction supports them.

Processed product / extract:
- Priority: PACs and anthocyanins if product metadata supports it.
- Add adulteration/background review. Do not assume raw fruit chemistry for capsules, concentrates, or mixed products.

Leaf / stem:
- Priority: broad phenolics, tannin-like features, chlorophyll/lipid review for leaf.
- Downweight: fruit anthocyanin dominance unless raw evidence supports it.
