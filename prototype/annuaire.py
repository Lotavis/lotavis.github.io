#!/usr/bin/env python3
"""Lotavis — téléphone et e-mail des acheteurs, depuis l'annuaire de l'administration (service-public).

Regard extérieur du 22/12/2026 (couvreur, Calvados) : « pas de numéro sur la fiche ». contacts.json donne, pour
chaque acheteur trouvé, l'adresse de sa fiche sur lannuaire.service-public.gouv.fr ; l'identifiant au bout de cette
adresse est celui du jeu de données ouvert « api-lannuaire-administration » (Premier ministre, Licence Ouverte,
vu sur data.gouv.fr le 22/12/2026). On lit son téléphone, son e-mail et la date de mise à jour de la fiche.
Vérifié sur 6 fiches (Honfleur, La Ferté-Bernard, CD 66, Le Tampon, Châteaurenard, Pernes) : identiques à la page.

Usage : python3 annuaire.py   →  out/annuaire.json  {identifiant: {telephone, courriel, mis_a_jour}}
"""
from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path

from contacts import cle

ICI = Path(__file__).parent
API = ("https://api-lannuaire.service-public.fr/api/explore/v2.1/catalog/datasets/"
       "api-lannuaire-administration/records")


def identifiant(url: str | None) -> str | None:
    m = re.search(r"lannuaire\.service-public\.gouv\.fr/.*/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$",
                  url or "")
    return m.group(1) if m else None


# Relus le 22/12/2026 : la fiche de l'annuaire porte le SIRET de l'acheteur mais n'est pas le service qui achète.
SIRET_ECARTES = {
    "17750460200075",  # DRAC Île-de-France -> « Unité départementale de l'architecture »
    "24720068600100",  # CC du Perche Émeraude -> fiche « Pays de l'Huisne Sarthoise »
}


def telephone(tels: list[str]) -> str | None:
    """Premier numéro à 10 chiffres, écrit « 02 31 81 88 00 » ; « +33296374368 » est remis sous cette forme.
    Un numéro court (« 39 75 ») ou un texte n'est pas affiché."""
    for t in tels:
        n = re.sub(r"[\s.]", "", t or "")
        n = "0" + n[3:] if n.startswith("+33") else n
        if re.fullmatch(r"0\d{9}", n):
            return " ".join(n[i:i + 2] for i in range(0, 10, 2))
    return None


def fiche(x: dict) -> dict:
    try:
        tels = [t.get("valeur") for t in json.loads(x.get("telephone") or "[]") if t.get("valeur")]
    except (ValueError, AttributeError):
        tels = []
    return {"telephone": telephone(tels), "courriel": x.get("adresse_courriel") or None,
            "mis_a_jour": (x.get("date_modification") or "")[:10] or None}


def main() -> None:
    contacts = json.loads((ICI / "contacts.json").read_text())
    ids = sorted({i for i in (identifiant(v) for v in contacts.values() if isinstance(v, str)) if i})
    out = {}
    for k in range(0, len(ids), 50):
        lot = ids[k:k + 50]
        where = "id IN (" + ",".join(f'"{i}"' for i in lot) + ")"
        q = urllib.parse.urlencode({"where": where, "limit": 100,
                                    "select": "id,telephone,adresse_courriel,date_modification"})
        req = urllib.request.Request(f"{API}?{q}", headers={"User-Agent": "Mozilla/5.0 (verification de liens)"})
        with urllib.request.urlopen(req, timeout=60) as r:
            for x in json.load(r).get("results", []):
                out[x["id"]] = fiche(x)
        time.sleep(0.5)
    # Acheteurs sans fiche trouvée par leur nom : on cherche par leur SIRET (champ « siret » de l'annuaire,
    # lu le 22/12/2026). Une paire SIRET -> fiche n'est affichée qu'après relecture (siret_relus.json) : une paire
    # nouvelle, ou dont la fiche a changé, est écrite « à relire » dans le journal et reste sans téléphone.
    # Gardée seulement si toutes les fiches du SIRET donnent le même numéro (CCAS de Calais : 3 numéros, écarté).
    relus = json.loads((ICI / "siret_relus.json").read_text())
    sans_nom = {}
    for c in json.loads((ICI / "out" / "echeances.json").read_text()):
        siret = c.get("acheteur_siret") or ""
        if (re.fullmatch(r"\d{14}", siret) and siret not in SIRET_ECARTES
                and identifiant(contacts.get(cle(c["acheteur"], c.get("ville")))) not in out):
            sans_nom[siret] = c["acheteur"]
    sirets = sorted(sans_nom)
    par_siret: dict[str, list] = {}
    for k in range(0, len(sirets), 50):
        lot = sirets[k:k + 50]
        q = urllib.parse.urlencode({"where": "siret IN (" + ",".join(f'"{i}"' for i in lot) + ")", "limit": 100,
                                    "select": "id,nom,siret,telephone,adresse_courriel,date_modification"})
        req = urllib.request.Request(f"{API}?{q}", headers={"User-Agent": "Mozilla/5.0 (verification de liens)"})
        with urllib.request.urlopen(req, timeout=60) as r:
            for x in json.load(r).get("results", []):
                par_siret.setdefault(x["siret"], []).append((x, fiche(x)))
        time.sleep(0.5)
    for siret, paires in sorted(par_siret.items()):
        if sorted(x["id"] for x, _ in paires) != (relus.get(siret) or {}).get("fiches"):
            print(f"  à relire : SIRET {siret} {sans_nom[siret]} / annuaire "
                  + " ; ".join(f"{x['nom']} ({x['id']})" for x, _ in paires))
            continue
        fs = [f for _, f in paires]
        if len({f["telephone"] for f in fs}) == 1 and len({f["courriel"] for f in fs}) == 1:
            out["siret:" + siret] = fs[0]
    (ICI / "out" / "annuaire.json").write_text(json.dumps(out, ensure_ascii=False, indent=0, sort_keys=True))
    print(f"{len(ids)} fiches trouvées par le nom, {sum(1 for k in out if k.startswith('siret:'))} acheteurs par le SIRET, "
          f"{sum(1 for v in out.values() if v['telephone'])} avec un téléphone -> out/annuaire.json")


if __name__ == "__main__":
    main()
