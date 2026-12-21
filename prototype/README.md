# Lotavis — prototype (une seule chaîne)

1. `python3 fetch.py electricite 7` (ou `cvc`) → `out/electricite-<date>.json` (avis BOAMP + détail `donnees`)
2. `python3 score.py out/electricite-<date>.json` → `out/…-top.md` (classement 0–100)
3. `python3 alerte.py profils/<client>.json out/electricite-<date>.json` → alerte du client (🟢 ≥ 70, 🟠 ≥ 45, 🔴 sinon)
4. `python3 site_gen.py out/electricite-<date>.json out/cvc-<date>.json` → `site/` (index + une page par département)

`score.analyse()` est la seule logique de notation ; alerte.py et site_gen.py l'appellent.
Anciennes versions (doublons de la période à deux sessions) : `_archive/`, non utilisées.
