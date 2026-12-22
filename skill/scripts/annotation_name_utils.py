from __future__ import annotations

import re


def clean_name(value: str | None) -> str:
    text = (value or "").strip().lower().replace("\xa0", " ")
    text = text.replace("−", "-").replace("–", "-").replace("—", "-")
    text = text.replace("\u2212", "-").replace("\u2013", "-").replace("\u2014", "-")
    text = text.replace("o-", "o ").replace("-o", " o")
    text = re.sub(r"\([^)]*\)", " ", text)
    text = text.replace("+", "")
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


SYNONYMS = {
    "caffeoylglucose": "caffeoyl glucose",
    "caffeoyl glucose": "caffeoyl glucose",
    "caffeoyl hexoside": "caffeoyl hexoside",
    "chlorogenic acid": "caffeoylquinic acid",
    "neochlorogenic acid": "caffeoylquinic acid",
    "cryptochlorogenic acid": "caffeoylquinic acid",
    "3 caffeoylquinic acid": "caffeoylquinic acid",
    "3 o caffeoylquinic acid": "caffeoylquinic acid",
    "4 caffeoylquinic acid": "caffeoylquinic acid",
    "4 o caffeoylquinic acid": "caffeoylquinic acid",
    "5 caffeoylquinic acid": "caffeoylquinic acid",
    "5 o caffeoylquinic acid": "caffeoylquinic acid",
    "caffeoylquinic acid isomer": "caffeoylquinic acid",
    "dicaffeoylquinic acid isomer": "dicaffeoylquinic acid",
    "catechin": "catechin epicatechin",
    "epicatechin": "catechin epicatechin",
    "catechin epicatechin isomer": "catechin epicatechin",
    "gallocatechin": "gallocatechin epigallocatechin",
    "epigallocatechin": "gallocatechin epigallocatechin",
    "gallocatechin epigallocatechin isomer": "gallocatechin epigallocatechin",
    "p coumaric acid": "coumaric acid",
    "trans p coumaric acid": "coumaric acid",
    "rutin": "quercetin rutinoside",
    "rutin quercetin rutinoside": "quercetin rutinoside",
    "quercetin 3 o rutinoside": "quercetin rutinoside",
    "quercetin 3 rutinoside": "quercetin rutinoside",
    "quercetin o dihexoside": "quercetin dihexoside",
    "quercetin 3 hexoside pentoside": "quercetin hexoside pentoside",
    "quercetin 3 o rhamnosiy hexoside": "quercetin rhamnosyl hexoside",
    "quercetin acetyl hexoside": "quercetin acetyl hexoside",
    "luteolin 7 o glucoside": "luteolin 7 glucoside",
    "luteolin 7 glucoside": "luteolin 7 glucoside",
    "luteolin 7 o rutinoside": "luteolin rutinoside",
    "luteolin o hexose o deoxyhexoside": "luteolin hexose deoxyhexoside",
    "cyanidin 3 o glucoside": "cyanidin 3 glucoside",
    "cyanidin 3 o rutinoside": "cyanidin 3 rutinoside",
    "cyanidin rutinoside coumaroylhexoside isomer": "cyanidin rutinoside coumaroylhexoside isomer",
    "cyanidin 3 o sophoroside": "cyanidin 3 sophoroside",
    "delphinidin 3 o glucoside": "delphinidin 3 glucoside",
    "delphinidin 3 o rutinoside": "delphinidin 3 rutinoside",
    "peonidin 3 o glucoside": "peonidin 3 glucoside",
    "peonidin 3 o rutinoside": "peonidin 3 rutinoside",
    "pelargonidin 3 o glucoside": "pelargonidin 3 glucoside",
    "isorhamnetin 3 o rutinoside": "isorhamnetin rutinoside",
    "kaempferol 3 o rutinoside": "kaempferol rutinoside",
    "naringin": "naringenin neohesperidoside rutinoside",
    "narirutin": "naringenin neohesperidoside rutinoside",
    "naringenin neohesperidoside": "naringenin neohesperidoside rutinoside",
    "naringenin rutinoside": "naringenin neohesperidoside rutinoside",
    "hesperidin": "hesperetin neohesperidoside rutinoside",
    "neohesperidin": "hesperetin neohesperidoside rutinoside",
    "hesperetin rutinoside": "hesperetin neohesperidoside rutinoside",
    "hesperetin neohesperidoside": "hesperetin neohesperidoside rutinoside",
    "eriocitrin": "eriodictyol neohesperidoside rutinoside",
    "neoeriocitrin": "eriodictyol neohesperidoside rutinoside",
    "eriodictyol rutinoside": "eriodictyol neohesperidoside rutinoside",
    "eriodictyol neohesperidoside": "eriodictyol neohesperidoside rutinoside",
    "diosmin": "diosmetin glycoside",
    "diosmetin rutinoside": "diosmetin glycoside",
}


