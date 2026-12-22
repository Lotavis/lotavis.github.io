#!/usr/bin/env python3
"""Lotavis — apprend sur TOUS les objets de la source quels mots s'écrivent avec une majuscule (noms propres)
ou tout en capitales (sigles). Écrit casse_table.json. À relancer de temps en temps, pas chaque jour.

Pourquoi : un tiers des objets est saisi tout en capitales. En les passant en minuscules on perdait
« Mont-de-Marsan », « EFS Grand Est » (contrôle qualité n° 3 du 21/12/2026).
On ne lit que les objets écrits normalement (moins de 30 % de capitales), sans leur premier mot, et un mot
n'entre dans la table que s'il est écrit sans minuscule initiale 92 fois sur 100, sur au moins 8 emplois.
"""
import json
import re
from pathlib import Path

import duckdb

ICI = Path(__file__).parent
URL = re.search(r'URL\s*=\s*\(?\s*"([^"]+)"', (ICI / "echeances.py").read_text()).group(1)
SEUIL, MINI = 0.92, 8

con = duckdb.connect()
con.execute("INSTALL httpfs; LOAD httpfs;")
rows = con.execute(f"""
    WITH objets AS (
        SELECT DISTINCT objet FROM read_parquet('{URL}')
        WHERE objet IS NOT NULL AND length(objet) > 20
          AND length(regexp_replace(objet, '[^A-ZÀ-Ý]', '', 'g')) < 0.3 * length(objet)
    ), mots AS (
        -- sans le premier mot, ni le mot qui suit un point, deux-points ou un tiret (majuscule de début)
        SELECT unnest(regexp_extract_all(regexp_replace(objet, '(^|[.:/–-])\\s*[A-Za-zÀ-ÿ]+', ' ', 'g'),
                                         '[A-Za-zÀ-ÖØ-öø-ÿ]{{3,}}')) AS m FROM objets
    )
    SELECT strip_accents(lower(m)) AS base, m AS forme, count(*) AS n FROM mots GROUP BY 1, 2
""").fetchall()
par_base: dict = {}
for base, forme, n in rows:
    par_base.setdefault(base, {})[forme] = n
table = {}
for base, formes in par_base.items():
    total = sum(formes.values())
    # Formes en minuscules : « marsan » 1 fois sur 347. Les capitales (« MARSAN ») ne comptent pas contre.
    minuscules = sum(n for f, n in formes.items() if f == f.lower())
    autres = {f: n for f, n in formes.items() if f != f.lower()}
    if autres and total >= MINI and 1 - minuscules / total >= SEUIL:
        forme = max(autres.items(), key=lambda x: x[1])[0]
        # Une ville souvent saisie en capitales (« CHARLEVILLE ») n'est pas un sigle : tout en capitales
        # seulement pour un mot court (6 lettres au plus) écrit ainsi au moins 3 fois sur 4.
        if forme.isupper():
            titres = {f: n for f, n in autres.items() if not f.isupper()}
            if len(forme) > 6 or sum(titres.values()) * 3 > autres[forme]:
                forme = max(titres.items(), key=lambda x: x[1])[0] if titres else forme.capitalize()
        table[base] = forme
# Mots communs : écrits en minuscules au moins une fois sur deux, sur au moins 5 emplois. Un mot en capitales
# qui n'est pas dans cette liste est pris pour un nom propre (« NEYRAT », « MAROT » : contrôle n° 5).
communs = sorted(b for b, formes in par_base.items()
                 if sum(n for f, n in formes.items() if f == f.lower()) >= max(5, 0.5 * sum(formes.values())))
(ICI / "communs.json").write_text(json.dumps(communs, ensure_ascii=False))
print(f"{len(communs)} mots communs")
(ICI / "casse_table.json").write_text(json.dumps(table, ensure_ascii=False, sort_keys=True, indent=0))
maj = sum(1 for v in table.values() if v.isupper())
print(f"{len(rows)} formes lues, {len(table)} mots dans la table, dont {maj} sigles")
for w in ("marsan", "mont", "efs", "nancy", "occitanie", "etat", "lot", "travaux", "gard", "angers", "min", "sdis", "ddfip", "pac", "heres", "martin", "marche", "est", "grand"):
    print(" ", w, "→", table.get(w), {k: v for k, v in sorted(par_base.get(w, {}).items(), key=lambda x: -x[1])[:3]})
