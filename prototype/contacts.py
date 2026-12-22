#!/usr/bin/env python3
"""Lotavis — vérifie que le lien « Contact de l'acheteur » mène à un résultat.

Constat du contrôle qualité du 21/12/2026 : la recherche « Commune de Cannes Cannes » sur l'annuaire de
l'administration ne trouve rien, « mairie Cannes » trouve. On essaie donc, pour chaque acheteur, quelques
formulations, et on garde la première qui donne au moins un résultat. Sans résultat : pas de lien sur la fiche.

Résultats gardés dans contacts.json (une seule requête par acheteur, jamais refaite) ; une pause entre deux
requêtes ; robots.txt du site autorise /recherche (lu le 21/12/2026).
Usage : python3 contacts.py [nombre maximum de nouveaux acheteurs à vérifier]
"""
from __future__ import annotations

import json
import re
import sys
import time
import urllib.parse
import urllib.request
import html
import unicodedata
from pathlib import Path

ICI = Path(__file__).parent
CACHE = ICI / "contacts.json"
RECHERCHE = "https://lannuaire.service-public.gouv.fr/recherche?whoWhat="
PAUSE = 0.5


def cle(acheteur: str, ville: str | None) -> str:
    return f"{' '.join((acheteur or '').lower().split())}|{(ville or '').lower()}"


def plat(t: str) -> str:
    t = unicodedata.normalize("NFD", (t or "").lower())
    return " ".join(re.sub(r"[^a-z0-9]+", " ", "".join(c for c in t if unicodedata.category(c) != "Mn")).split())


VIDES = {"de", "du", "des", "la", "le", "les", "d", "l", "et", "en", "sur", "sous", "aux", "au"}


def candidats(acheteur: str, ville: str | None) -> list:
    """[(requête, règle)] — règle « mairie » : on veut la fiche « Mairie - <commune> » exacte ;
    règle « nom » : on veut une fiche dont le titre contient tous les mots du nom de l'acheteur."""
    nom = " ".join(re.sub(r"\([^)]*\)", " ", acheteur or "").split())
    m = re.match(r"(?i)\s*(commune|ville|mairie)\s+(?:de\s+la\s+|de\s+l'|de\s+|d'|du\s+|des\s+)?(.+)", nom)
    if m:
        communes = [c for c in dict.fromkeys([ville, m.group(2)]) if c]
        return [(f"mairie {c}", ("mairie", c)) for c in communes][:2]
    if re.match(r"(?i)\s*(conseil d[ée]partemental|d[ée]partement)\b", nom):
        return [("conseil départemental", ("titre", "conseil departemental"))]   # complété par le département
    return [(nom, ("nom", nom))]


def resultats(requete: str, ou: str) -> list | None:
    """[(titre, adresse de la fiche)] ou None si l'annuaire ne répond pas comme prévu (on réessaiera)."""
    url = RECHERCHE + urllib.parse.quote_plus(requete) + ("&where=" + urllib.parse.quote_plus(ou) if ou else "")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (verification de liens)"})
    try:
        page = urllib.request.urlopen(req, timeout=20).read().decode("utf-8", "replace")
    except Exception:
        return None
    if re.search(r"Aucun r[ée]sultat|\b0\s*r[ée]sultat", page):
        return []
    if not re.search(r"[1-9]\d*\s*r[ée]sultats?", page):
        return None                      # maintenance, page changée : on ne conclut rien
    return [(html.unescape(t).strip(), u) for u, t in re.findall(
        r'<a[^>]+href="(https://lannuaire\.service-public\.gouv\.fr/[a-z0-9-]+/[a-z0-9-]+/[0-9a-f-]{36})"[^>]*>\s*([^<]+)', page)]


def choisir(res: list, regle: tuple, ou: str = "", ville: str | None = None) -> str:
    """La fiche qui est bien celle de l'acheteur, ou ""."""
    genre, valeur = regle
    v = plat(valeur)
    for titre, url in res:
        t = plat(titre)
        if genre == "mairie" and (t == f"mairie {v} {v}" or t == f"mairie {v}"):
            return url
        # égalité, pas « commence par » : « Loire » ne doit pas accepter « Loire-Atlantique »
        if genre == "titre" and ou and plat(titre.split(" - ")[0]) == v and \
                plat(titre.split(" - ")[1] if " - " in titre else "") == plat(ou):
            return url
        if genre == "nom":
            mots = [w for w in v.split() if w not in VIDES and len(w) > 2]
            # Le titre est « Nom du service - Commune » : le nom doit être celui de l'acheteur, mot pour mot,
            # et la commune la sienne. Sinon « CCAS » de Montpellier mène au CCAS d'Abeilhan, et la Caf du
            # Nord à son guichet d'Armentières (revue de code et contrôle n° 4 du 21/12/2026).
            parties = titre.split(" - ")
            tete = [w for w in plat(parties[0]).split() if w not in VIDES and len(w) > 2]
            lieu = plat(" ".join(parties[1:]))
            if len(mots) >= 2 and sorted(tete) == sorted(mots) and ville and plat(ville) in lieu \
                    and not re.search(r"accueil|antenne|permanence|point |agence", lieu):
                return url
    return ""


def main() -> None:
    nombres = [a for a in sys.argv[1:] if a.isdigit()]
    maxi = int(nombres[0]) if nombres else 10_000
    cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    cache = {k: v for k, v in cache.items() if v == "" or v.startswith("https://")}   # ancien format : à refaire
    if "--refaire-noms" in sys.argv:     # après un changement de la règle « nom » : seules les mairies restent
        cache = {k: v for k, v in cache.items() if not v or re.match(r"(commune|ville|mairie)\b", k)}
    if "--refaire-departements" in sys.argv:
        cache = {k: v for k, v in cache.items() if not re.match(r"(conseil d[ée]partemental|d[ée]partement)\b", k)}
    deps = json.loads((ICI / "deps.json").read_text())
    rows = json.loads((ICI / "out" / "echeances.json").read_text())
    a_faire = {}
    for r in rows:
        k = cle(r["acheteur"], r.get("ville"))
        if k not in cache and k not in a_faire:
            ou = deps.get(r["dep"], "")
            if re.match(r"(?i)\s*(conseil d[ée]partemental|d[ée]partement)\b", r["acheteur"] or ""):
                # le département de l'ACHETEUR, lu dans son nom, pas celui où se font les travaux
                nom = plat(r["acheteur"])
                ou = next((d for d in sorted(deps.values(), key=len, reverse=True)
                           if re.search(rf"\b{re.escape(plat(d))}$", nom)), "")
            a_faire[k] = (r["acheteur"], r.get("ville"), ou)
    print(f"{len(cache)} acheteurs déjà vérifiés, {len(a_faire)} nouveaux", flush=True)
    for i, (k, (ach, ville, ou)) in enumerate(sorted(a_faire.items())[:maxi]):
        trouve, panne = "", False
        for requete, regle in candidats(ach, ville):
            res = resultats(requete, ou)
            time.sleep(PAUSE)
            if res is None:
                panne = True
                break
            trouve = choisir(res, regle, ou, ville)
            if trouve:
                break
        if not panne:
            cache[k] = trouve
        if i % 25 == 24:
            CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=0, sort_keys=True))
            print(f"  {i + 1}/{len(a_faire)}", flush=True)
    CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=0, sort_keys=True))
    ok = sum(1 for v in cache.values() if v)
    print(f"{len(cache)} acheteurs vérifiés : {ok} avec la fiche exacte, {len(cache) - ok} sans")


if __name__ == "__main__":
    main()
