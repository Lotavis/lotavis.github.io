#!/usr/bin/env python3
"""Lotavis — produit l'alerte d'un client à partir des avis analysés.

Usage : python3 alerte.py profils/<client>.json out/<métier>-<date>.json
Sortie : texte de l'alerte (Markdown) à l'écran.

Profil client (JSON) :
  {"nom": "...", "departements": ["33", "24"], "notes": ["🟢", "🟠"], "delai_min_jours": 10}
"""
from __future__ import annotations

import json
import sys
from datetime import date, datetime
from pathlib import Path

from score import analyse, metier_of


def jours_restants(ao: dict) -> int | None:
    lim = ao.get("datelimitereponse")
    if not lim:
        return None
    return (datetime.fromisoformat(lim[:10]).date() - date.today()).days


def match(ao: dict, prof: dict) -> bool:
    if ao["note"] not in prof.get("notes", ["🟢"]):
        return False
    deps = set(prof.get("departements") or [])
    if deps and not deps & set(ao.get("code_departement") or []):
        return False
    j = jours_restants(ao)
    if j is not None and j < prof.get("delai_min_jours", 0):
        return False
    return True


def ligne(ao: dict) -> str:
    j = jours_restants(ao)
    lim = f"{ao['datelimitereponse'][:10]} ({j} j)" if j is not None else "à vérifier dans l'avis"
    lots = " ; ".join(ao["lots_elec"][:2]) or "voir l'avis"
    deps = ", ".join(ao.get("code_departement") or [])
    return (
        f"{ao['note']} **{ao.get('nomacheteur') or 'Acheteur'}** ({deps}) : {ao['objet'][:110]}\n"
        f"   • Lot : {lots}\n"
        f"   • Limite : {lim}\n"
        + (f"   • Montant estimé : {ao['montant']:,.0f} €\n".replace(",", " ") if ao.get("montant") else "")
        + (f"   • Qualifications demandées : {', '.join(ao['quals'])}\n" if ao.get("quals") else "")
        + f""
        f"   • Pourquoi : {', '.join(ao['raisons'])}\n"
        f"   • Avis : {ao.get('url_avis', '')}"
    )


def main() -> None:
    prof = json.loads(Path(sys.argv[1]).read_text())
    aos = json.loads(Path(sys.argv[2]).read_text())
    if aos and "note" not in aos[0]:  # avis bruts de fetch.py → on les note
        aos = analyse(aos, metier=metier_of(sys.argv[2]))
    ordre = {"🟢": 0, "🟠": 1, "🔴": 2}
    sel = sorted((a for a in aos if match(a, prof)),
                 key=lambda a: (ordre[a["note"]], jours_restants(a) or 999))
    print(f"⚡ **Lotavis — alerte pour {prof['nom']}** ({date.today():%d/%m/%Y})")
    print(f"{len(sel)} marché(s) pour toi sur {len(aos)} analysés.\n")
    for a in sel:
        print(ligne(a) + "\n")


if __name__ == "__main__":
    main()
