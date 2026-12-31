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
    # contrôle n° 75 (CAF 95, 26-121731) : « serrurerie, stores et volets roulants » reste, comme les volets de Vélizy
    "menuiserie": (("menuis", "volets? roul", "stores?\\b"), ("cloture", "portail", "serrurerie", "metallerie", "couverture", "zinguerie",
                                       "cuisine", "froid")),   # contrôle n° 19 : matériel de cuisine des collèges
    "peinture": (("peint",), ("signalisation horizontale", "marquage", "faux plafond", "faux-plafond", "cloison",
                              "platrerie", "plaquiste")),
    "cvc": ((), ("branchements plomb", "branchement plomb", "branchements en plomb")),
    # contrôle n° 27 : « tranchées communes pour la viabilisation électrique et gaz » = travaux publics (1 avis)
    "electricite": ((), ("signalisation horizontale", "ascenseur", "tranchee")),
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
    "electricite": ("electri", "eclairage", "courant f", "courants f", "courant electr", "cablage", "luminaire", "photovolt", "alarme", "ssi",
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
    "couverture": ("photovoltaiques?", "couverture (permanente|legere|provisoire)",
                   # contrôle n° 44 : « couvertures complémentaires de prévoyance et de frais de santé » (Région Occitanie)
                   "couvertures? complementaires?.*(prevoyance|sante|mutuelle|assurance)", "couvertures? (du |des |de )?(risques?|frais de sante|prevoyance)", "toiles? tendues?", "batiment de couverture",
                   "couverture (de |des |du |d un |d une )?(deux |\\d+ )?(courts?|terrains?|tennis|piscines?|bassins?|patinoire)"),
}


def illuminations_jointes(lot: str, lots) -> bool:
    """« Pose et dépose des illuminations » quand un autre lot du même avis est l'éclairage public (Marchiennes, 26-125187, 28/12/2026) :
    la fiche est déjà affichée, elle nomme aussi ce lot. Les illuminations seules restent dehors (décision du 24/12)."""
    o = plat(lot)
    return bool(re.search(r"\billuminations?\b", o) and re.search(r"\b(?:de)?poses?\b|entretien|maintenance|installation|montage", o)
                and any(re.search(r"eclairages? publics?", plat(l)) for l in lots if l != lot))


