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

ICI = Path(__file__).parent
API = ("https://api-lannuaire.service-public.fr/api/explore/v2.1/catalog/datasets/"
       "api-lannuaire-administration/records")


def identifiant(url: str | None) -> str | None:
    m = re.search(r"lannuaire\.service-public\.gouv\.fr/.*/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$",
                  url or "")
    return m.group(1) if m else None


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
                try:
                    tels = [t.get("valeur") for t in json.loads(x.get("telephone") or "[]") if t.get("valeur")]
                except (ValueError, AttributeError):
                    tels = []
                # un numéro à 10 chiffres seulement : « 02 31 81 88 00 » ; le reste (texte, numéro court) n'est pas affiché
                tel = next((t for t in tels if re.fullmatch(r"0\d(?: ?\d\d){4}", t.strip())), None)
                out[x["id"]] = {"telephone": tel, "courriel": x.get("adresse_courriel") or None,
                                "mis_a_jour": (x.get("date_modification") or "")[:10] or None}
        time.sleep(0.5)
    (ICI / "out" / "annuaire.json").write_text(json.dumps(out, ensure_ascii=False, indent=0, sort_keys=True))
    print(f"{len(out)} fiches de l'annuaire lues sur {len(ids)}, "
          f"{sum(1 for v in out.values() if v['telephone'])} avec un téléphone -> out/annuaire.json")


if __name__ == "__main__":
    main()
