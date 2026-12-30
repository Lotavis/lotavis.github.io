"""Avis d'appel d'offres BOAMP des 400 derniers jours, en version courte (acheteur, SIRET, lots).

Sert à voir qu'un contrat à renouveler a DÉJÀ été remis en concurrence : les données de marchés (DECP)
n'enregistrent la relance qu'une fois le nouveau contrat signé, des mois après l'appel d'offres.
Contrôle n° 21 (22/12/2026) : trois contrats de l'AP-HP (Necker, Cochin) affichés « à préparer » alors que
l'appel d'offres 26-94319 de leur relance était déjà clos.

Usage : python3 boamp_historique.py [jours]   →  out/boamp_historique.json
"""
from __future__ import annotations

import datetime as dt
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

from fetch import date_reportee, oublies, uniques

API = "https://boamp-datadila.opendatasoft.com/api/explore/v2.1/catalog/datasets/boamp/records"
TERMES = ["electricite", "chauffage", "plomberie", "climatisation", "ventilation", "couverture", "étanchéité",
          "charpente", "peinture", "menuiserie"]


def _feuilles(o, chemin=""):
    if isinstance(o, dict):
        for k, v in o.items():
            yield from _feuilles(v, f"{chemin}/{k}")
    elif isinstance(o, list):
        for v in o:
            yield from _feuilles(v, chemin)
    elif o is not None:
        yield chemin, str(o)


def heure_ecrite(feuilles: list, limite: str | None) -> str | None:
    """« 12h00 » : l'heure limite des offres telle que l'acheteur l'écrit, le jour de `limite`. Contrôle n° 83 : 30 contrats
    « déjà remis en concurrence » donnaient la date sans l'heure. Le champ de l'API n'est pas repris : il est tantôt à l'heure
    de Paris, tantôt en temps universel. Rien si deux lots ont deux heures."""
    if not limite:
        return None
    if re.search(r"T(?!00:00)\d\d:\d\d.*\+0[12]:00$", limite):       # heure lue dans la phrase du report, déjà à Paris
        return f"{limite[11:13]}h{limite[14:16]}"
    heures, jour = set(), ""
    for chemin, v in feuilles:
        if chemin.endswith("TenderSubmissionDeadlinePeriod/cbc:EndDate"):
            jour = v[:10]
        elif chemin.endswith("TenderSubmissionDeadlinePeriod/cbc:EndTime") and jour == limite[:10]:
            heures.add(v[:5])
        elif chemin.endswith("/dateReceptionOffres") and v[:10] == limite[:10] and re.match(r"T\d\d:\d\d", v[10:]):
            heures.add(v[11:16])
    heures -= {"00:00"}
    return heures.pop().replace(":", "h") if len(heures) == 1 else None


def court(r: dict) -> dict:
    """Ce qui sert au rapprochement : SIRET de l'acheteur (eForms CompanyID, FNSimple siret) et noms de lots."""
    try:
        d = json.loads(r.get("donnees") or "{}")
    except ValueError:
        d = {}
    sirets, lots = set(), []
    feuilles = list(_feuilles(d))
    limite = date_reportee(r, r.get("donnees"))
    for chemin, v in feuilles:
        if re.search(r"(PartyLegalEntity/cbc:CompanyID(/#text)?|/siret|/codeIdentificationNational)$", chemin):
            s = re.sub(r"\D", "", v)
            if len(s) in (9, 14):
                sirets.add(s[:9])
        elif re.search(r"(ProcurementProjectLot/cac:ProcurementProject/cbc:Name(/#text)?|lots/lot/(intitule|description))$",
                       chemin):
            lots.append(v[:200])
        elif re.search(r"ProcurementProjectLot/cac:ProcurementProject/cbc:Description(/#text)?$", chemin) and lots:
            # contrôle n° 33 : 6 lots au même nom (SGAR AURA, 26-98653) ; la zone n'est que dans la description
            # (« Départements : 38, 73, 74 »). Elle est collée au nom du lot qu'elle suit.
            lots[-1] = f"{lots[-1]} | {v[:200]}"
    return {"idweb": r.get("idweb"), "objet": r.get("objet"), "acheteur": r.get("nomacheteur"),
            "sirens": sorted(sirets), "lots": lots, "parution": r.get("dateparution"),
            "date_limite": limite, "heure": heure_ecrite(feuilles, limite), "url": r.get("url_avis")}