def hors_metier(metier: str, texte: str) -> bool:
    o = plat(texte)
    if metier == "electricite":
        # Relevé du 24/12/2026 : « éclairage public, signalisation tricolore et illuminations festives » est un marché
        # d'électricien ; les illuminations ou décors seuls restent dehors. Une « tranchée couverte » est un tunnel.
        o = o.replace("tranchee couverte", "tunnel")
        if re.search(r"eclairages? public|tricolore", o):
            o = re.sub(r"\b(?:illuminations?|decors)\b", " ", o)
        # 29/12/2026 : « Éclairage, vidéo surveillance et barriérage » (26-124747), « contrôle d'accès, interphonie, vidéoprotection »
        # (26-122110) sont des lots d'électricien ; la vidéosurveillance seule reste dehors.
        if re.search(r"eclairage|electri|courants? f|interphon|controles? d.acces|\balarmes?\b", o):
            o = re.sub(r"\bvideo ?(?:protection|surveillance)\b", " ", o)
        # 31/12/2026 : même règle pour « électricité CFO/CFA, télécommunications, VDI, fibre optique, SSI » (Forcalquier, 26-119925)
        if re.search(r"electricite|courants? f", o):
            o = re.sub(r"\bfibres? optiques?\b|\btelephonie\b", " ", o)
    # contrôle n° 45 : signalétique de chantier, d'hôpital et balisage de pistes VTT codés en électricité (3 contrats)
    if metier == "electricite" and re.search(r"signaletique|panneautique|\bpistes? (?:de )?vtt\b", o) \
            and not re.search(r"electri|eclairage|lumineu|tricolore|courants? f", o):
        return True
    # contrôle n° 78 (26-115733) : une réfection d'étanchéité suivie d'un générateur photovoltaïque est un marché de couvreur
    if metier == "electricite" and re.search(r"^(?:(?!photovolt|solaire).)*(?<![a-z])(?:etancheite|couverture)(?![a-z]).*photovolt", o) \
            and not re.search(r"electri|eclairage|courants? f|\bcf[oa]\b|centrale|ombriere", o):
        return True
    # contrôle n° 43 (déchèterie de Rochefort) : « Etanchéité - Couverture - Bac-acier - Photovoltaïque » est un lot de
    # couvreur. Le photovoltaïque n'exclut que s'il est nommé avant l'étanchéité, la couverture ou la charpente.
    if metier == "couverture" and not re.search(r"centrale|ombriere|conception|exploitation", o):
        # 30/12/2026 (contrôle n° 78, 26-115733) : « CNRS CEMES – étanchéité… » : ce qui précède le mot du couvreur ne compte pas,
        # sauf un mot du photovoltaïque ou de l'électricité.
        for _ in range(3):      # l'avis répète parfois l'intitulé (« … Photovoltaïque | … Photovoltaïque »)
            o = re.sub(r"^((?:(?!photovolt|solaire|electri|panneau|production).)*?(?<![a-z])"
                       r"(?:etancheite|couverture|charpente)(?![a-z]).*?)(?<![a-z])photovoltaiques?(?![a-z])", r"\1", o)
    if any(re.search(rf"\b{m}\b", o) for m in EXCLUS.get(metier, ())):
        return True
    # contrôle n° 28 : « réfection d'étanchéité du sol » de restaurants universitaires en couverture (1 avis)
    if metier == "couverture" and re.search(r"\betancheite (du|des|de la|de) (sols?|dalles?|bassins?|cuvelages?|parkings?)\b", o) \
            and not re.search(r"\b(toit|toits|toiture|toitures|couverture|terrasses?)\b", o):
        return True
    # contrôle n° 31 : « Lot n°5 maçonnerie – VRD – sols durs – faïences – étanchéité » (Péone) : l'étanchéité d'un lot
    # de maçon ou de gros œuvre n'est pas un travail de couvreur (3 lots sur les pages couverture).
    # 24/12/2026 (piscine de Wattrelos) : « étanchéité liquide, carrelage, faïence » est un lot de carreleur.
    if metier == "couverture" and re.search(r"etanch", o) \
            and (re.search(r"\b(maconnerie|gros.oeuvre|demolition|curage|vrd)\b", o)
                 or re.search(r"\b(carrelages?|faiences?)\b", o) and not re.search(r"\bterrasses?\b", o)) \
            and not re.search(r"couv|toit|zing|charpent", o):
        return True
    # 30/12/2026 (26-111257, centre de stockage de déchets) : « dispositif d'étanchéité par géomembrane » est du terrassement ;
    # l'étanchéité d'un réservoir d'eau ou d'un bassin n'est pas un travail de couvreur.
    if metier == "couverture" and re.search(r"etanch", o) and re.search(r"geomembrane|\breservoirs?\b|chateaux? d.eau|\bbassins?\b", o) \
            and not re.search(r"couv|toit|zing|charpent|terrasse", o):
        return True
    # 24/12/2026 (26-124996, Isère) : « couverture de livres » d'une médiathèque, en tête des appels d'offres de couvreur.
    # Mesuré sur les 783 avis BOAMP parus depuis juin 2025 dont l'objet dit « couverture ».
    if metier == "couverture" and not re.search(r"toit|zing|charpent|etanch|bardage|tuile|ardoise|bac acier", o) and re.search(
            r"\bcouvertures? (?:de |des |du |d |en )?(?:\w+ (?:et |ou )?(?:de |des )?)?(?:livres?|documents?|ouvrages imprimes)\b"
            r"|\b(?:livres?|documents?) en couvertures?\b"
            r"|\bcouvertures? (?:sociale|sante|photographique|photo|video|ecrite|mediatique|thermique|wifi|mobile|radio|reseau|de change)\b"
            r"|\bcouvertures? (?:de |des |du |d )?(?:evenements?|alveoles?|casiers?)\b", o):
        return True
    # 24/12/2026 (26-116310, Nord) : l'étanchéité des ouvrages d'eau pluviale des routes est un travail de voirie.
    if metier == "couverture" and re.search(r"etanch", o) and re.search(r"\bdes routes\b|\broutes? (?:departementale|nationale)s?\b|\bouvrages? d.art\b", o) \
            and not re.search(r"couv|toit|zing|charpent", o):
        return True
    # contrôle n° 30 : « Peinture, isolation par l'extérieur, ravalement, bardage, sols souples » (Lattes, lot 6) en
    # couverture par le seul mot « bardage ». Un lot de bardage seul reste (11 lots, métier de couvreur-bardeur).
    if metier == "couverture" and re.search(r"\b(peinture|ravalement)", o) \
            and not re.search(r"couv|toit|etanch|charpent|zinc|zingu", o):
        return True
    # contrôle n° 36 : accord-cadre « de travaux de voirie : chaussées, trottoirs… » (Toulouse Métropole) codé en
    # couverture par l'acheteur. Seul cas sur 805 contrats ; l'électricité (feux, éclairage) n'est pas concernée.
    if metier != "electricite" and re.search(r"\btravaux de voirie\b", o):
        return True
    # contrôle n° 57 (CHU de Nantes, lot 4) : « cloisons sèches, plateries staff » est un lot de plaquiste. « cloison » seul
    # reste (cloisons modulables ou de bureaux : agenceur), « cloisons sèches - portes intérieures bois » aussi.
    if metier == "menuiserie" and re.search(r"cloisons? seches?|plat(?:r)?eries?\b|plaquiste", o) \
            and not any(re.search(rf"\b{m}", o) for m in MOTS_METIER["menuiserie"] if m != "cloison"):
        return True
    # Regard extérieur du 26/12 : « Vitrerie, Occultation » (Saint-Denis, 26-113399) et les vitraux d'une église
    # (26-120427) sur les pages peinture. « Peinture, vitrerie » reste.
    if metier == "peinture" and re.search(r"\bvitr(?!if)", o) and not re.search(r"\b(?:peint|ravalement|revetement|sols?\b)", o):
        return True
    garde, mots = HORS_METIER.get(metier, ((), ()))
    if any(m in o for m in mots) and not any(re.search(rf"\b{g}", o) for g in garde):
        return True
    autre = any(n in o for m, noms in NOMS_METIER.items() if m != metier for n in noms)
    # en début de mot : « eau » ne doit pas se trouver dans « nouveau », ni « gaz » dans « gazon »
    return autre and not du_metier(metier, o)


