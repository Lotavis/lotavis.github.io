"""Lotavis — prototype : note chaque appel d'offres pour un métier du bâtiment (0–100).
Métiers : voir METIERS (electricite, cvc). Le métier se lit dans le nom du fichier d'entrée.

Usage : python3 score.py out/electricite-AAAA-MM-JJ.json
Sortie : out/<même nom>-top.md (classement, meilleurs d'abord)

Règles (v1, à affiner avec de vrais retours) :
- maîtrise d'œuvre / AMO / bureau d'études, ou CPV 71 sans CPV 45 → exclu
- code CPV 4531 (installation électrique) → bonus ; montant et qualifications lus dans `donnees`
- l'objet parle directement d'électricité → fort bonus
- peu de métiers dans l'avis → l'électricité pèse plus lourd
- délai de réponse trop court (< 7 j) → pénalité, expiré → exclu
- type TRAVAUX → bonus (cœur de métier artisan)
"""
from __future__ import annotations

import datetime as dt
import html
import json
import re
import sys
from pathlib import Path

from metiers import illuminations_jointes, plat

# Un métier = mots-clés (objet, noms de lots) + préfixes CPV « cœur de métier » + qualifications.
METIERS = {
    "electricite": {
        "label": "électricité",
        "keywords": ["électri", "electri", "éclairage", "eclairage", "irve", "borne", "photovolta",
                     "cfo", "cfa", "alarme", "vidéoprotection", "videoprotection", "sssi",
                     "onduleur", "groupe électrogène", "groupes électrogènes"],
        "cpv": ["4531"], "quals": ["qualifelec", "qualibat", "rge"],
    },
    "cvc": {
        "label": "chauffage, ventilation, plomberie",
        "keywords": ["chauffage", "plomberie", "sanitaire", "ventilation", "vmc", "cvc", "climatis",
                     "génie climatique", "genie climatique", "chaufferie", "pompe à chaleur", "pac ",
                     "fluides", "eau chaude"],
        "cpv": ["4533"], "quals": ["qualibat", "qualipac", "rge", "qualigaz"],
    },
    "couverture": {
        "label": "couverture, étanchéité",
        "keywords": ["couverture", "étanchéité", "etancheite", "toiture", "zinguerie", "charpente", "bardage"],
        "cpv": ["45261"], "quals": ["qualibat", "rge"],
    },
    "peinture": {
        "label": "peinture",
        "keywords": ["peinture", "revêtement mural", "revetement mural", "ravalement", "vitrerie"],
        "cpv": ["4544"], "quals": ["qualibat", "rge"],
    },
    "menuiserie": {
        "label": "menuiserie",
        "keywords": ["menuiserie", "huisserie", "fenêtre", "fenetre", "serrurerie", "métallerie", "metallerie",
                     "volet roulant", "volets"],
        "cpv": ["4542"], "quals": ["qualibat", "rge"],
    },
}
KEYWORDS = METIERS["electricite"]["keywords"]  # compatibilité


# Mots entiers seulement : « études » seul excluait à tort « Institut d'études… » (vrais travaux).
EXCLUDE = re.compile(r"ma[iî]trise d['’]\s?(?:oe|œ)uvre|assistance à ma[iî]trise|\bamo\b"
                     r"|mission de contr[oô]le|bureau d['’]\s?[ée]tudes|mission d['’]\s?[ée]tudes", re.I)


def walk(o, keys: set, acc: list):
    """Collect values of the given keys anywhere in the notice JSON."""
    if isinstance(o, dict):
        for k, v in o.items():
            if k in keys:
                acc.append(v)
            walk(v, keys, acc)
    elif isinstance(o, list):
        for x in o:
            walk(x, keys, acc)
    return acc


def text(v) -> str:
    return html.unescape(v.get("#text", "") if isinstance(v, dict) else str(v))


