"""Lotavis — département d'un code postal. Une seule fonction, utilisée par echeances.py et site_gen.py."""
from __future__ import annotations

import re


def dep_cp(cp: str | None) -> str | None:
    cp = re.sub(r"\D", "", cp or "")
    if len(cp) != 5:
        return None
    if cp.startswith("20"):            # Corse : le code postal commence par 20, le département est 2A ou 2B (207xx : cedex d'Ajaccio)
        return "2A" if cp[:3] in ("200", "201", "207") else "2B"
    if cp == "97133":                  # Saint-Barthélemy a un code postal de Guadeloupe
        return "977"
    if cp == "97150":                  # Saint-Martin aussi
        return "978"
    if cp.startswith("97"):            # 977xx et 978xx sont des cedex de La Réunion, pas des collectivités
        return cp[:3] if cp[:3] in ("971", "972", "973", "974", "975", "976") else "974"
    if cp.startswith("98"):            # 986 Wallis-et-Futuna, 987 Polynésie, 988 Nouvelle-Calédonie
        return cp[:3]
    return cp[:2]
