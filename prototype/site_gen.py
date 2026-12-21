#!/usr/bin/env python3
"""Lotavis — génère la maquette statique du site public (une page par département).

Usage : python3 site_gen.py out/electricite-<date>.json out/cvc-<date>.json …
Sortie : prototype/site/ (index.html + <métier>-<dep>.html)
"""
from __future__ import annotations

import html
import json
import sys
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

from score import METIERS, analyse, metier_of

CSS = """
:root{--ink:#1d2433;--muted:#5b6477;--line:#e3e6ec;--bg:#fafaf7;--accent:#c98a12}
*{box-sizing:border-box}body{margin:0;font:16px/1.55 system-ui,-apple-system,Segoe UI,sans-serif;color:var(--ink);background:var(--bg)}
header,main,footer{max-width:860px;margin:0 auto;padding:24px 20px}
header{border-bottom:1px solid var(--line)}a{color:inherit}
.brand{font-weight:700;font-size:22px;text-decoration:none}.brand span{color:var(--accent)}
h1{font-size:28px;line-height:1.2;margin:24px 0 8px}.lead{color:var(--muted);margin:0 0 24px}
.ao{border:1px solid var(--line);background:#fff;border-radius:10px;padding:16px 18px;margin:12px 0}
.ao h2{font-size:17px;margin:0 0 6px}.meta{color:var(--muted);font-size:14px}
.tag{display:inline-block;font-size:13px;padding:2px 8px;border-radius:99px;background:#f3efe4;margin:6px 6px 0 0}
.cta{background:var(--ink);color:#fff;border-radius:10px;padding:18px 20px;margin:28px 0}
.cta a{color:#fff;font-weight:700}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:8px}
.grid a{display:block;border:1px solid var(--line);background:#fff;border-radius:8px;padding:10px;text-decoration:none}
footer{color:var(--muted);font-size:13px;border-top:1px solid var(--line)}
"""


def page(title: str, desc: str, body: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title><meta name="description" content="{html.escape(desc)}">
<style>{CSS}</style></head><body>
<header><a class="brand" href="index.html">Lotavis<span>.</span></a></header>
<main>{body}</main>
<footer>Maquette — données publiques BOAMP (DILA), mises à jour le {date.today():%d/%m/%Y}.
Lotavis n'est pas affilié à l'administration. Projet en test : aucune offre commerciale pour l'instant.</footer>
</body></html>"""


def card(ao: dict) -> str:
    lim = ao.get("datelimitereponse")
    lim_txt = datetime.fromisoformat(lim[:10]).strftime("%d/%m/%Y") if lim else "voir l'avis"
    lots = "".join(f'<span class="tag">{html.escape(l)}</span>' for l in ao["lots_elec"][:3])
    return f"""<article class="ao"><h2>{html.escape(ao['objet'][:140])}</h2>
<div class="meta">{html.escape(ao.get('nomacheteur') or '')} · date limite : {lim_txt} ·
<a href="{html.escape(ao.get('url_avis', ''))}" rel="nofollow">avis officiel</a></div>{lots}</article>"""


CIBLE = {"electricite": "Électricien", "cvc": "Chauffagiste ou plombier"}


def main() -> None:
    """Un ou plusieurs fichiers out/<métier>-<date>.json → pages <métier>-<dép>.html + index."""
    out = Path(__file__).parent / "site"
    out.mkdir(exist_ok=True)
    for old in out.glob("*.html"):  # pages de l'ancien passage (départements disparus)
        old.unlink()
    sections, total = [], 0
    for src in sys.argv[1:]:
        metier = metier_of(src)
        label = METIERS[metier]["label"]
        aos = json.loads(Path(src).read_text())
        if aos and "note" not in aos[0]:  # avis bruts de fetch.py → on les note
            aos = analyse(aos, metier=metier)
        aos = [a for a in aos if a["lots_elec"]]
        total += len(aos)
        by_dep: dict[str, list] = defaultdict(list)
        for a in aos:
            for d in a.get("code_departement") or []:
                by_dep[d.zfill(2)].append(a)
        cta = (f'<div class="cta">{CIBLE.get(metier, "Artisan")} ? Recevez chaque matin <strong>seulement</strong> '
               'les marchés faits pour votre entreprise, triés et résumés. <a href="#">Essai gratuit (bientôt)</a></div>')
        for dep, items in by_dep.items():
            items.sort(key=lambda a: a.get("datelimitereponse") or "9999")
            body = (f"<h1>Appels d'offres {label} — département {dep}</h1>"
                    f"<p class=\"lead\">{len(items)} marché(s) public(s) ouvert(s) avec un lot {label}.</p>"
                    + "".join(card(a) for a in items) + cta)
            (out / f"{metier}-{dep}.html").write_text(page(
                f"Appels d'offres {label} {dep} — marchés publics ouverts | Lotavis",
                f"Les marchés publics ({label}) ouverts dans le département {dep}, mis à jour chaque jour.",
                body))
        links = "".join(f'<a href="{metier}-{d}.html">Dép. {d} · {len(v)}</a>'
                        for d, v in sorted(by_dep.items()))
        sections.append(f"<h2>{label.capitalize()} — {len(aos)} marchés</h2><div class=\"grid\">{links}</div>")
        print(f"{metier} : {len(by_dep)} pages département")
    (out / "index.html").write_text(page(
        "Lotavis — les marchés publics faits pour les artisans",
        "Appels d'offres publics du bâtiment par métier et par département, triés pour les petites entreprises.",
        f"<h1>Les marchés publics faits pour votre entreprise</h1>"
        f"<p class=\"lead\">{total} appels d'offres ouverts cette semaine, triés par métier.</p>"
        + "".join(sections)))
    print(f"index -> {out}")


if __name__ == "__main__":
    main()