# Contrôle n° 42 : 9 contrats relancés passaient, leur avis n'étant classé sous aucun de nos dix termes (« Eclairage public »,
# « Signalisation », « Porte automatique », « Voirie et réseaux divers »). On relit donc le titre de TOUS les avis.
OBJET_METIER = re.compile(
    r"electri|eclairage|courants? (?:fort|faible)|alarme|intrusion|video|controles? d.acces|interphon|signalisation lum|"
    r"tricolore|portail|portes? |automati|motoris|desenfum|incendie|chauff|clim|ventil|plomb|thermi|cvc|frigori|froid|"
    r"sanitaire|toiture|couvertur|etanche|charpente|peint|menuis|serrur|stores?|volets?|fermeture|tous corps|"
    r"corps d.etat|batiments?|multi.?techn|balis|reseaux? sec|photovolt|recharge|patrimoine|"
    # 29/12/2026 (Chartres, 26-113497 ouvert, contrat affiché « dans 4 mois ») : 65 contrats du site n'avaient aucun de ces mots
    r"electrogen|onduleur|haute tension|\bhta\b|\bht ?/ ?bt\b|transfo(?:rmat|\b)|condensateur|chaudiere|\bvmc\b|piscine|patinoire|nautique|"
    r"installations? techniques?|energie|cloison|facade|appels? (?:malade|d.urgence)|cablage|infrastructures? numeri|\birve\b|"
    r"illuminations?|decorations? lumin")
OBJET_RECURRENT = re.compile(r"entretien|maintenance|exploitation|depannage|accord.cadre|bons? de commande|"
                             r"travaux courants|multi.?technique")

# Contrôle n° 46 (AP-HP) : « Marché de travaux d'entretien 2025-2029 » ne nomme aucun métier, ils sont dans les lots.
# 577 avis de ce genre sur 248 271 depuis mars 2024.
OBJET_GENERAL = re.compile(
    r"travaux (?:divers )?(?:d.)?(?:entretien|maintenance)|(?:petits|menus) travaux|entretien courant|"
    r"gros(?:ses?)? (?:reparation|entretien)|travaux (?:neufs|courants)|"
    r"travaux.{0,40}(?:reparation|renovation).{0,40}entretien")
OBJET_DEHORS = re.compile(
    r"voirie|espaces? verts?|route|chaussee|assainiss|cours d.eau|riviere|elagage|arbor|paysag|fosses?|berges?|digue|"
    r"reseaux? d.eau|eau potable|forest|sentier|terrain|ouvrages? d.art|marquage|chemin|plantation|vegeta|nettoy|propre")


def au_titre(objet: str) -> bool:
    """`objet` sans accents ni majuscules : le titre annonce-t-il un contrat récurrent du bâtiment ?"""
    return bool(OBJET_METIER.search(objet) and OBJET_RECURRENT.search(objet)
                or OBJET_GENERAL.search(objet) and not OBJET_DEHORS.search(objet))


