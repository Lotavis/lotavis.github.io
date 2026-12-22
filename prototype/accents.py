#!/usr/bin/env python3
"""Lotavis — remet les accents oubliés par les acheteurs (« reparation » → « réparation »).

La table n'est pas écrite à la main : elle est apprise sur les textes correctement accentués de la source.
Un mot sans accent n'est corrigé que si, dans ces textes, sa forme accentuée l'emporte à 90 % au moins
(« marche » / « marché », « cote » / « côté » restent donc tels quels quand il y a un doute).
Un texte déjà en partie accentué n'est corrigé que pour les mots sûrs à 93 %.
"""
from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

MOT = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿŒœ]+")
SEUIL, MINI, LONGUEUR = 0.9, 3, 4
SEUIL_STRICT, MINI_STRICT = 0.93, 8   # pour un texte déjà en partie accentué


def sans_accent(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn")


def a_des_accents(t: str) -> bool:
    return sans_accent(t) != t


def apprendre(textes: list) -> dict:
    """{mot sans accent: (mot accentué, sûr)} à partir des textes qui portent des accents."""
    formes: dict = defaultdict(Counter)
    for t in textes:
        if not t or not a_des_accents(t):
            continue
        for m in MOT.findall(t):
            if m.isupper() and not a_des_accents(m):   # capitales sans accent : ne prouve rien
                continue
            bas = m.lower()
            formes[sans_accent(bas)][bas] += 1
    # Base : la table apprise sur toute la source (accents_source.py). Nos textes la complètent.
    f = Path(__file__).parent / "accents_table.json"
    table = {k: tuple(v) for k, v in json.loads(f.read_text()).items()} if f.exists() else {}
    # Mots sans autre lecture possible, que la source écrit trop souvent sans accent pour passer le seuil.
    table.update({"electricite": ("électricité", True), "electrique": ("électrique", True)})
    for ambigu in ("cote", "cotes"):                     # cote, côte, coté : on ne tranche pas
        table.pop(ambigu, None)
    for base, c in formes.items():
        if base in table:
            continue
        if len(base) < LONGUEUR:
            continue
        forme, n = c.most_common(1)[0]
        if forme != base and n >= MINI and n / sum(c.values()) >= SEUIL:
            table[base] = (forme, n >= MINI_STRICT and n / sum(c.values()) >= SEUIL_STRICT)
    return table


def _casse(modele: str, mot: str) -> str:
    if modele.isupper() and len(modele) > 1:
        return mot.upper()
    return mot[:1].upper() + mot[1:] if modele[:1].isupper() else mot


def corriger(texte: str, table: dict) -> str:
    if not texte:
        return texte
    partiel = a_des_accents(texte)

    def un(m: re.Match) -> str:
        mot = m.group(0)
        forme, sur = table.get(mot.lower(), (None, False))
        if not forme and mot[0] in "AEIOUCaeiouc":
            # « Electricité », « Etat » : seul l'accent de la première lettre manque
            f2, s2 = table.get(sans_accent(mot.lower()), (None, False))
            if f2 and f2[1:] == mot.lower()[1:]:
                forme, sur = f2, True
        if mot.lower() in ("marche", "marches"):
            avant, apres = texte[max(0, m.start() - 9):m.start()].lower(), texte[m.end():m.end() + 6].lower()
            # « mise en marche », « état de marche », « marche/arrêt », « marche forcée »
            if avant.endswith(("en ", "tat de ", "ordre de ")) or apres.startswith(("/", " arr", " forc", " à pied")):
                return mot
        return _casse(mot, forme) if forme and (sur or not partiel) else mot
    return MOT.sub(un, texte)


def ville_dans_nom(nom: str, ville: str | None) -> str:
    """« Commune de Venissieux » + ville officielle « Vénissieux » → « Commune de Vénissieux »."""
    if not nom or not ville or not a_des_accents(ville) and "-" not in ville:
        return nom
    motif = r"[ -]".join(re.escape(p) for p in re.split(r"[ -]", sans_accent(ville)) if p)
    m = re.search(rf"(?<![A-Za-z]){motif}(?![A-Za-z])", sans_accent(nom), re.I)   # même longueur que nom
    return nom[:m.start()] + ville + nom[m.end():] if m else nom


if __name__ == "__main__":
    import json
    from pathlib import Path
    rows = json.loads((Path(__file__).parent / "out" / "echeances.json").read_text())
    textes = [r["objet"] for r in rows] + [r["acheteur"] for r in rows] + [r.get("ville") or "" for r in rows]
    table = apprendre(textes)
    change = [(r["objet"], corriger(r["objet"], table)) for r in rows if corriger(r["objet"], table) != r["objet"]]
    print(f"{len(table)} mots appris, dont {sum(1 for v in table.values() if v[1])} sûrs ; "
          f"{len(change)} objets corrigés sur {len(rows)}")
    import random
    random.seed(1)
    for o, n in random.sample(change, 12):
        print(" -", n[:110])