def du_metier(metier: str, texte_plat: str) -> bool:
    return any(re.search(rf"\b{w}", texte_plat) for w in MOTS_METIER[metier])


def controle_seul(texte: str) -> bool:
    """« Contrôle annuel des SSI et vérifications périodiques » : un organisme agréé (Apave, Socotec), pas un
    artisan (contrôle n° 25). Gardé s'il y a aussi de l'entretien, de la maintenance ou des travaux."""
    o = plat(texte)
    return bool(re.search(r"\bverifications?\b|\bcontroles? (reglementaires?|periodiques?|annuels?)\b", o)) \
        and not re.search(r"\b(entretien|maintenance|travaux|depannage|reparations?)\b", o)


def lot_electricien(metier: str, lot: str) -> bool:
    """« Électricité, VMC », « électricité, chauffage électrique » : un lot d'électricien, où un plombier-chauffagiste
    ne peut pas répondre seul (contrôle n° 26, 26-120369). Seulement si l'électricité vient en premier et si la
    part CVC n'est que de la ventilation ou du chauffage électrique."""
    if metier != "cvc":
        return False
    o = re.sub(r"^\W*(lot\s*n?°?\s*\d+\s*[:\-–]?\s*)?", "", plat(lot))
    if not o.startswith("electri"):
        return False
    reste = re.sub(r"\b(vmc|ventilation|chauffage electrique|chauffages electriques)\b", " ", o)
    return not any(re.search(rf"\b{w}", reste) for w in MOTS_METIER["cvc"])


_CORPS = ("curage", "demolition", "maconnerie", "gros oeuvre", "menuiserie", "serrurerie", "metallerie", "platrerie",
          "plaquiste", "cloison", "faux plafond", "faux-plafond", "peinture", "plomberie", "electricite", "chauffage",
          "ventilation", "carrelage", "revetement", "sols", "couverture", "charpente", "etancheite", "vrd",
          "terrassement", "facade", "isolation", "ascenseur")


def lot_tous_corps(lot: str) -> bool:
    """« Lot 1 : curage, maçonnerie, menuiseries, serrurerie, plâtrerie, faux plafonds, … peinture, plomberie » :
    un lot tous corps d'état, pour une entreprise générale, pas pour un artisan seul (contrôle n° 28, 26-120225).
    Six corps d'état nommés ou plus ; à cinq, on trouve encore de vrais lots de second œuvre (« plâtrerie,
    isolation, menuiseries intérieures, peinture, carrelage »), gardés."""
    o = plat(lot)
    return len({c for c in _CORPS if c in o}) >= 6 or bool(re.match(r"\W*(?:lot\s*(?:n\W*)?\d+\W*)?tce\b", o))      # « TCE (démolition, … » (26-113455)


# Familles de métiers, pour savoir combien d'autres métiers un lot demande.
_FAMILLES = {
    "maçonnerie": r"\b(?:macon|gros.?oeuvre|pierres?\b|beton|demolition|terrassement|vrd\b)",
    "plâtrerie": r"\b(?:cloison|doublage|platrerie|plaquiste|plafond|faux.plafond)", "sols": r"\b(?:sols?\b|carrelage|faience)",
    "peinture": r"\b(?:peint|ravalement)", "menuiserie": r"\bmenuis", "métallerie": r"\b(?:serrurerie|metallerie|charpente metal)",
    "couverture": r"\b(?:couvert|toiture|zingu|etanch)", "charpente": r"\bcharpente(?! metal)",
    "électricité": r"\b(?:electri|courants? f|cfo\b|cfa\b)", "plomberie": r"\b(?:plomb|sanitaire)",
    "chauffage": r"\b(?:chauff|cvc\b|ventil|vmc\b|clim)"}
_SIENNES = {"electricite": {"électricité"}, "cvc": {"plomberie", "chauffage"}, "couverture": {"couverture", "charpente"},
            "peinture": {"peinture", "sols"}, "menuiserie": {"menuiserie", "charpente"}}


def plusieurs_metiers(metier: str, lot: str) -> bool:
    """Le lot demande au moins deux métiers en plus du sien. Regard extérieur du 26/12 (peinture, chapelle de Saint-Denis,
    26-123742) : « la peinture au milieu de la liste, et la fiche ne me prévient pas ». Mesuré : 15 avis distincts."""
    o = plat(lot)
    return sum(bool(re.search(r, o)) for f, r in _FAMILLES.items() if f not in _SIENNES[metier]) >= 2
