"""Lotavis — prototype : récupère les appels d'offres BOAMP ouverts pour un métier.

Usage : python3 fetch.py [mot-clé métier] [jours]
Exemple : python3 fetch.py electricite 7
Sortie : prototype/out/<métier>-<date>.json + .md
"""
from __future__ import annotations

import datetime as dt
import html
import http.client
import json
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

API = "https://boamp-datadila.opendatasoft.com/api/explore/v2.1/catalog/datasets/boamp/records"
FIELDS = "idweb,objet,nomacheteur,code_departement,dateparution,datelimitereponse,descripteur_libelle,type_marche,url_avis,etat,annonce_lie,donnees"


# Un métier peut couvrir plusieurs descripteurs BOAMP (ex. cvc = chauffage + plomberie + clim + ventilation).
SEARCH = {"cvc": ["chauffage", "plomberie", "climatisation", "ventilation"],
          "couverture": ["couverture", "étanchéité", "charpente"],
          "peinture": ["peinture"],
          "menuiserie": ["menuiserie"]}

# La catégorie est choisie par l'acheteur : « Maintenance des réseaux d'éclairage public » n'est rangé que dans « Eclairage
# public », « Maintenance des onduleurs » que dans « Maintenance ». Mesuré le 24/12/2026 sur les 5 960 appels d'offres
# ouverts : une soixantaine d'avis de nos métiers n'avaient aucune de nos catégories. On cherche donc aussi dans le titre.
# (mots envoyés à la source, forme exacte exigée ensuite dans le titre sans accents)
TITRES = {
    "electricite": (["éclairage", "onduleur", "électrogène", "électrique", "électricité", "tricolore", "irve", "recharge",
                     "courants faibles", "courants forts"],
                    r"eclairages? (?:public|sportif|de (?:la|securite)|des? (?:stades?|terrains?|tranchees?|tunnels?))"
                    r"|systemes? d.eclairage|installations? electriques?|systemes electriques|reseaux? electriques?"
                    r"|dominante electricite|onduleurs?\b|groupes? electrogenes?|signalisation (?:lumineuse )?tricolore"
                    r"|\birve\b|travaux electriques|infrastructures? de recharges?|bornes? de recharge|courants? (?:forts?|faibles?)"),
    "cvc": (["chauffage", "plomberie", "climatisation", "ventilation", "génie climatique", "cvc", "chaudière", "chaufferie",
             "pompe à chaleur", "vmc"],
            r"\bchauffage\b|\bplomberie|climatisation|\bventilation\b|genie climatique|\bcvc\b|chaudieres?\b|chaufferies?\b"
            r"|pompes? a chaleur|\bvmc\b"),
    "couverture": (["toiture", "couverture zinguerie", "étanchéité"],
                   r"\btoitures?\b|\bcouverture.zinguerie|etancheites? (?:des?|du) (?:la )?(?:toit|terrasse|batiment)"),
    "menuiserie": (["menuiserie", "volet roulant"],   # stores et vitrerie : hors métier, comme pour les contrats (CPV_ECLUS)
                   r"\bmenuiseries?\b|volets? roulants?"),
}
# 31/12/2026 : « Réhabilitation de l'éclairage public » (Bailleul) et « chaufferie collective et réseau de chaleur » (Donjeux) manquaient
_ACTE = re.compile(r"\b(?:travaux|rehabilitation|creation|simplification|modifications?|relance|reseau de chaleur|maintenances?|entretien|exploitation|renovation|refection|remplacement|modernisation"
                   r"|extension|installation|pose|depannage|reparation|mise en (?:place|oeuvre)|renouvellement)\b")
# Ce que le titre nomme sans être un chantier d'artisan : études, nettoyage, combustible, contrôle seul, ouvrages d'art.
_PAS_CHANTIER = re.compile(r"maitrise d.{0,3}oeuvre|\bmoe\b|\bamo\b|assistan(?:ce|t)\b|nettoyage|combustible|pellet|granule"
                           r"|dechiquete|diagnostic|logiciel|manifestation d.interet|concession|espaces verts|vegetalisee"
                           r"|topographie|georeferencement|controles? (?:electriques|diurne)|marquage|ouvrage d.art"
                           r"|passage superieur|securisation|panneaux (?:solaires|photovoltaiques)|assurance"
                           # relus un par un le 24/12/2026 : le toit ou l'atelier n'est que le lieu du chantier
                           r"|centrales? (?:solaires? )?photovoltaiques?|filets? de securite|eau glacee|depoussierage")


