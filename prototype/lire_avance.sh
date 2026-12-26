#!/bin/sh
# Lecture d'avance : les contrats qui entreront sur le site dans les 45 prochains jours, avec leurs lignes « à relire ».
# Travaille dans une copie ; ni les données ni le site ne changent. Usage : sh lire_avance.sh DOSSIER_VIDE
set -e
[ -n "$1" ] && [ ! -e "$1" ] || { echo "donner un dossier qui n'existe pas encore"; exit 1; }
cp -R "$(dirname "$0")" "$1"; cd "$1"
cp out/echeances.json out/actuels.json
sed 's/timedelta(days=365)/timedelta(days=410)/' echeances.py > e.py
if cmp -s e.py echeances.py; then echo "fenêtre de 365 jours introuvable dans echeances.py"; exit 1; fi
mv e.py echeances.py
uv run -q --with duckdb python echeances.py > avance.log
grep "à relire" avance.log
python3 - <<'PY'
import json
lire = lambda f: json.load(open(f))
vus = {(c["acheteur_siret"], c["reference"], c["notifie_le"]) for c in lire("out/actuels.json")}
n = [c for c in lire("out/echeances.json") if (c["acheteur_siret"], c["reference"], c["notifie_le"]) not in vus]
json.dump(n, open("entrants.json", "w"), ensure_ascii=False, indent=1)
print(len(n), "contrats à venir -> entrants.json")
PY