def _sans_accent(t: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", (t or "").lower()) if unicodedata.category(c) != "Mn")


# Relevé du 26/12/2026 : 188 avis ouverts lus un par un parce qu'aucune page ne les montrait. Ces expressions nomment le métier
# sans aucun des mots ci-dessus. « Rafraîchissement » seul veut dire repeindre ; « gestion technique » seule est de l'informatique.
EXPRESSIONS = {
    "cvc": re.compile(r"\bchaudieres?\b|\bpompes a chaleur|\b(?:installations?|equipements?) (?:thermiques?|energetiques?)\b|\beau glacee\b"
                      r"|\bgroupes? (?:froids?|de froid|frigorifiques?)\b|\bproduction (?:de froid|froide|frigorifique)\b"
                      r"|\bcta\b|\btraitements? (?:d|de l).air\b"        # Basse-Terre, 26-114615, lot 2 (contrôle n° 74)
                      r"|\brafraichissement (?:thermique|d.air)|\bsystemes? de rafraichissement"),
    # 31/12/2026 : « courant » seul prenait « entretien courant des chaussées » et « main courante » pour de l'électricité
    "electricite": re.compile(r"\bcourants? (?:forts?|faibles?)\b|\bsignalisation (?:lumineuse )?tricolore\b|\bhta\b|\btgbt|\bhaute tension\b|\bpostes? hta?\b|\bpostes? de (?:livraisons?|transformation)\b(?! (?:de |du |en )?gaz)|\bsystemes? de securite incendie\b|\bappels? malades?\b"
                              r"|\bbrasseurs? d.air\b"
                              # gestion technique du bâtiment seule (26-119741) ; « plomberie, chauffage (yc GTB) » reste au chauffagiste
                              r"|^(?!.*(?:chauff|plomb|cvc|ventil|climat)).*(?:\bgt[bc]\b|gestion technique (?:du |des |de )?(?:batiments?|centralisee))"),
    "menuiserie": re.compile(r"\bblocs?[ -]portes?\b|\bmurs?[ -]rideaux?\b|\bagencements?\b"),
}


def a_cle(metier: str, texte: str) -> bool:
    """Mot-clé du métier dans le texte, accents ignorés des deux côtés : « Etanchéité » (sans accent sur le E)
    ne contenait ni « étanchéité » ni « etancheite » (contrôle n° 19 : 2 lots d'étanchéité oubliés)."""
    t = _sans_accent(texte)
    return any(_sans_accent(k) in t for k in METIERS[metier]["keywords"]) \
        or bool(metier in EXPRESSIONS and EXPRESSIONS[metier].search(t))


# Contrôle n° 36 (26-122131, Décines) : l'avis liste 8 lots, et la note des lots 1 à 6 dit « Il n'est pas plus possible
# de candidater à ce lot ». Trois pages invitaient à répondre à un lot fermé. Lu lot par lot sur 1 330 avis : 3 avis.
LOT_FERME = re.compile(r"(?i)\(\s*lot r[ée]serv[ée] (?:aux|à des) (?:structures|entreprises|ateliers|ESAT)"       # 26-122769, lot 11 : insertion
                       r"|\b(?:plus|pas)\s+possible\s+de\s+candidater\s+[àa]\s+ce\s+lot"
                       r"|\bnon\s+concern[ée]e?s?\s+par\s+la\s+(?:pr[ée]sente\s+)?consultation")


# Contrôle n° 55 : lot réservé aux entreprises adaptées, d'insertion ou aux ESAT (code de la commande publique, L. 2113-12 à
# 14). Un artisan ne peut pas y répondre. Lu sur les 537 avis affichés : 26-103607 (Mauguio, lot 10) et 26-123638 (Cestas, lot 10).
LOT_RESERVE = re.compile(r"(?i)\blots?\s*(?:n\s*°\s*)?((?:\d+\s*(?:,|et)\s*)*\d+)\b(?:(?!\blots?\b)[^.;]){0,60}?\b(?:est|sont)\s+r[ée]serv[ée]e?s?\b"
                         r"[^.;]{0,120}?(?:adapt[ée]|prot[ée]g[ée]|insertion|handicap|\bESAT\b)")


def lots_reserves(texte: str) -> set:
    return {int(n) for m in LOT_RESERVE.finditer(html.unescape(texte or "")) for n in re.findall(r"\d+", m.group(1))}


def _numero_lot(l) -> int | None:
    if not isinstance(l, dict):
        return None
    # « LOT-0010 » (eForms) ; « LOT 10 - Peinture », « Lot n°10 : », « 10 : » (avis nationaux)
    m = re.match(r"(?i)\s*(?:lots?\b[\s-]*)?(?:n\s*°\s*)?0*(\d+)\b", text(l.get("cbc:ID") or l.get("description") or ""))
    return int(m.group(1)) if m else None


def sans_lots_fermes(o, reserves: set = frozenset()) -> None:
    """Retire de l'avis (sur place) les lots que l'acheteur déclare fermés dans leur propre texte, et les lots réservés."""
    if isinstance(o, list):
        for x in o:
            sans_lots_fermes(x, reserves)
    elif isinstance(o, dict):
        for k, v in o.items():
            if k in ("lot", "cac:ProcurementProjectLot") and isinstance(v, list):
                o[k] = v = [l for l in v if _numero_lot(l) not in reserves
                            and not LOT_FERME.search(html.unescape(json.dumps(l, ensure_ascii=False)))]
            sans_lots_fermes(v, reserves)


def nom_de_lot(description: str) -> str:
    """Le nom écrit en tête de la description d'un lot (avis nationaux). CAF de l'Ariège (26-123735) : « Le LOT 2 Electricité
    Générale CFO - CFa / Le présent lot définit… » était jeté car trop long. Sert au nom affiché et au montant du lot."""
    n = description.split(". ")[0]
    # Cayenne et Forcalquier (26-123045, 26-119925, 31/12) : « 7 : Lot 7. Electricite » rendait « 7 : Lot 7 », et l'avis n'était nulle part
    if re.fullmatch(r"(?i)\s*(?:\d+\s*:\s*)?lot\s*(?:n\s*°\s*)?\d+[a-z]?\s*", n) and ". " in description:
        n = re.sub(r"^\s*\d+\s*:\s*(?=(?i:lot))", "", n).strip() + " : " + description.split(". ")[1].strip()
    # INRAE de Theix (26-113972, 29/12) : « Le présent dossier de consultation a pour objet … - lot Menuiseries métalliques » ;
    # l'avis, ouvert, n'était sur aucune page
    if (m := re.match(r"(?is)\s*le pr[ée]sent (?:dossier|march[ée])\b.*\s[-–—]\s*(lot\s+\w.{3,})$", n)):
        n = m.group(1)[:1].upper() + m.group(1)[1:]
    if re.match(r"(?i)\s*(?:le )?lot\s*(?:n\s*°\s*)?\d", n) and re.search(r"(?i)\ble pr[ée]sent lot\b", n):
        n = re.sub(r"(?i)^\s*le (?=lot)", "", re.split(r"(?i)[\s:.–-]*\ble pr[ée]sent lot\b", n)[0])
    return n


def renommer_homonymes(d: dict) -> bool:
    """Avis européens où plusieurs lots portent le même nom, celui du marché : le travail n'est que dans leur description. Musée
    Dubouché de Limoges (26-124924), hôpitaux de Cornouaille (26-121818), base de défense de Tours (26-123760) n'étaient nulle part
    (31/12/2026). Le nom devient la description, sans la suite (« comprennent notamment : … »). Rend vrai si un nom a changé."""
    projets = [x.get("cac:ProcurementProject") for v in walk(d, {"cac:ProcurementProjectLot"}, [])
               for x in (v if isinstance(v, list) else [v]) if isinstance(x, dict)]
    familles: dict = {}
    for p in projets:
        if isinstance(p, dict) and p.get("cbc:Name"):
            familles.setdefault(text(p["cbc:Name"]).strip(), []).append(p)
    change = False
    for memes in familles.values():
        dits = []
        for p in memes:
            dit = html.unescape(html.unescape(html.unescape(text(p.get("cbc:Description") or ""))))
            dit = " ".join(re.sub(r"<[^>]*>", " ", dit).split())
            dits.append(re.split(r"(?i),?\s*(?:qui )?compren(?:ne)?nt\b|,?\s*(?:qui )?comprend\b", dit)[0].strip(" ;:."))
        if len(memes) < 2 or len(set(dits)) < len(dits) or not all(3 <= len(x) < 200 for x in dits):
            continue
        for p, dit in zip(memes, dits):
            p["cbc:Name"] = {**p["cbc:Name"], "#text": dit} if isinstance(p["cbc:Name"], dict) else dit
        change = True
    return change


def details(r: dict, metier: str = "electricite") -> dict:
    """CPV codes and electrical lot names from the full notice (eForms or FNSimple)."""
    try:
        d = json.loads(r.get("donnees") or "{}")
    except json.JSONDecodeError:
        d = {}
    sans_lots_fermes(d, lots_reserves(r.get("donnees")))
    renommer_homonymes(d)
    cpv = {text(v)[:8] for v in walk(d, {"cbc:ItemClassificationCode", "classPrincipale"}, [])}
    names = [text(v) for v in walk(d, {"cbc:Name", "intitule"}, [])]
    # L'intitulé du marché n'est pas un lot quand l'avis en liste plusieurs (Andlau, 26-115880 : « reconsultation lots men intérieures et agencements »)
    allotis = [x for v in walk(d, {"lot"}, []) for x in (v if isinstance(v, list) else [v]) if isinstance(x, dict) and x.get("description")]
    if len(allotis) > 1:
        titres = {text(v.get("intitule")) for v in walk(d, {"natureMarche"}, []) if isinstance(v, dict) and v.get("intitule")}
        names = [n for n in names if n not in titres]
    # Moûtiers (26-117028, 31/12) : le lot s'appelle « Lot n°13 », et le métier (« Electricité ») n'est que dans sa description
    for l in [x for v in walk(d, {"cac:ProcurementProjectLot"}, []) for x in (v if isinstance(v, list) else [v]) if isinstance(x, dict)]:
        projet = l.get("cac:ProcurementProject") or {}
        nom, dit = text(projet.get("cbc:Name", "")).strip(), text(projet.get("cbc:Description", ""))
        if re.fullmatch(r"(?i)lot\s*(?:n\s*°?\s*)?\d+[a-z]?", nom):
            dit = " ".join(re.sub(r"<[^>]*>", " ", html.unescape(html.unescape(html.unescape(dit)))).split())
            if 3 <= len(dit) < 100:
                names.append(f"{nom} : {dit}")
    objet = html.unescape(r.get("objet") or "").strip().lower()
    # Avis nationaux (FNSimple) : les lots sont sous "lot" → "description" (ex. « 06 : Electricité… »)
    for lot_list in walk(d, {"lot"}, []):
        for lot in lot_list if isinstance(lot_list, list) else [lot_list]:
            if isinstance(lot, dict) and lot.get("description"):
                names.append(nom_de_lot(str(lot["description"])))
    # Agen (26-119753, 31/12) : le titre dit « Reprise de réseaux en sous-stations », et la description « Lot UNIQUE : CVC. »
    names += [f"Lot unique : {m[1].strip()}" for v in walk(d, {"description"}, [])
              if not a_cle(metier, objet) and (m := re.search(r"(?i)\blot unique\s*:\s*([^.:\n]{3,80})(?:\.|$)", html.unescape(text(v))))]
    lots = sorted({n.strip() for n in names
                   # 200 : « Lot n°17 Electricité courant fort (CFO) et courants faibles (Cfa), système de… »
                   # faisait 130 caractères et le lot disparaissait (contrôle n° 19, CHU Dijon)
                   # … mais seulement pour un intitulé de lot, pas une description (« Le présent lot prévoit… »)
                   if (len(n) < 120 or (len(n) < 200 and re.match(r"(?i)\s*(lot|n°|\d)", n)
                                        and not re.search(r"(?i)pr[ée]sent|entreprise sera|:\s*•", n)))
                   and n.strip().lower() != objet
                   and a_cle(metier, n)})
    if metier == "electricite":
        lots += sorted({n.strip() for n in names if len(n) < 120 and n.strip() not in lots and illuminations_jointes(n, lots)})
    # Contrôle n° 55 (Vouvray) : le lot 1, 165 caractères, disparaissait et la fiche n'annonçait que le lot 2, la piscine.
    decoupe = [x for v in walk(d, {"cac:ProcurementProjectLot"}, []) for x in (v if isinstance(v, list) else [v])]
    if lots and len(decoupe) > 1:
        for l in decoupe:
            n = text((l.get("cac:ProcurementProject") or {}).get("cbc:Name", "")).strip()
            if 120 <= len(n) < 300 and n.lower() != objet and n not in lots and a_cle(metier, n):
                lots.append(n)
    # Contrôle n° 73 (Garches, 26-118199) : même perte dans les avis nationaux, « Menuiseries extérieures bois : … » (192 caractères).
    # Une description qui commence par une phrase (« L'entreprise sera amenée… ») n'est pas un nom de lot.
    nationaux = [x for v in walk(d, {"lot"}, []) for x in (v if isinstance(v, list) else [v]) if isinstance(x, dict)]
    if len(nationaux) > 1:
        for l in nationaux:
            n = nom_de_lot(str(l.get("description") or "")).strip()
            # « Lot n°2 – Climatiseurs : études… adaptation des installations électriques » n'est pas un lot d'électricien (26-123169)
            tete = re.split(r"\s:\s", re.sub(r"(?i)^\s*(?:lots?\b\s*)?(?:n\s*°\s*)?\d*\s*[:–-]?\s*", "", n))[0]
            if 120 <= len(n) < 300 and n.lower() != objet and n not in lots and a_cle(metier, tete) \
                    and not re.search(r"(?i)pr[ée]sent|entreprise sera|\n|•", n):
                lots.append(n)
    amounts = []
    for v in walk(d, {"cbc:EstimatedOverallContractAmount", "estimationValeur", "valeurEstimee"}, []):
        raw = v.get("valeur", v.get("#text")) if isinstance(v, dict) else v
        try:
            amounts.append(float(raw))
        except (TypeError, ValueError):
            pass
    amounts = [a for a in amounts if a > 0]
    raw = (r.get("donnees") or "").lower()
    quals = sorted({q for q in METIERS[metier]["quals"] if re.search(rf"\b{q}\b", raw)})
    return {"cpv": cpv, "lots": lots, "montant": max(amounts) if amounts else None, "quals": quals}


def travail_nomme(objet: str) -> bool:
    """Le titre nomme un travail d'artisan (entretien, exploitation, installation), pas un contrôle, une étude ou une mission.
    « Réhabilitation » ou « travaux » ne suffisent pas : 26-123072, capitainerie de Strasbourg, est une mission d'architecte."""
    o = plat(objet)
    return bool(re.search(r"\b(?:entretien|maintenance|exploitation|depannage|reparation|installation d|remplacement)", o)) \
        and not re.search(r"\b(?:controles?|verifications?|assistance|missions?|diagnostics?|amoa?|etudes?|maitrise d|manifestation)\b", o)


def score(r: dict, today: dt.date, metier: str = "electricite") -> tuple[int, list[str]]:
    m = METIERS[metier]
    why, s = [], 40
    objet = html.unescape(r.get("objet") or "").lower()
    if EXCLUDE.search(objet):
        return -1, ["prestation intellectuelle (pas pour artisan)"]
    det = details(r, metier)
    r["_lots"], r["_montant"], r["_quals"] = det["lots"], det["montant"], det["quals"]
    if any(c.startswith(p) for c in det["cpv"] for p in m["cpv"]):
        s += 15; why.append("code CPV du métier")
    # Ardèche, 26-124850 (26/12/2026) : un entretien de chauffage codé 71315410 (contrôle de ventilation) était écarté, comme
    # une dizaine de vrais marchés de maintenance (Roubaix, Faulquemont). Le titre tranche.
    if any(c.startswith("71") for c in det["cpv"]) and not any(c.startswith("45") for c in det["cpv"]) and not travail_nomme(objet):
        return -1, ["services d'ingénierie (pas pour artisan)"]
    if a_cle(metier, objet):
        s += 30; why.append("cœur du marché")
    n = len(r.get("descripteur_libelle") or [])
    if n <= 2:
        s += 15; why.append("marché spécialisé")
    elif n >= 5 and det["lots"]:
        s += 10; why.append("lot séparé pour toi")
    elif n >= 5:
        s -= 10; why.append(f"{n} métiers mélangés, pas de lot clair")
    if "TRAVAUX" in (r.get("type_marche") or []):
        s += 5
    dl = r.get("datelimitereponse")
    if dl:
        days = (dt.date.fromisoformat(dl[:10]) - today).days
        if days < 0:
            return -1, ["expiré"]
        if days < 7:
            s -= 25; why.append(f"délai court ({days} j)")
        else:
            why.append(f"{days} j pour répondre")
    else:
        s -= 5; why.append("date limite inconnue")
    return max(0, min(100, s)), why


def note_of(s: int) -> str:
    return "🟢" if s >= 70 else "🟠" if s >= 45 else "🔴"


def metier_of(path) -> str:
    """Le métier se lit dans le nom du fichier : out/<métier>-<date>.json."""
    name = Path(path).name
    return next((k for k in METIERS if name.startswith(k)), "electricite")


# Noms de lots absents de leur titre : l'avis colle une description à la place du nom. Lus dans l'avis, ou sur la plateforme de
# l'acheteur quand l'avis coupe le texte (Lariboisière). Lecture du 29/12/2026 de tous les lots portant un code du métier sans être
# sur sa page. (avis) -> {rang du lot dans l'avis: nom}. Le texte d'origine est gardé derrière le nom.
LOTS_NOMMES = {
    "26-117315": {1: "Lot 1 : gros œuvre, cloisons, plâtrerie, faux-plafonds, peinture, menuiseries intérieures, revêtements de sol",
                  2: "Lot 2 : menuiseries extérieures, occultations", 3: "Lot 3 : électricité, courants forts et faibles, sécurité incendie",
                  4: "Lot 4 : chauffage, ventilation, climatisation, désenfumage, sanitaires, réseaux incendie, fluides médicaux"},
    "26-121731": {1: "Lot 1 : électricité", 2: "Lot 2 : plomberie", 3: "Lot 3 : serrurerie, stores et volets roulants",
                  4: "Lot 4 : fenêtres et châssis vitrés", 5: "Lot 5 : peinture, revêtements de sols et de murs",
                  6: "Lot 6 : cloisons, faux-plafonds", 7: "Lot 7 : menuiserie intérieure, blocs-portes",
                  9: "Lot 9 : câblage informatique, courant faible"},
    "26-123196": {2: "Lot 2 : cloisons, doublages, plâtrerie, faux plafonds, menuiseries intérieures",
                  3: "Lot 3 : peinture, sols souples, carrelage, faïence", 4: "Lot 4 : électricité, courants forts et faibles",
                  5: "Lot 5 : chauffage, rafraîchissement, ventilation, plomberie"},
    "26-117728": {3: "Lot 3 : électricité"},
    "26-118201": {1: "Lot 1 : climatisation, ville partie ouest", 2: "Lot 2 : climatisation, ville partie est"},
}


# Avis nationaux sans numéro dans leur liste de lots, lus le 31/12/2026 : numéro du premier de la liste. Le rang seul ne prouve rien
# (faux 201 fois sur 1 756) : ici le texte nomme des lots avec leur numéro, assez pour fixer tous les autres.
LOTS_NUMEROTES = {"26-125514": 1,      # Saint-Chély-d'Apcher : les quatre lots sont numérotés dans l'objet
                  "26-123603": 1,      # lycée : « lot 5 » ventilateurs et « lot 6 » électricité nommés dans les options, huit lots
                  "26-123282": 1,      # Finistère : les quinze lots numérotés dans l'objet
                  "26-123235": 1,      # Broglie : « 1- gros-œuvre, 13- aménagements extérieurs », treize lots
                  "26-121606": 2,      # Morbihan : « Lot 2 gros œuvre, Lot 3 charpente métallique, Lot 14 CVC », treize lots
                  "26-119824": 1,      # Région BFC : lots 1 (désamiantage), 10 (électricité) et 11 (VRD) nommés, onze lots
                  "26-118459": 1,      # Nord : lot 6 (fluides médicaux, ISO 13485), « sauf le lot 7 », sept lots
                  "26-116187": 1,      # Trévoux : lots 3, 4, 5, 9, 14, 15 et 16 nommés avec leur numéro, seize lots
                  "26-121455": 1}      # Challans : visite obligatoire pour 1, 2, 5, 6, conseillée pour 3 et 4, six lots


def numeroter_lots(d: dict, premier: int | None) -> bool:
    """« Lot 5 : » devant la description, d'après la case `numLot` de l'acheteur ou la table lue à la main. Rien si un nom porte déjà
    un numéro, ou si deux lots ont le même : la case est alors mal remplie."""
    lots = [x for v in walk(d, {"lot"}, []) for x in (v if isinstance(v, list) else [v]) if isinstance(x, dict) and x.get("description")]
    nums = [str(premier + i) if premier else str(l.get("numLot") or "").strip().lstrip("0") for i, l in enumerate(lots)]
    if len(lots) < 2 or not all(n.isdigit() for n in nums) or len(set(nums)) < len(nums) or any(
            re.match(r"(?i)\W*(?:(?:macro[\s-]*)?lot\b|\d)", str(l["description"])) for l in lots):
        return False
    for l, n in zip(lots, nums):
        l["description"] = f"Lot {n} : {l['description']}"
    return True


def nommer_lots(r: dict) -> None:
    """Écrit le nom lu à la main devant la description du lot, dans l'avis brut : le tri, les montants et la fiche lisent le même texte."""
    noms = LOTS_NOMMES.get(r.get("idweb")) or {}
    if not isinstance(r.get("donnees"), str) or not (noms or r.get("idweb") in LOTS_NUMEROTES or '"numLot"' in r["donnees"]
                                                     or "cac:ProcurementProjectLot" in r["donnees"]):
        return
    d = json.loads(r["donnees"])
    numerotes = numeroter_lots(d, LOTS_NUMEROTES.get(r.get("idweb")))
    if not renommer_homonymes(d) and not noms and not numerotes:
        return
    lots = [x for v in walk(d, {"lot"}, []) for x in (v if isinstance(v, list) else [v]) if isinstance(x, dict)]
    for rang, nom in noms.items():
        l = lots[rang - 1] if rang <= len(lots) else {}
        if l.get("description") and not str(l["description"]).startswith(nom):
            l["description"] = f"{nom}. {l['description']}"
    r["donnees"] = json.dumps(d, ensure_ascii=False)


def analyse(rows: list, today: dt.date | None = None, metier: str = "electricite") -> list:
    """Avis bruts de fetch.py → avis notés (note, score, lots_elec, raisons), exclus retirés."""
    today = today or dt.date.today()
    out = []
    for r in rows:
        s, why = score(r, today, metier)
        if s < 0:
            continue
        rec = {k: v for k, v in r.items() if k != "donnees" and not k.startswith("_")}
        lots = r.get("_lots") or []
        objet = html.unescape(r.get("objet") or "")
        if not lots and a_cle(metier, objet):
            lots = [f"Marché entier : {objet[:100]}"]
        rec.update(score=s, note=note_of(s), raisons=why, lots_elec=lots,
                   montant=r.get("_montant"), quals=r.get("_quals") or [])
        out.append(rec)
    return out


if __name__ == "__main__":
    src = Path(sys.argv[1])
    rows = json.loads(src.read_text())
    today = dt.date.today()
    metier = metier_of(src)
    ranked = sorted(((score(r, today, metier), r) for r in rows), key=lambda x: -x[0][0])
    ranked = [x for x in ranked if x[0][0] >= 0]
    lines = [f"# Lotavis — top {METIERS[metier]['label']} — {today}", ""]
    for (s, why), r in ranked:
        deps = ", ".join(r.get("code_departement") or []) or "?"
        lines += [f"## [{s}/100] {html.unescape(r.get('objet') or '')}",
                  f"- {html.unescape(r.get('nomacheteur') or '?')} · dép. {deps}",
                  f"- Pourquoi : {' ; '.join(why)}",
                  *([f"- Montant estimé : {r['_montant']:,.0f} €".replace(",", " ")] if r.get("_montant") else []),
                  *([f"- Qualifications citées : {', '.join(r['_quals'])}"] if r.get("_quals") else []),
                  *([f"- Lot(s) pour toi : {' | '.join(r['_lots'][:3])}"] if r.get("_lots") else []),
                  f"- {r.get('url_avis')}", ""]
    out = src.with_name(src.stem + "-top.md")
    out.write_text("\n".join(lines))
    print(f"{len(ranked)} avis classés -> {out}")
