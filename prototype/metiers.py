"""Lotavis — ce qui sort d'un métier. Utilisé par echeances.py (contrats) et site_gen.py (appels d'offres)."""
from __future__ import annotations

import re
import unicodedata


def plat(t: str | None) -> str:
    """Minuscules sans accents : « Communications numeriques » et « communications numériques » se valent."""
    return "".join(c for c in unicodedata.normalize("NFD", (t or "").lower()) if unicodedata.category(c) != "Mn")


# (mots qui gardent la fiche, mots qui la sortent) : « menuiserie et serrurerie » reste, « serrurerie » seule sort.
HORS_METIER = {
    # contrôle n° 15 : « charpente – couverture – zinguerie » en menuiserie, « faux plafond et cloisons » en peinture
    "menuiserie": (("menuis",), ("cloture", "portail", "serrurerie", "metallerie", "couverture", "zinguerie",
                                       "cuisine", "froid")),   # contrôle n° 19 : matériel de cuisine des collèges
    "peinture": (("peint",), ("signalisation horizontale", "marquage", "faux plafond", "faux-plafond", "cloison",
                              "platrerie", "plaquiste")),
    "cvc": ((), ("branchements plomb", "branchement plomb", "branchements en plomb")),
    "electricite": ((), ("signalisation horizontale", "ascenseur")),
    # Le code « charpente » couvre aussi la charpente métallique et la chaudronnerie (contrôle n° 5).
    # contrôle n° 22 : « Lot 3 : enveloppe, façade ossature bois, paille, menuiseries extérieures … bardage » en
    # couverture. Le bardage cité dans un lot de façade ne garde plus la fiche ; un lot « bardage métallique » reste.
    # « ossature » essayé puis retiré : il sortait « Ossatures, couverture, bardage » et « Ossatures- Charpente- Bardage ».
    "couverture": (("couvert", "toit", "etanch", "zingu"),
                   ("charpente metallique", "chaudronnerie", "serrurerie", "tuyauterie", "metallerie", "facade")),
}
# Le code CPV est saisi par l'acheteur, parfois pour tout le marché et pas pour le lot : « lot 1 peinture »
# rangé en couverture (contrôle n° 4). Si l'objet nomme un autre métier et pas le sien, la fiche sort.
MOTS_METIER = {
    "electricite": ("electri", "eclairage", "courant", "cablage", "luminaire", "photovolt", "alarme", "ssi",
                    "incendie", "groupe electrogene", "haute tension", "basse tension"),
    "cvc": ("chauff", "plomb", "clim", "ventil", "sanitaire", "cvc", "thermi", "froid", "gaz", "chaud", "vmc",
            "eau", "pompe", "aeraul", "frigor"),
    "couverture": ("couvert", "toit", "etanch", "charpent", "zingu", "bardage", "gouttiere"),
    "peinture": ("peint", "revetement", "ravalement", "sols", "vitrerie"),
    "menuiserie": ("menuis", "bois", "fenetre", "porte", "volet", "agencement", "parquet", "cloison", "store"),
}
NOMS_METIER = {"electricite": ("electricite",), "cvc": ("plomberie", "chauffage"), "couverture": ("etancheite",),
               "peinture": ("peinture",), "menuiserie": ("menuiserie", "menuiseries")}
# Exclusions par mot entier. « décors » ne doit pas trouver « de Corse » (revue de code du 21/12/2026).
EXCLUS = {
    "electricite": ("illumination", "illuminations", "decors", "communications numeriques", "fibre optique",
                    "fibres optiques", "video ?protection", "video ?surveillance", "telephonie"),
    # « couverture » au sens d'abri : une structure tous corps d'état, pas un travail de couvreur
    # (contrôle n° 13 : courts de tennis de Garches, d'Étampes ; toiles tendues de La Plagne)
    # contrôle n° 18 : centrales photovoltaïques (conception, exploitation) rangées en couverture
    "couverture": ("photovoltaiques?", "couverture (permanente|legere|provisoire)", "toiles? tendues?", "batiment de couverture",
                   "couverture (de |des |du |d un |d une )?(deux |\\d+ )?(courts?|terrains?|tennis|piscines?|bassins?|patinoire)"),
}


def hors_metier(metier: str, texte: str) -> bool:
    o = plat(texte)
    if any(re.search(rf"\b{m}\b", o) for m in EXCLUS.get(metier, ())):
        return True
    garde, mots = HORS_METIER.get(metier, ((), ()))
    if any(m in o for m in mots) and not any(re.search(rf"\b{g}", o) for g in garde):
        return True
    autre = any(n in o for m, noms in NOMS_METIER.items() if m != metier for n in noms)
    # en début de mot : « eau » ne doit pas se trouver dans « nouveau », ni « gaz » dans « gazon »
    return autre and not du_metier(metier, o)


def du_metier(metier: str, texte_plat: str) -> bool:
    return any(re.search(rf"\b{w}", texte_plat) for w in MOTS_METIER[metier])
