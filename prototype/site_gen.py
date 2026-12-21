#!/usr/bin/env python3
"""Lotavis — génère le site public statique.

Deux familles de pages :
- « contrats qui se terminent bientôt » (out/echeances.json, produit par echeances.py) :
  fin-<métier>.html (liste des départements) et fin-<métier>-<dép>.html ;
- appels d'offres ouverts (out/<métier>-<date>.json, produits par fetch.py) :
  ouverts-<métier>.html et <métier>-<dép>.html.

Usage : python3 site_gen.py out/electricite-<date>.json out/cvc-<date>.json …
Sortie : prototype/site/
"""
from __future__ import annotations

import html
import json
import sys
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

from score import METIERS, analyse, metier_of

BASE = "https://lotavis.github.io"
GOOGLE_VERIF = "google59358c8720fda28c.html"

# Métiers des pages « contrats qui se terminent » (plus large que les appels d'offres ouverts).
LABELS_FIN = {**{k: v["label"] for k, v in METIERS.items()},
              "couverture": "couverture, étanchéité", "peinture": "peinture", "menuiserie": "menuiserie"}
COURT = {"electricite": "Électricité", "cvc": "Chauffage, plomberie", "couverture": "Couverture",
         "peinture": "Peinture", "menuiserie": "Menuiserie"}
CIBLE = {"electricite": "Électricien", "cvc": "Chauffagiste ou plombier"}

DEPS = {
    "01": "Ain", "02": "Aisne", "03": "Allier", "04": "Alpes-de-Haute-Provence", "05": "Hautes-Alpes",
    "06": "Alpes-Maritimes", "07": "Ardèche", "08": "Ardennes", "09": "Ariège", "10": "Aube", "11": "Aude",
    "12": "Aveyron", "13": "Bouches-du-Rhône", "14": "Calvados", "15": "Cantal", "16": "Charente",
    "17": "Charente-Maritime", "18": "Cher", "19": "Corrèze", "2A": "Corse-du-Sud", "2B": "Haute-Corse",
    "20": "Corse", "21": "Côte-d'Or", "22": "Côtes-d'Armor", "23": "Creuse", "24": "Dordogne", "25": "Doubs",
    "26": "Drôme", "27": "Eure", "28": "Eure-et-Loir", "29": "Finistère", "30": "Gard", "31": "Haute-Garonne",
    "32": "Gers", "33": "Gironde", "34": "Hérault", "35": "Ille-et-Vilaine", "36": "Indre",
    "37": "Indre-et-Loire", "38": "Isère", "39": "Jura", "40": "Landes", "41": "Loir-et-Cher", "42": "Loire",
    "43": "Haute-Loire", "44": "Loire-Atlantique", "45": "Loiret", "46": "Lot", "47": "Lot-et-Garonne",
    "48": "Lozère", "49": "Maine-et-Loire", "50": "Manche", "51": "Marne", "52": "Haute-Marne",
    "53": "Mayenne", "54": "Meurthe-et-Moselle", "55": "Meuse", "56": "Morbihan", "57": "Moselle",
    "58": "Nièvre", "59": "Nord", "60": "Oise", "61": "Orne", "62": "Pas-de-Calais", "63": "Puy-de-Dôme",
    "64": "Pyrénées-Atlantiques", "65": "Hautes-Pyrénées", "66": "Pyrénées-Orientales", "67": "Bas-Rhin",
    "68": "Haut-Rhin", "69": "Rhône", "70": "Haute-Saône", "71": "Saône-et-Loire", "72": "Sarthe",
    "73": "Savoie", "74": "Haute-Savoie", "75": "Paris", "76": "Seine-Maritime", "77": "Seine-et-Marne",
    "78": "Yvelines", "79": "Deux-Sèvres", "80": "Somme", "81": "Tarn", "82": "Tarn-et-Garonne", "83": "Var",
    "84": "Vaucluse", "85": "Vendée", "86": "Vienne", "87": "Haute-Vienne", "88": "Vosges", "89": "Yonne",
    "90": "Territoire de Belfort", "91": "Essonne", "92": "Hauts-de-Seine", "93": "Seine-Saint-Denis",
    "94": "Val-de-Marne", "95": "Val-d'Oise", "971": "Guadeloupe", "972": "Martinique", "973": "Guyane",
    "974": "La Réunion", "976": "Mayotte",
}