def _plat(t: str) -> str:
    t = unicodedata.normalize("NFD", html.unescape(t or "").lower().replace("œ", "oe"))
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def titre_du_metier(metier: str, r: dict) -> bool:
    """L'avis n'a aucune catégorie du métier : son titre nomme-t-il un chantier ou un entretien de ce métier ?"""
    types = [str(t).upper() for t in (r.get("type_marche") or [])]
    if types and all(t.startswith("FOURN") for t in types):
        return False
    o = _plat(r.get("objet"))
    return bool(re.search(TITRES[metier][1], o) and _ACTE.search(o) and not _PAS_CHANTIER.search(o))


def de_la_categorie(metier: str, r: dict) -> bool:
    cats = _plat(" / ".join(r.get("descripteur_libelle") or []))
    return any(_plat(t) in cats for t in SEARCH.get(metier, [metier]))


def lire(q: str) -> dict:
    """Une page de la source. Une connexion coupée en route (vue le 24/12/2026 : 218 Ko lus sur 1,3 Mo) est reprise deux
    fois ; un refus de la source (limite du jour, requête fausse) n'est pas insisté."""
    for essai in range(3):
        try:
            with urllib.request.urlopen(f"{API}?{q}", timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError:
            raise
        except (OSError, http.client.HTTPException, ValueError):
            if essai == 2:
                raise
            time.sleep(5 * (essai + 1))
    raise AssertionError("inatteignable")


def uniques(lus: list[dict]) -> list[dict]:
    """Un avis par numéro : quand la source bouge entre deux pages, un avis peut aussi être rendu deux fois."""
    return list({x["idweb"]: x for x in lus}.values())


def oublies(where: str, select: str, lus: list[dict]) -> list[dict]:
    """Avis que la lecture page par page a sautés. Le 30/12/2026, la source a bougé entre deux pages : 26-125541, ouvert jusqu'au
    04/02, a quitté le site sans une alerte. La liste des numéros est redemandée d'un seul coup, et ce qui manque est relu."""
    q = urllib.parse.urlencode({"where": where, "select": "idweb"})
    for essai in range(3):
        try:
            with urllib.request.urlopen(f"{API.replace('/records', '/exports/json')}?{q}", timeout=120) as rep:
                attendus = {x["idweb"] for x in json.load(rep)}
            break
        except (OSError, http.client.HTTPException, ValueError) as e:       # la vérification manque, pas les avis : on continue et on le dit
            if essai == 2 or isinstance(e, urllib.error.HTTPError):
                print(f"ATTENTION : avis sautés non vérifiés ({e})")
                return []
            time.sleep(5 * (essai + 1))
    vus = {x["idweb"] for x in lus}
    manque, out = sorted(attendus - vus), []
    for i in range(0, len(manque), 100):
        liste = ",".join(f"'{x}'" for x in manque[i:i + 100])
        out += lire(urllib.parse.urlencode({"where": f"idweb in ({liste})", "select": select, "limit": 100})).get("results", [])
    if manque:
        print(f"{len(manque)} avis sautés par la lecture, relus : {', '.join(manque[:20])}")
    if len(out) != len(manque):
        print(f"ATTENTION : {len(manque) - len(out)} avis sautés n'ont pas été rendus")
    return out


def date_douteuse(r: dict) -> bool:
    """Date limite à plus de 8 mois de la parution, sans que l'avis parle d'un système ouvert en permanence (SAD) : faute
    de frappe le plus souvent. Lus le 24/12/2026 : « 28/06/2202 », « 24/03/2055 », travaux de bureaux clos en « 2029 »."""
    d, p = (r.get("datelimitereponse") or "")[:10], (r.get("dateparution") or "")[:10]
    if not d or not p or (dt.date.fromisoformat(d) - dt.date.fromisoformat(p)).days <= 240:
        return False
    t = r.get("donnees") if isinstance(r.get("donnees"), str) else json.dumps(r.get("donnees") or "", ensure_ascii=False)
    return not re.search(r"(?i)acquisition dynamique|\bSAD\b|\"dps-(?:list|nlist)", f"{r.get('objet')} {t}")


METIERS_LUS = ("electricite", "cvc", "couverture", "peinture", "menuiserie")


def candidature_ouverte(r: dict) -> bool:
    """Avis sans date de remise des offres (candidature d'abord) dont la date de candidature n'est pas passée. Ces avis sortaient du
    site 14 jours après leur parution, encore ouverts (26-121345, 01/01/2027 : 12 avis de nos catégories dans ce cas)."""
    d = r.get("donnees")
    d = d if isinstance(d, str) else json.dumps(d or {}, ensure_ascii=False)
    dates = re.findall(r'"cac:ParticipationRequestReceptionPeriod"\s*:\s*\{\s*"cbc:EndDate"\s*:\s*"(\d{4}-\d\d-\d\d)', d)
    dates += re.findall(r'(?i)"(?:date\w*candidat\w*|receptioncandid\w*)"\s*:\s*"(\d{4}-\d\d-\d\d)', d)
    return bool(dates) and max(dates) >= dt.date.today().isoformat()


def travaux_hors_categorie(days: int) -> list[dict]:
    """Les avis de travaux ouverts que l'acheteur n'a rangés dans aucune de nos catégories (« Bâtiment », « Tous corps d'état », « Gros
    oeuvre » seuls). Mesuré le 30/12/2026, en partant du journal européen : 204 avis ouverts avec un lot de nos métiers (écoles,
    collèges, logements) n'étaient sur aucune page, pour 585 affichés. Lus une fois par jour, gardés pour les cinq métiers."""
    garde = Path(__file__).parent / "out" / f"travaux-{dt.date.today().isoformat()}.json"
    if garde.exists():
        return json.loads(garde.read_text())
    since = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    today = (dt.date.today() - dt.timedelta(days=30)).isoformat()        # même marge que `fetch` : une date peut avoir été repoussée
    nos = " OR ".join(f"search(descripteur_libelle,'{t}')" for m in METIERS_LUS for t in SEARCH.get(m, [m]))
    where = (f"dateparution>='{since}' AND nature='APPEL_OFFRE' AND type_marche='TRAVAUX' AND NOT ({nos}) "
             f"AND (datelimitereponse>='{today}' OR datelimitereponse IS NULL)")
    out, offset = [], 0
    while True:
        data = lire(urllib.parse.urlencode({"where": where, "select": FIELDS, "limit": 100, "offset": offset,
                                            "order_by": "datelimitereponse asc, idweb asc"}))
        batch = data.get("results", [])
        out += batch
        offset += len(batch)
        if not batch or offset >= data.get("total_count", 0):
            break
    out = [r for r in uniques(out + oublies(where, FIELDS, out)) if r.get("datelimitereponse") or candidature_ouverte(r)]
    garde.write_text(json.dumps(out, ensure_ascii=False))
    return out


def par_un_lot(metier: str, days: int, deja: set) -> list[dict]:
    """Parmi ces avis de travaux, ceux dont un lot porte le nom du métier. Le titre seul ne suffit pas : il a sa propre règle."""
    from score import details
    out = []
    for r in travaux_hors_categorie(days):
        if r["idweb"] in deja or not details(dict(r), metier)["lots"]:
            continue
        r["datelimitereponse"] = date_reportee(r, r.get("donnees"))
        if not date_douteuse(r):
            out.append({**r, "par_lot": True})
    return out


def fetch(metier: str, days: int) -> list[dict]:
    since = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    recent = (dt.date.today() - dt.timedelta(days=min(days, 14))).isoformat()
    terms = " OR ".join(f"search(descripteur_libelle,'{t}')" for t in SEARCH.get(metier, [metier]))
    if metier in TITRES:
        terms += "".join(f" OR search(objet,'{t}')" for t in TITRES[metier][0])
    # Un avis reste ouvert bien après sa parution : on remonte loin et on garde ceux dont la date limite
    # n'est pas passée (revue de code du 21/12/2026 : avec 7 jours, un avis de 8 jours encore ouvert disparaissait).
    # On garde aussi 30 jours d'avis dont la date d'origine est passée : un rectificatif a pu la repousser, et
    # c'est `site_gen` qui tranche après avoir appliqué la date rectifiée (revue de code n° 8).
    today = (dt.date.today() - dt.timedelta(days=30)).isoformat()
    where = (f"dateparution>='{since}' AND nature='APPEL_OFFRE' AND ({terms}) "
             f"AND (datelimitereponse>='{today}' OR datelimitereponse IS NULL)")
    out, lus, offset = [], [], 0
    while True:
        q = urllib.parse.urlencode({
            "where": where, "select": FIELDS, "limit": 100, "offset": offset,
            "order_by": "datelimitereponse asc, idweb asc",
        })
        data = lire(q)
        batch = data.get("results", [])
        lus += batch
        offset += len(batch)
        if not batch or offset >= data.get("total_count", 0):
            break
    for r in uniques(lus + oublies(where, FIELDS, lus)):
        if not r.get("datelimitereponse") and (r.get("dateparution") or "") < recent and not candidature_ouverte(r):
            continue
        r["datelimitereponse"] = date_reportee(r, r.get("donnees"))
        if date_douteuse(r):
            print(f"date limite douteuse, avis écarté : {r['idweb']} paru le {r['dateparution']}, "
                  f"limite {r['datelimitereponse'][:10]} : {(r.get('objet') or '')[:80]}")
            continue
        if metier not in TITRES or de_la_categorie(metier, r):
            out.append(r)
        elif titre_du_metier(metier, r):
            out.append({**r, "par_titre": True})
    return out


def anciens_ouverts(avant: str) -> list[str]:
    """Avis gardés aujourd'hui et parus avant cette date : leurs rectificatifs sont cherchés à part, par numéro."""
    ids = set()
    for metier in ("electricite", "cvc", "couverture", "peinture", "menuiserie"):
        f = Path(__file__).parent / "out" / f"{metier}-{dt.date.today().isoformat()}.json"
        if f.exists():
            ids |= {r["idweb"] for r in json.loads(f.read_text()) if (r.get("dateparution") or avant) < avant}
    return sorted(ids)


def texte_corrige(donnees) -> str:
    """Le texte de correction d'un rectificatif (« Rubrique : Durée, Au lieu de 72 mois, lire 69 mois »), sans le rappel de l'avis."""
    try:
        d = json.loads(donnees) if isinstance(donnees, str) else (donnees or {})
    except ValueError:
        return ""
    out = []

    def lire_(o, cle=""):
        if isinstance(o, dict):
            for k, v in o.items():
                lire_(v, cle if k == "#text" else k)
        elif isinstance(o, list):
            for v in o:
                lire_(v, cle)
        elif cle in ("infosRectif", "rubrique", "auLieuDe", "lire", "ajouter", "efbc:ChangeDescription") and o:
            out.append(re.sub(r"\s+", " ", html.unescape(str(o))).strip())
    lire_(d)
    return " | ".join(out)[:3000]


def rectificatifs(days: int) -> list[dict]:
    """Rectificatifs et annulations récents, tous métiers. Ils ont leur propre `nature` et ne portent pas
    toujours la nouvelle date : on retient au moins quel avis ils visent (contrôle qualité n° 2, 21/12/2026)."""
    since = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    # Contrôle n° 39 : 40 avis d'annulation sur 40 portent `etat` = INITIAL et `nature` = ANNULATION, et une
    # consultation abandonnée peut n'être dite que par un « Résultat de marché » (tous les lots sans suite).
    # Trois consultations closes restaient affichées comme ouvertes.
    where = (f"dateparution>='{since}' AND (etat in ('RECTIFICATIF','ANNULATION') OR nature='ANNULATION' "
             f"OR nature='ATTRIBUTION' AND (donnees like 'sans suite' OR donnees like 'clos-nw'))")
    if vieux := anciens_ouverts(since):
        where = f"({where}) OR nature!='APPEL_OFFRE' AND annonce_lie in ({','.join(repr(i) for i in vieux)})"
    out, offset = [], 0
    champs = "idweb,etat,nature,annonce_lie,datelimitereponse,dateparution,donnees"
    while True:
        q = urllib.parse.urlencode({"where": where, "limit": 100, "offset": offset, "order_by": "dateparution asc, idweb asc",
                                    "select": champs})
        data = lire(q)
        batch = data.get("results", [])
        out += batch
        offset += len(batch)
        if not batch or offset >= data.get("total_count", 0):
            break
    out = uniques(out + oublies(where, champs, out))          # une annulation sautée laisserait un avis clos affiché comme ouvert
    for r in out:
        # La nouvelle date limite n'est pas dans `datelimitereponse` (vide) mais dans le texte du rectificatif.
        donnees = r.pop("donnees", None)
        r["datelimitereponse"] = r.get("datelimitereponse") or date_rectifiee(donnees, r.get("dateparution"))
        r["datelimitereponse"] = date_reportee(r, donnees)
        # Le rectificatif parle-t-il de la date limite ? Sinon (durée, critères, téléphone, visite), inutile
        # d'envoyer l'artisan vérifier une date qui n'a pas changé (contrôle n° 15 : 9 avis sur 9).
        texte = donnees if isinstance(donnees, str) else json.dumps(donnees or "", ensure_ascii=False)
        if r.get("nature") == "ANNULATION":
            r["etat"] = "ANNULATION"
        elif r.get("nature") == "ATTRIBUTION" and r.get("etat") == "INITIAL":
            r["etat"] = "SANS SUITE"
            r["lots_clos"] = len(re.findall(r"(?i)sans suite\.?\s*(?:\\n|\"|$|d[ée]claration sans suite)|clos-nw", html.unescape(texte)))
            r["datelimitereponse"] = None       # la date d'un résultat n'est pas une nouvelle date limite
        # « \\n », « \\t » écrits dans le JSON collent une lettre au mot : « tVisite » n'était pas vu (contrôle n° 86, Piennes, 26-124594)
        r["parle_visite"] = bool(re.search(r"(?i)\bvisites?\b", re.sub(r"\\+[nrt]", " ", texte)))      # les dates de visite ont pu changer
        if r["parle_visite"] and r["etat"] == "RECTIFICATIF":
            r["donnees"] = donnees              # lu par site_gen.visite_avis
        if r["etat"] == "RECTIFICATIF" and (corr := texte_corrige(donnees)):
            r["correction"] = corr              # ce que l'acheteur corrige, dates comprises (contrôle n° 61)
        r["parle_date"] = bool(_CLE.search(texte) or re.search(r"(?i)ReceptionOffres|(?:Remise|Recept)Candidatures|date\s+limite|DLRO|"
                                                               r"TenderSubmissionDeadline", texte))
    return out


def _iso_paris(a, mo, j, h, mi) -> str | None:
    """Date et heure de Paris au format ISO, ou None si la date n'existe pas (« 31/02/2027 », « 12:75 » :
    une faute de frappe de l'acheteur ne doit pas faire tomber la génération du site)."""
    try:
        return dt.datetime(int(a), int(mo), int(j), int(h), int(mi), tzinfo=ZoneInfo("Europe/Paris")).isoformat()
    except ValueError:
        return None


def date_rectifiee(donnees, parution: str | None = None) -> str | None:
    """Nouvelle date limite écrite dans un rectificatif, ou None. Deux formes rencontrées :
    champ `lireDate` avec `rubDelais` = ReceptionOffres (85 cas sur 88 fin 2026), RemiseCandidatures ou ReceptCandidatures
    (contrôle n° 53, Montgenèvre : report du 08 au 22/01 ignoré) ; phrase « Dans la rubrique "Date limite de réception
    des offres", au lieu de "…", lire "03/02/2027 à 12:00" »."""
    if not donnees:
        return None
    texte = donnees if isinstance(donnees, str) else json.dumps(donnees, ensure_ascii=False)
    # la date des offres d'abord ; celle des candidatures seulement si l'avis n'en donne pas d'autre
    m = next((m for r in ("ReceptionOffres", "(?:Remise|Recept)Candidatures")
              if (m := re.search(r'"rubDelais"\s*:\s*"' + r
                                 + r'".{0,200}?"lireDate"\s*:\s*"(\d{4}-\d\d-\d\dT\d\d:\d\d)', texte, re.S))), None)
    if m:
        return _iso_paris(m.group(1)[:4], m.group(1)[5:7], m.group(1)[8:10], m.group(1)[11:13], m.group(1)[14:16])
    m = re.search(r"(?:r[ée]ception|remise|d[ée]p[oô]t)\s+des\s+(?:plis|offres|candidatures)[^.]{0,120}?(?<!lieu de\s)lire\s*:?\s*\\?\"?\s*"
                  r"(?:le\s+)?(\d\d)/(\d\d)/(\d{4})(?:\D{0,25}?(\d{1,2})\s*[:hH]\s*(\d\d)?)?", texte, re.I | re.S)
    # contrôle n° 84 (26-119329) : « au lieu de lire le 15/01, il convient de lire le 29/01 » gardait l'ancienne date
    if m:
        j, mo, a, h, mi = m.groups()
        if h is None or int(h) > 23:
            h, mi = "23", "59"            # date sans heure : ouvert jusqu'à la fin du jour
        return _iso_paris(a, mo, j, h, mi or "00")
    return date_en_phrase(texte, parution)


def date_reportee(r: dict, donnees) -> str | None:
    """Date limite d'un avis rectifié, texte compris. Contrôle n° 42 (Assemblée nationale, 26-119990) : le champ gardait
    le 22/12/2026 et le texte la reportait au 05/01/2027. On ne lit que les phrases qui parlent d'un report, et on ne
    retient la date que si elle est plus tardive que celle du champ."""
    champ = r.get("datelimitereponse")
    if r.get("etat") != "RECTIFICATIF" or not champ or not donnees:
        return champ
    texte = donnees if isinstance(donnees, str) else json.dumps(donnees, ensure_ascii=False)
    # Phrase par phrase : « remise des offres inchangée. La visite est reportée au 10 janvier » ne change pas la date.
    # La date est parfois sur la ligne d'après (« Il faut lire : 11/01/2027 ») : on la prend si elle ne parle de rien d'autre.
    phrases = re.split(r"(?<=[.;!])\s+(?=[A-ZÀ-Ý])|\\n|\n|\"", texte)
    autre = re.compile(r"(?i)visite|ouverture|travaux|renseignement|information|question|validit|livraison|inchang|"
                       r"mainten(?:ue?s?\b|ir)|garantie|ach[èe]vement|march[ée] est")
    lues = []
    for i, p in enumerate(phrases):
        if not re.search(r"(?i)\b(?:report|repouss|prolong)", p) or (autre.search(p) and not _CLE.search(p)):
            continue
        if re.search(r"(?i)inchang|mainten(?:ue?s?\b|ir)", p):
            continue
        if not _CLE.search(p) and re.search(r"(?i)date limite", p):
            p = "remise des offres " + p            # « La date limite est désormais reportée au 12/10 »
        if not (_CLE.search(p) and _DATE.search(p)):
            for q in phrases[i + 1:i + 5]:
                if autre.search(q):
                    break
                p += " " + q
        lues.append(date_en_phrase(p, r.get("dateparution")))
    return max([champ, *(d for d in lues if d and d[:10] > champ[:10])], key=lambda d: d[:10])


MOIS = {"janvier": 1, "fevrier": 2, "février": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6, "juillet": 7,
        "aout": 8, "août": 8, "septembre": 9, "octobre": 10, "novembre": 11, "decembre": 12, "décembre": 12}
_CLE = re.compile(r"(?:remise|r[ée]ception|d[ée]p[oô]t)s?\s+des\s+(?:offres|plis)|\bDLRO\b|limites?\s+des\s+offres|"
                  r"date\s+(?:limite\s+)?de\s+remise|"
                  # 26-125057 (école de Mayotte) : « La date de clôture de la présente consultation a été modifié au 22 janvier »
                  r"date\s+(?:et\s+heure\s+)?(?:limite\s+)?de\s+cl[oô]ture(?!\s+des\s+(?:questions|candidatures|inscriptions))", re.I)    # « La date de remise est offre est repoussée » (26-122761)
# ce qui suit la date limite des offres et parle d'autre chose : questions, visites, renseignements, pièces
_FIN = re.compile(r"questions|visite|renseignements|\bDCE\b|\bRC\b|num[ée]ro|candidats\s+devront|[.;]\s+(?!lire\b)[A-ZÉ]|\"\s*[,}\]](?!\s*(?:il\s+(?:faut|convient\s+de)\s+)?lire\b)", re.I)
_DATE = re.compile(r"(?:(\d{1,2})/(\d{1,2})/(\d{2,4})|(1er|\d{1,2})\s+(" + "|".join(MOIS) + r")(?:\s+(\d{4}))?)"
                   r"(?:[^\d]{0,12}?(\d{1,2})\s*(?:h|H|:|heures?)\s*(\d\d)?)?", re.I)
_ANCIENNE = re.compile(r"(?:au\s+lieu\s+d[ue]s?|initial\w*(?:\s+(?:fix[ée]e|pr[ée]vue))?(?:\s+(?:au|le|:))?|"
                       # contrôle n° 88 (Tarascon, 26-119347) : « au lieu de "vendredi 8 janvier 2027 à 12h", lire "Vendredi 15 janvier" »
                       r"pr[ée]vue\s+le)[\s\\\"“«:]*(?:\w+\s+)?$", re.I)


def date_en_phrase(texte: str, parution: str | None = None) -> str | None:
    """Nouvelle date limite écrite librement dans un rectificatif : « reportée au mercredi 9 décembre 2026 à
    10 heures », « ajournée au vendredi 15/1/27, 12h », « désormais fixée au 6/01/2027 16h00 » (contrôle n° 14 :
    11 avis sur 21 affichaient l'ancienne date, toujours trop tôt). On lit la phrase qui parle de la remise des
    offres, on écarte la date « au lieu de » ou « initialement prévue », et on garde la plus tardive."""
    import html as _html
    texte = _html.unescape(texte or "").replace("\\n", " ")
    base = dt.date.fromisoformat(parution[:10]) if parution else dt.date.today()
    for m in _CLE.finditer(texte):
        fenetre = texte[m.end():m.end() + 320]
        # on coupe après la première date : « … des offres est modifiée. Initialement fixée au 22 janvier,
        # elle est désormais fixée au 5 février » garde ses deux phrases
        premiere = _DATE.search(fenetre)
        coupe = _FIN.search(fenetre, premiere.end()) if premiere else None
        fenetre = fenetre[:coupe.start()] if coupe else fenetre
        dates = []
        for d in _DATE.finditer(fenetre):
            if _ANCIENNE.search(fenetre[max(0, d.start() - 40):d.start()]):
                continue
            j, mo, a, j2, nom, a2, h, mi = d.groups()
            if j:
                jour, mois, an = int(j), int(mo), int(a)
            else:
                jour, mois, an = (1 if j2.lower() == "1er" else int(j2)), MOIS[nom.lower()], int(a2) if a2 else None
            if an is not None and an < 100:
                an += 2000
            if an is None:            # « vendredi 11 décembre » : l'année de la parution, ou la suivante
                an = base.year + (1 if mois < base.month - 1 else 0)
            try:
                quand = dt.date(an, mois, jour)
            except ValueError:
                continue
            if quand < base - dt.timedelta(days=60):   # « 08 janvier 2026 » publié en décembre 2026 : coquille
                try:
                    quand = quand.replace(year=quand.year + 1)
                except ValueError:
                    continue
            hh, mm = (h, mi or "00") if h and int(h) <= 23 else ("23", "59")
            dates.append((quand, hh, mm))
        if dates:
            quand, hh, mm = max(dates)
            return _iso_paris(quand.year, quand.month, quand.day, hh, mm)
    return None


def to_md(rows: list[dict], metier: str) -> str:
    today = dt.date.today().isoformat()
    lines = [f"# Lotavis — {metier} — {today}", "", f"{len(rows)} appels d'offres ouverts.", ""]
    for r in rows:
        deadline = (r.get("datelimitereponse") or "?")[:10]
        deps = ", ".join(r.get("code_departement") or []) or "?"
        lots = ", ".join(r.get("descripteur_libelle") or [])
        lines += [
            f"## {html.unescape(r.get('objet') or '')}",
            f"- Acheteur : {html.unescape(r.get('nomacheteur') or '?')}",
            f"- Départements : {deps} · Date limite : {deadline}",
            f"- Métiers : {lots}",
            f"- Lien : {r.get('url_avis')}",
            "",
        ]
    return "\n".join(lines)


if __name__ == "__main__":
    metier = sys.argv[1] if len(sys.argv) > 1 else "electricite"
    days = int(sys.argv[2]) if len(sys.argv) > 2 else 7
    outdir = Path(__file__).parent / "out"
    outdir.mkdir(exist_ok=True)
    if metier == "rectificatifs":
        rows = rectificatifs(days)
        (outdir / "rectificatifs.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1))
        print(f"{len(rows)} rectificatifs et annulations -> {outdir / 'rectificatifs.json'}")
        sys.exit(0)
    rows = fetch(metier, days)
    ajout = par_un_lot(metier, days, {r["idweb"] for r in rows})
    print(f"{len(ajout)} avis ajoutés par le nom d'un de leurs lots")
    rows += ajout
    stem = outdir / f"{metier}-{dt.date.today().isoformat()}"
    stem.with_suffix(".json").write_text(json.dumps(rows, ensure_ascii=False, indent=2))
    stem.with_suffix(".md").write_text(to_md(rows, metier))
    print(f"{len(rows)} avis -> {stem}.md")
