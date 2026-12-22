"""Avis d'appel d'offres BOAMP des 400 derniers jours, en version courte (acheteur, SIRET, lots).

Sert à voir qu'un contrat à renouveler a DÉJÀ été remis en concurrence : les données de marchés (DECP)
n'enregistrent la relance qu'une fois le nouveau contrat signé, des mois après l'appel d'offres.
Contrôle n° 21 (22/12/2026) : trois contrats de l'AP-HP (Necker, Cochin) affichés « à préparer » alors que
l'appel d'offres 26-94319 de leur relance était déjà clos.

Usage : python3 boamp_historique.py [jours]   →  out/boamp_historique.json
"""
from __future__ import annotations

import datetime as dt
import json
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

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


def court(r: dict) -> dict:
    """Ce qui sert au rapprochement : SIRET de l'acheteur (eForms CompanyID, FNSimple siret) et noms de lots."""
    try:
        d = json.loads(r.get("donnees") or "{}")
    except ValueError:
        d = {}
    sirets, lots = set(), []
    for chemin, v in _feuilles(d):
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
            "date_limite": r.get("datelimitereponse"), "url": r.get("url_avis")}


def main(jours: int, nature: str = "APPEL_OFFRE", nom: str = "boamp_historique.json") -> None:
    since = (dt.date.today() - dt.timedelta(days=jours)).isoformat()
    termes = " OR ".join(f"search(descripteur_libelle,'{t}')" for t in TERMES)
    # Une requête Opendatasoft ne dépasse pas 10 000 lignes : on découpe par mois (revue de code du 22/12/2026).
    out, debut = [], dt.date.fromisoformat(since)
    while debut <= dt.date.today():
        fin = (debut.replace(day=1) + dt.timedelta(days=32)).replace(day=1)
        where = (f"dateparution>='{debut.isoformat()}' AND dateparution<'{fin.isoformat()}' "
                 f"AND nature='{nature}' AND ({termes})")
        offset = 0
        while True:
            q = urllib.parse.urlencode({"where": where, "limit": 100, "offset": offset, "order_by": "idweb asc",
                                        "select": "idweb,objet,nomacheteur,dateparution,datelimitereponse,url_avis,donnees"})
            req = urllib.request.Request(f"{API}?{q}", headers={"User-Agent": "Mozilla/5.0 (verification de liens)"})
            with urllib.request.urlopen(req, timeout=60) as r:
                data = json.load(r)
            batch = data.get("results", [])
            out += [court(x) for x in batch]
            offset += len(batch)
            if offset >= 9900 and offset < data.get("total_count", 0):
                raise SystemExit(f"Plus de 9 900 avis entre le {debut} et le {fin} : découper plus fin")
            if not batch or offset >= data.get("total_count", 0):
                break
        debut = fin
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
