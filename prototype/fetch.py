"""Lotavis — prototype : récupère les appels d'offres BOAMP ouverts pour un métier.

Usage : python3 fetch.py [mot-clé métier] [jours]
Exemple : python3 fetch.py electricite 7
Sortie : prototype/out/<métier>-<date>.json + .md
"""
import datetime as dt
import html
import json
import sys
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://boamp-datadila.opendatasoft.com/api/explore/v2.1/catalog/datasets/boamp/records"
FIELDS = "idweb,objet,nomacheteur,code_departement,dateparution,datelimitereponse,descripteur_libelle,type_marche,url_avis,donnees"


# Un métier peut couvrir plusieurs descripteurs BOAMP (ex. cvc = chauffage + plomberie + clim + ventilation).
SEARCH = {"cvc": ["chauffage", "plomberie", "climatisation", "ventilation"],
          "couverture": ["couverture", "étanchéité", "charpente"],
          "peinture": ["peinture"],
          "menuiserie": ["menuiserie"]}


def fetch(metier: str, days: int) -> list[dict]:
    since = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    terms = " OR ".join(f"search(descripteur_libelle,'{t}')" for t in SEARCH.get(metier, [metier]))
    where = f"dateparution>='{since}' AND nature='APPEL_OFFRE' AND ({terms})"
    out, offset = [], 0
    while True:
        q = urllib.parse.urlencode({
            "where": where, "select": FIELDS, "limit": 100, "offset": offset,
            "order_by": "datelimitereponse asc",
        })
        with urllib.request.urlopen(f"{API}?{q}", timeout=30) as r:
            data = json.load(r)
        batch = data.get("results", [])
        out += batch
        offset += len(batch)
        if not batch or offset >= data.get("total_count", 0):
            return out


def to_md(rows: list[dict], metier: str) -> str:
    today = dt.date.today().isoformat()
    lines = [f"# Lotavis — {metier} — {today}", "", f"{len(rows)} appels d'offres ouverts.", ""]
    for r in rows:
        deadline = (r.get("datelimitereponse") or "?")[:10]
        deps = ", ".join(r.get("code_departement") or []) or "?"
        lots = ", ".join(r.get("descripteur_libelle") or [])
        lines += [
            f"## {html.unescape(r.get('objet') or '')}",
            f"- Acheteur : {html.unescape(r.get('nomacheteur') or '?')}",
            f"- Départements : {deps} · Date limite : {deadline}",
            f"- Métiers : {lots}",
            f"- Lien : {r.get('url_avis')}",
            "",
        ]
    return "\n".join(lines)


if __name__ == "__main__":
    metier = sys.argv[1] if len(sys.argv) > 1 else "electricite"
    days = int(sys.argv[2]) if len(sys.argv) > 2 else 7
    rows = fetch(metier, days)
    outdir = Path(__file__).parent / "out"
    outdir.mkdir(exist_ok=True)
    stem = outdir / f"{metier}-{dt.date.today().isoformat()}"
    stem.with_suffix(".json").write_text(json.dumps(rows, ensure_ascii=False, indent=2))
    stem.with_suffix(".md").write_text(to_md(rows, metier))
    print(f"{len(rows)} avis -> {stem}.md")