def normalize_name(value: str | None) -> str:
    cleaned = clean_name(value)
    return SYNONYMS.get(cleaned, cleaned)


def family_key(value: str | None) -> str:
    name = normalize_name(value)
    if "trihydroxycinnamoylquinic" in name:
        return "trihydroxycinnamoylquinic acid family"
    if "dicaffeoylquinic acid" in name:
        return "dicaffeoylquinic acid family"
    if "caffeoylquinic acid" in name:
        return "caffeoylquinic acid family"
    if "coumaroylquinic" in name or "coumaroylquinic acid" in name:
        return "coumaroylquinic acid family"
    if "caffeoyl" in name and any(token in name for token in ("glucose", "hexoside", "glycoside", "conjugate")):
        return "caffeoyl conjugate family"
    if "coumaroyl" in name and any(token in name for token in ("glucose", "hexoside", "glycoside", "conjugate")):
        return "coumaroyl conjugate family"
    if "gallic acid" in name or "gallic acid related" in name:
        return "gallic acid family"
    if "quinic acid" in name and "caffeoyl" not in name and "coumaroyl" not in name:
        return "quinic acid family"
    if "ellagic acid" in name and any(token in name for token in ("xylopyranoside", "glycoside", "conjugate")):
        return "ellagic acid conjugate family"
    hydrolyzable_tokens = (
        "hydrolyzable tannin",
        "ellagitannin",
        "pedunculagin",
        "castalin",
        "castalagin",
        "vescalagin",
        "casuariin",
        "casuarictin",
        "tellimagrandin",
        "tellemagrandin",
        "galloyl hhdp",
        "hhdp galloyl",
        "trisgalloyl",
        "trigalloy",
        "tetragalloyl",
        "digalloyl",
    )
    if any(token in name for token in hydrolyzable_tokens):
        return "hydrolyzable tannin family"
    if "catechin epicatechin" in name:
        return "catechin epicatechin family"
    if "gallocatechin epigallocatechin" in name:
        return "gallocatechin epigallocatechin family"
    if name.startswith("quercetin") or name == "quercetin rutinoside":
        return "quercetin/flavonol glycoside family"
    if name.startswith("isorhamnetin"):
        return "isorhamnetin/flavonol glycoside family"
    if name.startswith("kaempferol"):
        return "kaempferol/flavonol family"
    if name.startswith("luteolin"):
        return "luteolin/flavone glycoside family"
    if name.startswith("naringenin"):
        return "naringenin/flavanone glycoside family"
    if name.startswith("hesperetin"):
        return "hesperetin/flavanone glycoside family"
    if name.startswith("eriodictyol"):
        return "eriodictyol/flavanone glycoside family"
    if name.startswith("diosmetin"):
        return "diosmetin/flavone glycoside family"
    if name.startswith("cyanidin") and "rutinoside" in name:
        return "cyanidin rutinoside/coumaroylhexoside family"
    return name


def is_unresolved_family_name(value: str | None) -> bool:
    name = normalize_name(value)
    text = clean_name(value)
    return (
        "isomer" in text
        or "unresolved" in text
        or "family" in family_key(value)
        or name in {"caffeoylquinic acid", "dicaffeoylquinic acid", "catechin epicatechin"}
        or name.endswith("hexoside")
        or name.endswith("rutinoside")
        or name.endswith("pentoside")
        or name.endswith("dihexoside")
    )


def exact_name_requires_isomer_protection(value: str | None) -> bool:
    text = clean_name(value)
    normalized = normalize_name(value)
    if normalized in {
        "catechin epicatechin",
        "gallocatechin epigallocatechin",
        "caffeoylquinic acid",
        "dicaffeoylquinic acid",
        "naringenin neohesperidoside rutinoside",
        "hesperetin neohesperidoside rutinoside",
        "eriodictyol neohesperidoside rutinoside",
    }:
        return True
    positional_or_sugar_tokens = (
        "glucoside",
        "galactoside",
        "rutinoside",
        "neohesperidoside",
        "hexoside",
        "pentoside",
        "sophoroside",
        "glucuronide",
    )
    return (
        "isomer" in text
        or "unresolved" in text
        or any(token in text for token in positional_or_sugar_tokens)
    )