CSS = """
:root{--ink:#1d2433;--muted:#5b6477;--line:#e3e6ec;--bg:#fafaf7;--accent:#c98a12;--soft:#f3efe4}
*{box-sizing:border-box}
body{margin:0;font:17px/1.55 system-ui,-apple-system,Segoe UI,sans-serif;color:var(--ink);background:var(--bg);
overflow-wrap:anywhere}
header,main,footer{max-width:820px;margin:0 auto;padding:20px}
header{border-bottom:1px solid var(--line)}a{color:inherit}
.brand{font-weight:700;font-size:22px;text-decoration:none}.brand span{color:var(--accent)}
.fil{font-size:14px;color:var(--muted);margin:0 0 4px}
h1{font-size:28px;line-height:1.2;margin:20px 0 10px}
h2{font-size:20px;margin:32px 0 12px}
.lead{color:var(--muted);margin:0 0 20px;font-size:18px}
.aide{background:var(--soft);border-radius:10px;padding:14px 16px;margin:0 0 20px;font-size:16px}
.c{border:1px solid var(--line);background:#fff;border-radius:12px;padding:16px;margin:14px 0}
.c .qui{font-weight:700;font-size:18px;line-height:1.3;margin:0 0 4px}
.c .quoi{color:var(--muted);margin:0 0 12px;font-size:16px}
.faits{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin:0}
.faits div{background:var(--bg);border-radius:8px;padding:8px 10px}
.faits dt{font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.04em}
.faits dd{margin:0;font-weight:700;font-size:17px}
.tag{display:inline-block;font-size:14px;padding:3px 10px;border-radius:99px;background:var(--soft);margin:10px 6px 0 0}
.tag.fort{background:#fde9b8;font-weight:700}
.c a.lien{display:inline-block;margin-top:10px;font-size:15px}
.cta{background:var(--ink);color:#fff;border-radius:12px;padding:18px 20px;margin:28px 0}.cta a{color:#fff;font-weight:700}
.metiers{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:12px}
.metiers a{display:block;border:1px solid var(--line);background:#fff;border-radius:12px;padding:16px;text-decoration:none}
.metiers b{display:block;font-size:19px}.metiers span{color:var(--muted);font-size:15px}
.deps{list-style:none;padding:0;margin:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:8px}
.deps a{display:flex;justify-content:space-between;gap:10px;border:1px solid var(--line);background:#fff;
border-radius:8px;padding:10px 12px;text-decoration:none}
.deps em{font-style:normal;color:var(--muted);white-space:nowrap}
.note{color:var(--muted);font-size:14px}
footer{color:var(--muted);font-size:13px;border-top:1px solid var(--line);margin-top:30px}
@media(max-width:520px){h1{font-size:24px}.faits{grid-template-columns:1fr 1fr}}
"""


GUIDE = """<p class="fil"><a href="index.html">Accueil</a></p>
<h1>Comment se faire connaître d'un acheteur public avant l'appel d'offres</h1>
<p class="lead">Un contrat se termine bientôt près de chez vous ? Voici quoi faire, en 5 étapes simples.</p>

<h2>1. Trouvez la bonne personne</h2>
<p>Dans une mairie ou un établissement public, deux services comptent : le <strong>service technique</strong>
(il connaît le besoin) et le <strong>service des marchés</strong> ou « commande publique » (il lance la procédure).
Leurs coordonnées sont sur le site de l'acheteur. Dans une petite commune, écrivez au secrétariat de mairie.</p>

<h2>2. Présentez-vous en une page</h2>
<p>Envoyez un message court avec : votre métier, votre zone d'intervention, deux ou trois chantiers comparables,
vos qualifications (Qualibat, Qualifelec, RGE…) et votre attestation d'assurance. Dites simplement que vous
souhaitez être informé des prochaines consultations dans votre métier.</p>

<h2>3. Pensez aux petits marchés</h2>
<p>En dessous d'un certain montant, fixé par la loi, un acheteur public peut choisir une entreprise sans publier
d'annonce. Il consulte alors les entreprises qu'il connaît déjà. Être connu de lui, c'est avoir une chance d'être
appelé. Les montants en vigueur sont sur
<a href="https://entreprendre.service-public.gouv.fr/" rel="nofollow">le site officiel Entreprendre.Service-Public</a>.</p>

<h2>4. Surveillez la sortie de l'annonce</h2>
<p>Pour les marchés plus importants, l'acheteur publie une annonce sur son « profil d'acheteur » (sa plateforme
de marchés) et souvent au BOAMP. Demandez-lui quelle plateforme il utilise et créez-y une alerte gratuite.
Les contrats listés sur Lotavis vous disent <em>quand</em> regarder.</p>

<h2>5. Restez dans les règles</h2>
<p>Un acheteur public doit traiter toutes les entreprises de la même façon. Vous pouvez vous présenter et poser
des questions générales. Vous ne pouvez pas demander d'information réservée ni d'avantage. Si une consultation
est déjà lancée, posez vos questions par la plateforme, comme tout le monde.</p>

<p class="aide"><strong>À savoir :</strong> la date de fin affichée sur Lotavis est une estimation. Un contrat
peut être prolongé, ou ne pas être relancé. Un simple appel à l'acheteur permet de le vérifier.</p>
<p class="note">Cette page donne une information générale. Elle ne remplace pas un conseil juridique.</p>"""


