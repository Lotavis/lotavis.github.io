"""État administratif des acheteurs des contrats à renouveler (API publique recherche-entreprises, gratuite).

Contrôle n° 12 (22/12/2026) : 26 SIRET d'acheteurs sur 454 étaient fermés ; le lien « adresse officielle »
menait à une entreprise cessée (HLM l'Avesnoise, cessée le 19/11/2024). On garde, pour chaque SIRET :
[état de l'unité légale (A/C), état de l'établissement (A/F), date de cessation ou de fermeture, vérifié le].
Un SIRET vérifié il y a moins de 30 jours n'est pas redemandé.
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request
from datetime import date, timedelta
from pathlib import Path

ICI = Path(__file__).parent
SORTIE = ICI / "etat_siret.json"
API = "https://recherche-entreprises.api.gouv.fr/search?q={}"


def etat(siret: str) -> list | None:
    req = urllib.request.Request(API.format(siret), headers={"User-Agent": "Mozilla/5.0 (verification de liens)"})
    for essai in range(3):
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                res = json.load(r).get("results") or []
            break
        except Exception:
            time.sleep(2 + 3 * essai)
    else:
        return None
    for u in res:
        if u.get("siren") != siret[:9]:
            continue
        etab = next((e for e in u.get("matching_etablissements") or [] if e.get("siret") == siret), None)
        e_etab = etab.get("etat_administratif") if etab else None
        fermeture = u.get("date_fermeture") if u.get("etat_administratif") == "C" else (etab or {}).get("date_fermeture")
        return [u.get("etat_administratif"), e_etab, fermeture, date.today().isoformat()]
    return None


def main() -> None:
    contrats = json.loads((ICI / "out" / "echeances.json").read_text())
    connus = json.loads(SORTIE.read_text()) if SORTIE.exists() else {}
    limite = (date.today() - timedelta(days=30)).isoformat()
    sirets = sorted({c["acheteur_siret"] for c in contrats if len(c.get("acheteur_siret") or "") == 14})
    demandes = 0
    for s in sirets:
        if s in connus and (connus[s][3] or "") >= limite:
            continue
        e = etat(s)
        demandes += 1
        if e:
            connus[s] = e
        time.sleep(0.25)          # l'API accepte 7 appels par seconde : on reste loin dessous
    SORTIE.write_text(json.dumps(connus, ensure_ascii=False, indent=0, sort_keys=True))
    fermes = [s for s in sirets if s in connus and (connus[s][0] == "C" or connus[s][1] == "F")]
    print(f"{len(sirets)} SIRET, {demandes} demandés, {len(fermes)} fermés, "
          f"{len([s for s in sirets if s not in connus])} sans réponse -> {SORTIE}", file=sys.stderr)


if __name__ == "__main__":
    main()