def _lire(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (verification de liens)"})
    # 27/12/2026 : une seule réponse coupée en route a fait perdre tout l'historique, et le site s'est publié sans les
    # relances. On reprend deux fois, comme fetch.lire ; un refus de la source n'est pas insisté.
    for essai in range(3):
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                return json.load(r)
        except urllib.error.HTTPError:
            raise
        except (OSError, http.client.HTTPException, ValueError):
            if essai == 2:
                raise
            time.sleep(5 * (essai + 1))
    raise AssertionError("inatteignable")


def complement(since: str, connus: set) -> list:
    """Avis au titre récurrent et du bâtiment que les termes du BOAMP n'ont pas donnés. L'export léger (sans le texte)
    n'a pas la limite de 10 000 lignes ; le texte est demandé ensuite, par paquets de 100."""
    plat = lambda t: "".join(c for c in unicodedata.normalize("NFD", (t or "").lower()) if not unicodedata.combining(c))
    q = urllib.parse.urlencode({"where": f"dateparution>='{since}' AND nature='APPEL_OFFRE'", "select": "idweb,objet"})
    ids = sorted({r["idweb"] for r in _lire(API.replace("/records", "/exports/json") + "?" + q)
                  if r["idweb"] not in connus and au_titre(plat(r["objet"]))})
    out = []
    for i in range(0, len(ids), 100):
        liste = ",".join(f"'{x}'" for x in ids[i:i + 100])
        q = urllib.parse.urlencode({"where": f"idweb in ({liste})", "limit": 100, "order_by": "idweb asc",
                                    "select": "idweb,objet,nomacheteur,dateparution,datelimitereponse,url_avis,etat,annonce_lie,donnees"})
        out += [court(x) for x in _lire(f"{API}?{q}").get("results", [])]
    if len(out) != len(ids):
        print(f"ATTENTION : {len(ids) - len(out)} avis du complément n'ont pas été rendus")
    return out


def main(jours: int, nature: str = "APPEL_OFFRE", nom: str = "boamp_historique.json") -> None:
    since = (dt.date.today() - dt.timedelta(days=jours)).isoformat()
    termes = " OR ".join(f"search(descripteur_libelle,'{t}')" for t in TERMES)
    # Une requête Opendatasoft ne dépasse pas 10 000 lignes : on découpe par mois (revue de code du 22/12/2026).
    out, debut = [], dt.date.fromisoformat(since)
    while debut <= dt.date.today():
        fin = (debut.replace(day=1) + dt.timedelta(days=32)).replace(day=1)
        where = (f"dateparution>='{debut.isoformat()}' AND dateparution<'{fin.isoformat()}' "
                 f"AND nature='{nature}' AND ({termes})")
        offset, du_mois = 0, []
        champs = "idweb,objet,nomacheteur,dateparution,datelimitereponse,url_avis,etat,annonce_lie,donnees"
        while True:
            q = urllib.parse.urlencode({"where": where, "limit": 100, "offset": offset, "order_by": "idweb asc", "select": champs})
            data = _lire(f"{API}?{q}")
            batch = data.get("results", [])
            du_mois += [court(x) for x in batch]
            offset += len(batch)
            if offset >= 9900 and offset < data.get("total_count", 0):
                raise SystemExit(f"Plus de 9 900 avis entre le {debut} et le {fin} : découper plus fin")
            if not batch or offset >= data.get("total_count", 0):
                break
        out += uniques(du_mois + [court(x) for x in oublies(where, champs, du_mois)])
        debut = fin
    if nature == "APPEL_OFFRE":
        try:
            plus = complement(since, {h["idweb"] for h in out})
        except (OSError, http.client.HTTPException, ValueError) as e:      # réseau ou réponse illisible : les avis déjà lus sont gardés
            print(f"ATTENTION : complément par le titre indisponible ({e})")
            plus = []
        print(f"{len(plus)} avis ajoutés d'après leur titre")
        out += plus
    f = Path(__file__).parent / "out" / nom
    f.write_text(json.dumps(out, ensure_ascii=False))
    print(f"{len(out)} avis depuis le {since} -> {f}")


if __name__ == "__main__":
    j = int(sys.argv[1]) if len(sys.argv) > 1 else 400
    main(j)
    # Avis d'attribution (22/12/2026) : une relance au titre codé (« AC_GROUPES_ELEC_ARA_2026 ») n'est vue que là.
    # Ils ne retirent rien seuls : echeances.py en tire une liste à relire à la main (6 justes sur 37 à la mesure).
    try:
        main(j, "ATTRIBUTION", "boamp_attributions.json")
    except Exception as e:   # l'historique des appels d'offres reste utilisable
        print(f"Avis d'attribution indisponibles : {e}")