def page(title: str, desc: str, body: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title><meta name="description" content="{html.escape(desc)}">
<style>{CSS}</style></head><body>
<header><a class="brand" href="index.html">Lotavis<span>.</span></a></header>
<main>{body}</main>
<footer>Site en test, gratuit. Données publiques : BOAMP (DILA) et données essentielles de la commande publique
(data.gouv.fr, Licence Ouverte 2.0), mises à jour le {date.today():%d/%m/%Y}.
Lotavis n'est pas affilié à l'administration.</footer>
</body></html>"""


def dep_nom(dep: str) -> str:
    return f"{DEPS[dep]} ({dep})" if dep in DEPS else f"Département {dep}"


def propre(texte: str, maxi: int = 150) -> str:
    """Rend un intitulé administratif lisible : plus de MAJUSCULES ni de tirets bas, coupé au mot."""
    t = " ".join((texte or "").replace("_", " ").split())
    lettres = [c for c in t if c.isalpha()]
    if lettres and sum(c.isupper() for c in lettres) / len(lettres) > 0.6:
        t = t.capitalize()
    elif t:
        t = t[0].upper() + t[1:]
    if len(t) > maxi:
        t = t[:maxi].rsplit(" ", 1)[0].rstrip(" ,;:-–") + "…"
    return t


def euro(n: int) -> str:
    return f"{n:,}".replace(",", " ") + " €"


def espace(n: int) -> str:
    """2267 → « 2 267 »."""
    return f"{n:,}".replace(",", " ")


def pluriel(n: int, mot: str) -> str:
    return f"{n} {mot}{'s' if n > 1 else ''}"


def card_fin(c: dict) -> str:
    fin = datetime.fromisoformat(c["fin_estimee"]).strftime("%m/%Y")
    offres = c.get("offres_recues")
    tags = ""
    if offres == 1:
        tags += '<span class="tag fort">1 seule entreprise avait répondu</span>'
    elif offres:
        tags += f'<span class="tag">{offres} entreprises avaient répondu</span>'
    if c.get("lots", 1) > 1:
        tags += f'<span class="tag">{c["lots"]} lots</span>'
    return f"""<article class="c"><p class="qui">{html.escape(propre(c['acheteur'], 90))}</p>
<p class="quoi">{html.escape(propre(c['objet']))}</p>
<dl class="faits"><div><dt>Fin prévue</dt><dd>{fin}</dd></div>
<div><dt>Montant</dt><dd>{euro(c['montant'])}</dd></div>
<div><dt>Durée</dt><dd>{c['duree_mois']} mois</dd></div></dl>{tags}</article>"""


def card_ouvert(ao: dict) -> str:
    lim = ao.get("datelimitereponse")
    lim_txt = datetime.fromisoformat(lim[:10]).strftime("%d/%m/%Y") if lim else "voir l'avis"
    lots = "".join(f'<span class="tag">{html.escape(propre(l, 70))}</span>' for l in ao["lots_elec"][:3])
    return f"""<article class="c"><p class="qui">{html.escape(propre(ao.get('nomacheteur') or '', 90))}</p>
<p class="quoi">{html.escape(propre(ao['objet']))}</p>
<dl class="faits"><div><dt>Répondre avant le</dt><dd>{lim_txt}</dd></div></dl>{lots}
<a class="lien" href="{html.escape(ao.get('url_avis', ''))}" rel="nofollow">Voir l'avis officiel</a></article>"""


def liste_deps(prefixe: str, comptes: dict[str, int], mot: str) -> str:
    items = "".join(f'<li><a href="{prefixe}-{d}.html"><span>{html.escape(dep_nom(d))}</span>'
                    f'<em>{pluriel(n, mot)}</em></a></li>'
                    for d, n in sorted(comptes.items(), key=lambda x: dep_nom(x[0])))
    return f'<ul class="deps">{items}</ul>'


def pages_fin(out: Path) -> tuple[str, int]:
    """out/echeances.json → pages fin-<métier>.html et fin-<métier>-<dép>.html. Renvoie (cartes d'accueil, total)."""
    src = Path(__file__).parent / "out" / "echeances.json"
    if not src.exists():
        return "", 0
    rows = json.loads(src.read_text())
    groups: dict[tuple[str, str], list] = defaultdict(list)
    for r in rows:
        groups[(r["metier"], r["dep"])].append(r)
    cartes = []
    for metier, label in LABELS_FIN.items():
        comptes = {d: len(v) for (m, d), v in groups.items() if m == metier}
        if not comptes:
            continue
        total = sum(comptes.values())
        for dep in comptes:
            items = sorted(groups[(metier, dep)], key=lambda r: r["fin_estimee"])
            ouverts = (f'<p><a href="{metier}-{dep}.html">Voir aussi les appels d\'offres ouverts aujourd\'hui</a></p>'
                       if (out / f"{metier}-{dep}.html").exists() else "")
            body = (f'<p class="fil"><a href="index.html">Accueil</a> › <a href="fin-{metier}.html">{COURT[metier]}</a></p>'
                    f"<h1>{COURT[metier]} : contrats publics qui se terminent bientôt — {html.escape(dep_nom(dep))}</h1>"
                    f'<p class="lead">{pluriel(len(items), "contrat")} d\'entretien ou de maintenance '
                    f'{"arrivent" if len(items) > 1 else "arrive"} à terme dans les 12 mois.</p>'
                    '<p class="aide"><strong>Pourquoi c\'est utile :</strong> quand un contrat se termine, '
                    "l'acheteur relance un appel d'offres. Contactez-le maintenant pour vous faire connaître, "
                    "avant que tout le monde ne voie l'annonce. "
                    '<a href="guide.html">Comment faire, en 5 étapes</a></p>'
                    + "".join(card_fin(c) for c in items) + ouverts
                    + '<p class="note">La date de fin est une estimation (date de signature + durée déclarée par '
                      "l'acheteur). Un contrat peut être prolongé ou ne pas être relancé.</p>")
            (out / f"fin-{metier}-{dep}.html").write_text(page(
                f"{COURT[metier]} : contrats publics à renouveler, {dep_nom(dep)} | Lotavis",
                f"Les contrats publics ({label}) qui arrivent à échéance en {dep_nom(dep)} : "
                "acheteur, montant, durée, nombre d'entreprises qui avaient répondu.",
                body))
        (out / f"fin-{metier}.html").write_text(page(
            f"{COURT[metier]} : contrats publics qui se terminent bientôt, par département | Lotavis",
            f"{total} contrats publics ({label}) arrivent à échéance dans les 12 mois. Choisissez votre département.",
            f'<p class="fil"><a href="index.html">Accueil</a></p>'
            f"<h1>{COURT[metier]} : contrats publics qui se terminent bientôt</h1>"
            f'<p class="lead">{pluriel(total, "contrat")} dans les 12 mois. Choisissez votre département.</p>'
            + liste_deps(f"fin-{metier}", comptes, "contrat")))
        cartes.append(f'<a href="fin-{metier}.html"><b>{COURT[metier]}</b>'
                      f'<span>{pluriel(total, "contrat")} · {pluriel(len(comptes), "département")}</span></a>')
        print(f"fin-{metier} : {len(comptes)} pages département")
    return "".join(cartes), len(rows)


def pages_ouverts(out: Path, sources: list[str]) -> tuple[str, int]:
    """out/<métier>-<date>.json → pages ouverts-<métier>.html et <métier>-<dép>.html."""
    cartes, total = [], 0
    for src in sources:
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
        for dep, items in by_dep.items():
            items.sort(key=lambda a: a.get("datelimitereponse") or "9999")
            body = (f'<p class="fil"><a href="index.html">Accueil</a> › '
                    f'<a href="ouverts-{metier}.html">{COURT[metier]}</a></p>'
                    f"<h1>{COURT[metier]} : appels d'offres ouverts — {html.escape(dep_nom(dep))}</h1>"
                    f'<p class="lead">{pluriel(len(items), "marché")} public{"s" if len(items) > 1 else ""} '
                    f'auquel une entreprise de {label} peut répondre aujourd\'hui.</p>'
                    + "".join(card_ouvert(a) for a in items))
            (out / f"{metier}-{dep}.html").write_text(page(
                f"Appels d'offres {label}, {dep_nom(dep)} — marchés publics ouverts | Lotavis",
                f"Les marchés publics ({label}) ouverts en {dep_nom(dep)}, mis à jour chaque jour.",
                body))
        comptes = {d: len(v) for d, v in by_dep.items()}
        (out / f"ouverts-{metier}.html").write_text(page(
            f"{COURT[metier]} : appels d'offres ouverts par département | Lotavis",
            f"{len(aos)} marchés publics ({label}) ouverts cette semaine. Choisissez votre département.",
            f'<p class="fil"><a href="index.html">Accueil</a></p>'
            f"<h1>{COURT[metier]} : appels d'offres ouverts</h1>"
            f'<p class="lead">{pluriel(len(aos), "marché")} cette semaine. Choisissez votre département.</p>'
            + liste_deps(metier, comptes, "marché")))
        cartes.append(f'<a href="ouverts-{metier}.html"><b>{COURT[metier]}</b>'
                      f'<span>{pluriel(len(aos), "marché")} ouvert{"s" if len(aos) > 1 else ""}</span></a>')
        print(f"{metier} : {len(by_dep)} pages département")
    return "".join(cartes), total


def main() -> None:
    out = Path(__file__).parent / "site"
    out.mkdir(exist_ok=True)
    for old in out.glob("*.html"):  # pages de l'ancien passage (départements disparus)
        old.unlink()
    cartes_ouverts, n_ouverts = pages_ouverts(out, sys.argv[1:])  # avant pages_fin : liens croisés
    cartes_fin, n_fin = pages_fin(out)
    body = ("<h1>Artisans du bâtiment : sachez quel contrat public va se libérer près de chez vous</h1>"
            '<p class="lead">Les mairies, écoles et hôpitaux relancent leurs contrats d\'entretien à date fixe. '
            "Lotavis vous montre lesquels se terminent bientôt, pour vous préparer avant l'appel d'offres.</p>")
    if n_fin:
        body += (f"<h2>Contrats qui se terminent dans les 12 mois ({espace(n_fin)})</h2>"
                 f'<p class="note">Choisissez votre métier.</p><div class="metiers">{cartes_fin}</div>')
    if n_ouverts:
        body += (f"<h2>Appels d'offres ouverts aujourd'hui ({n_ouverts})</h2>"
                 f'<div class="metiers">{cartes_ouverts}</div>')
    body += ('<h2>Par où commencer ?</h2><div class="metiers"><a href="guide.html"><b>Le guide en 5 étapes</b>'
             "<span>Comment se faire connaître d'un acheteur public avant l'appel d'offres</span></a></div>")
    (out / "guide.html").write_text(page(
        "Se faire connaître d'un acheteur public avant l'appel d'offres : le guide | Lotavis",
        "Artisans : 5 étapes simples pour vous présenter à une mairie ou un établissement public "
        "avant que son contrat d'entretien ne soit relancé.",
        GUIDE))
    body += ('<p class="aide" style="margin-top:28px"><strong>Gratuit, sans inscription.</strong> '
             "Toutes les informations viennent de données publiques officielles, mises à jour chaque jour.</p>")
    (out / "index.html").write_text(page(
        "Lotavis — les contrats publics qui vont se libérer, pour les artisans",
        "Contrats publics d'entretien et de maintenance qui se terminent bientôt, par métier et par département. "
        "Gratuit, données officielles.",
        body))
    # Plan du site pour les moteurs de recherche.
    urls = "".join(f"<url><loc>{BASE}/{'' if f.name == 'index.html' else f.name}</loc>"
                   f"<lastmod>{date.today()}</lastmod></url>" for f in sorted(out.glob("*.html")))
    (out / "sitemap.xml").write_text(
        f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>')
    (out / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {BASE}/sitemap.xml\n")
    # Fichier de vérification Google Search Console (donné par Hugo, pas un secret) : après le plan du site.
    (out / GOOGLE_VERIF).write_text(f"google-site-verification: {GOOGLE_VERIF}")
    print(f"index -> {out}")


if __name__ == "__main__":
    main()
