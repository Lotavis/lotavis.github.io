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
<footer>Maquette — données publiques : BOAMP (DILA) et données essentielles de la commande publique (data.gouv.fr, Licence Ouverte 2.0), mises à jour le {date.today():%d/%m/%Y}.
Lotavis n'est pas affilié à l'administration. Projet en test : aucune offre commerciale pour l'instant.</footer>
</body></html>"""


def card(ao: dict) -> str:
    lim = ao.get("datelimitereponse")
    lim_txt = datetime.fromisoformat(lim[:10]).strftime("%d/%m/%Y") if lim else "voir l'avis"
    lots = "".join(f'<span class="tag">{html.escape(l)}</span>' for l in ao["lots_elec"][:3])
    return f"""<article class="ao"><h2>{html.escape(ao['objet'][:140])}</h2>
<div class="meta">{html.escape(ao.get('nomacheteur') or '')} · date limite : {lim_txt} ·
<a href="{html.escape(ao.get('url_avis', ''))}" rel="nofollow">avis officiel</a></div>{lots}</article>"""


def euro(n: int) -> str:
    return f"{n:,}".replace(",", " ") + " €"


def card_fin(c: dict) -> str:
    fin = datetime.fromisoformat(c["fin_estimee"]).strftime("%m/%Y")
    offres = c.get("offres_recues")
    tag = ""
    if offres == 1:
        tag = '<span class="tag">1 seule offre reçue la dernière fois</span>'
    elif offres:
        tag = f'<span class="tag">{offres} offres reçues la dernière fois</span>'
    return f"""<article class="ao"><h2>{html.escape(c['objet'][:140])}</h2>
<div class="meta">{html.escape(c['acheteur'])} · fin estimée : {fin} · montant : {euro(c['montant'])} ·
durée : {c['duree_mois']} mois</div>{tag}</article>"""


def pages_fin(out: Path) -> tuple[str, int]:
    """out/echeances.json (echeances.py) → pages fin-<métier>-<dép>.html. Renvoie (section d'index, total)."""
    src = Path(__file__).parent / "out" / "echeances.json"
    if not src.exists():
        return "", 0
    rows = json.loads(src.read_text())
    groups: dict[tuple[str, str], list] = defaultdict(list)
    for r in rows:
        groups[(r["metier"], r["dep"])].append(r)
    html_sections = []
    for metier, label in LABELS_FIN.items():
        deps = sorted(d for (m, d) in groups if m == metier)
        if not deps:
            continue
        for dep in deps:
            items = sorted(groups[(metier, dep)], key=lambda r: r["fin_estimee"])
            ouverts = out / f"{metier}-{dep}.html"
            lien = (f'<p><a href="{metier}-{dep}.html">Voir aussi les appels d\'offres {label} ouverts '
                    f'dans le {dep}</a></p>') if ouverts.exists() else ""
            body = (f"<h1>Contrats {label} qui se terminent bientôt — département {dep}</h1>"
                    f"<p class=\"lead\">{len(items)} contrat(s) public(s) d'entretien ou de maintenance arrivent "
                    "à leur terme dans les 12 mois. L'acheteur devra relancer un marché : "
                    "c'est le moment de se faire connaître.</p>"
                    + "".join(card_fin(c) for c in items) + lien
                    + "<p class=\"meta\">Date de fin estimée à partir de la date de notification et de la durée "
                      "déclarées par l'acheteur. Un contrat peut être prolongé ou ne pas être relancé.</p>")
            (out / f"fin-{metier}-{dep}.html").write_text(page(
                f"Contrats {label} à renouveler {dep} — marchés publics qui se terminent | Lotavis",
                f"Les contrats publics ({label}) qui arrivent à échéance dans le département {dep} : "
                "acheteur, montant, durée, nombre d'offres reçues.",
                body))
        links = "".join(f'<a href="fin-{metier}-{d}.html">Dép. {d} · {len(groups[(metier, d)])}</a>' for d in deps)
        n = sum(len(groups[(metier, d)]) for d in deps)
        html_sections.append(f"<h2>{label.capitalize()} — {n} contrats qui se terminent</h2>"
                             f"<div class=\"grid\">{links}</div>")
        print(f"fin-{metier} : {len(deps)} pages département")
    return "".join(html_sections), len(rows)


# Métiers des pages « contrats qui se terminent » (plus large que les appels d'offres ouverts).
LABELS_FIN = {**{k: v["label"] for k, v in METIERS.items()},
              "couverture": "couverture, étanchéité", "peinture": "peinture", "menuiserie": "menuiserie"}
BASE = "https://lotavis.github.io"
GOOGLE_VERIF = "google59358c8720fda28c.html"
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
    sec_fin, n_fin = pages_fin(out)
    (out / "index.html").write_text(page(
        "Lotavis — les marchés publics faits pour les artisans",
        "Appels d'offres publics du bâtiment par métier et par département, triés pour les petites entreprises.",
        f"<h1>Les marchés publics faits pour votre entreprise</h1>"
        f"<p class=\"lead\">{total} appels d'offres ouverts cette semaine, triés par métier.</p>"
        + "".join(sections)
        + (f"<h1>Les contrats qui vont être relancés</h1><p class=\"lead\">{n_fin} contrats d'entretien et de "
           "maintenance se terminent dans les 12 mois. Soyez prêt avant l'appel d'offres.</p>" + sec_fin
           if n_fin else "")))
    # Plan du site pour les moteurs de recherche.
    urls = "".join(f"<url><loc>{BASE}/{'' if f.name == 'index.html' else f.name}</loc>"
                   f"<lastmod>{date.today()}</lastmod></url>" for f in sorted(out.glob("*.html")))
    # Fichier de vérification Google Search Console (donné par Hugo, pas un secret) : après le plan du site.
    (out / GOOGLE_VERIF).write_text(f"google-site-verification: {GOOGLE_VERIF}")
    (out / "sitemap.xml").write_text(
        f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>')
    (out / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {BASE}/sitemap.xml\n")
    print(f"index -> {out}")


if __name__ == "__main__":
    main()
