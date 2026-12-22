#!/usr/bin/env python3
"""Lotavis — complète nuts.json (code NUTS de niveau 3 → département) pour les départements encore inconnus.
Pour chacun, lit 40 avis récents du BOAMP diffusés dans ce département : chaque organisation y donne son
code postal et son code NUTS. À relancer de temps en temps, pas chaque jour."""
import json
import urllib.parse
import urllib.request
from pathlib import Path

from fetch import API
from site_gen import DEPS, NUTS, apprendre_nuts

ICI = Path(__file__).parent
for dep in sorted(set(DEPS) - set(NUTS.values())):
    q = urllib.parse.urlencode({"where": f"code_departement='{dep}' AND dateparution>='2026-09-01'",
                                "select": "idweb,donnees", "limit": 40, "order_by": "dateparution desc"})
    try:
        with urllib.request.urlopen(f"{API}?{q}", timeout=60) as r:
            apprendre_nuts(json.load(r).get("results", []))
    except Exception as e:
        print(dep, "indisponible :", e)
reste = sorted(set(DEPS) - set(NUTS.values()))
print(f"{len(NUTS)} codes NUTS connus ; départements sans code : {reste}")
