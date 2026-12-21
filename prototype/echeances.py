#!/usr/bin/env python3
"""Lotavis — repère les contrats publics d'entretien qui vont se terminer (donc être relancés).

Source : « Données essentielles de la commande publique consolidées (format tabulaire) »,
data.gouv.fr, Licence Ouverte 2.0. Lu à distance avec DuckDB (pas de téléchargement complet).

Usage : python echeances.py            → out/echeances.json
Dépendance : duckdb  (local : `uv run --with duckdb python echeances.py`)

Limites connues :
- la date de fin est une ESTIMATION (date de notification + durée déclarée) ;
- on ne garde que les contrats récurrents (entretien, maintenance, accords-cadres) :
  un chantier ponctuel n'est pas relancé ;
- le nom du titulaire n'est pas publié (certains sont des personnes physiques).
"""
from __future__ import annotations

import json
import re
from datetime import date, timedelta
from pathlib import Path

import duckdb

URL = "https://www.data.gouv.fr/api/1/datasets/r/11cea8e8-df3e-4ed1-932b-781e2635e432"

# Codes CPV par métier (préfixes).
CPV = {
    "electricite": ["4531", "50711", "50232"],  # installations électriques, maintenance élec, éclairage public
    "cvc": ["4533", "5072", "5073"],             # plomberie/chauffage, maintenance chauffage, froid/clim
    "couverture": ["45261"],                     # charpente, couverture, étanchéité
    "peinture": ["4544"],                        # peinture, vitrerie
    "menuiserie": ["4542"],                      # menuiserie, charpenterie
}
RECURRENT = ("entretien", "maintenance", "exploitation", "dépannage", "depannage",
             "accord-cadre", "accord cadre", "bons de commande", "vérification", "verification")


# Hors sujet pour un artisan du métier (repéré à l'audit du 21/12/2026).
EXCLUS = {
    "electricite": ("illumination", "décors", "decors", "communications numériques", "fibre optique",
                    "téléphonie", "telephonie", "vidéoprotection", "videoprotection"),
}


def departement(code: str | None, type_code: str | None, defaut: str, objet: str = "") -> str:
    """Département du lieu d'exécution si on sait le lire, sinon celui écrit dans l'objet, sinon l'acheteur."""
    code, t = (code or "").strip(), (type_code or "").lower()
    if re.fullmatch(r"\d{5}", code) and ("postal" in t or "commune" in t):
        return code[:3] if code.startswith("97") else code[:2]
    if "partement" in t and re.fullmatch(r"\d{2,3}|2[AB]", code):
        return code[-2:] if len(code) == 3 and code.startswith("0") else code
    cites = set(re.findall(r"\((\d{2}|2[AB]|97\d)\)", objet or ""))   # « … Toulouse Centre (31) »
    if len(cites) == 1:
        return cites.pop()
    return defaut


def main() -> None:
    debut = date.today() + timedelta(days=60)
    fin = date.today() + timedelta(days=365)
    con = duckdb.connect()
    con.execute("INSTALL httpfs; LOAD httpfs;")
    cpv_sql = " OR ".join(f"codeCPV LIKE '{p}%'" for ps in CPV.values() for p in ps)
    rec_sql = " OR ".join(f"lower(objet) LIKE '%{m}%'" for m in RECURRENT)
    rows = con.execute(f"""
        SELECT DISTINCT ON (uid)
               codeCPV, acheteur_nom, acheteur_departement_code, objet, montant,
               dureeMois::INT AS duree, dateNotification,
               dateNotification + (dureeMois::INT * 30) AS fin_estimee, offresRecues,
               lieuExecution_code, lieuExecution_typeCode,
               id, acheteur_id, acheteur_commune_nom
        FROM read_parquet('{URL}')
        WHERE donneesActuelles
          AND dureeMois BETWEEN 12 AND 96
          AND dateNotification IS NOT NULL
          AND acheteur_departement_code IS NOT NULL
          AND montant BETWEEN 1000 AND 5000000
          AND ({cpv_sql})
          AND ({rec_sql} OR lower(nature) LIKE 'accord%' OR codeCPV LIKE '507%' OR codeCPV LIKE '50232%')
          AND dateNotification + (dureeMois::INT * 30) BETWEEN DATE '{debut}' AND DATE '{fin}'
    """).fetchall()
    out = []
    for cpv, ach, dep, objet, montant, duree, notif, fin_e, offres, lieu, lieu_type, ref, siret, ville in rows:
        metier = next((m for m, ps in CPV.items() if any(cpv.startswith(p) for p in ps)), None)
        if not metier or any(x in (objet or "").lower() for x in EXCLUS.get(metier, ())):
            continue
        out.append({
            "metier": metier, "dep": departement(lieu, lieu_type, dep, objet), "acheteur": ach, "objet": " ".join((objet or "").split()),
            "montant": round(montant), "duree_mois": duree, "notifie_le": str(notif),
            "fin_estimee": str(fin_e), "offres_recues": offres,
            "reference": ref, "acheteur_siret": siret, "ville": ville,
        })
    # Un même marché est souvent déclaré une fois par lot ou par titulaire : on regroupe.
    vus: dict[tuple, dict] = {}
    for r in out:
        # Clé tolérante : mêmes mots, sans casse, ponctuation ni numéro de lot.
        mots = re.sub(r"\blot\s*n?°?\s*\d+\b", " ", r["objet"].lower())
        mots = " ".join(re.findall(r"[a-zà-ÿ]{3,}", mots))[:120]
        cle = (r["metier"], r["dep"], (r["acheteur_siret"] or r["acheteur"])[:9], mots)
        if cle in vus:
            g = vus[cle]
            g["lots"] += 1
            g["montant"] += r["montant"]
            g["fin_estimee"] = min(g["fin_estimee"], r["fin_estimee"])
            if r["offres_recues"]:
                g["offres_recues"] = max(g["offres_recues"] or 0, r["offres_recues"])
        else:
            vus[cle] = {**r, "lots": 1}
    out = list(vus.values())
    out.sort(key=lambda r: (r["metier"], r["dep"], r["fin_estimee"]))
    dest = Path(__file__).parent / "out" / "echeances.json"
    dest.parent.mkdir(exist_ok=True)
    dest.write_text(json.dumps(out, ensure_ascii=False, indent=1))
    par = {m: sum(r["metier"] == m for r in out) for m in CPV}
    print(f"{len(out)} contrats à échéance ({par}) -> {dest}")


if __name__ == "__main__":
    main()
