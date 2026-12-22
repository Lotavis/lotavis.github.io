#!/usr/bin/env python3
"""Lotavis — apprend la table des accents sur TOUS les objets de la source (3,4 millions de marchés),
pas seulement sur nos 2 000 contrats. Écrit accents_table.json. À relancer de temps en temps, pas chaque jour.

Même règle que accents.py : on ne compte que les objets qui portent déjà des accents, on ignore les mots
écrits en capitales sans accent, et un mot n'entre dans la table que si sa forme accentuée l'emporte à 90 %.
"""
import json
import re
from pathlib import Path

import duckdb

from accents import LONGUEUR, MINI, MINI_STRICT, SEUIL, SEUIL_STRICT

ICI = Path(__file__).parent
URL = re.search(r'URL\s*=\s*\(?\s*"([^"]+)"', (ICI / "echeances.py").read_text()).group(1)

con = duckdb.connect()
con.execute("INSTALL httpfs; LOAD httpfs;")
rows = con.execute(f"""
    WITH objets AS (
        SELECT DISTINCT objet FROM read_parquet('{URL}')
        WHERE objet IS NOT NULL AND regexp_matches(objet, '[àâçéèêëîïôùûü]')
    ), mots AS (
        SELECT unnest(regexp_extract_all(objet, '[A-Za-zÀ-ÖØ-öø-ÿŒœ]{{{LONGUEUR},}}')) AS m FROM objets
    )
    SELECT strip_accents(lower(m)) AS base, m AS forme, count(*) AS n
    FROM mots
    WHERE NOT (m = upper(m) AND strip_accents(m) = m)
    GROUP BY 1, 2
""").fetchall()
brut: dict = {}
for base, forme, n in rows:
    brut.setdefault(base, {})[forme] = n
# « Etat », « Electricité » : la capitale initiale est souvent laissée sans accent. Si le reste du mot est celui
# de la forme accentuée la plus fréquente, cette écriture ne dit rien : on ne la compte pas contre l'accent.
par_base: dict = {}
for base, formes in brut.items():
    bas: dict = {}
    for f, n in formes.items():
        bas[f.lower()] = bas.get(f.lower(), 0) + n
    gagnant = max(bas.items(), key=lambda x: x[1])[0]
    compte: dict = {}
    for f, n in formes.items():
        if f[0].isupper() and f[0] in "AEIOUC" and f.lower() != gagnant and f.lower()[1:] == gagnant[1:]:
            continue
        compte[f.lower()] = compte.get(f.lower(), 0) + n
    par_base[base] = compte
table = {}
for base, formes in par_base.items():
    forme, n = max(formes.items(), key=lambda x: x[1])
    total = sum(formes.values())
    if forme != base and n >= MINI and n / total >= SEUIL:
        table[base] = [forme, bool(n >= MINI_STRICT and n / total >= SEUIL_STRICT)]
(ICI / "accents_table.json").write_text(json.dumps(table, ensure_ascii=False, sort_keys=True, indent=0))
print(f"{len(rows)} formes lues, {len(table)} mots dans la table, dont {sum(1 for v in table.values() if v[1])} sûrs")
for w in ("motorises", "candelabres", "echelles", "bouees", "electriques", "marche", "cote", "metropolitain", "batiments", "superieure"):
    print(" ", w, "→", table.get(w))
