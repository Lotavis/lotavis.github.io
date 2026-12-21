#!/usr/bin/env python3
"""Lotavis — génère le site public statique.

Deux listes par métier et par département :
- « contrats à renouveler » (out/echeances.json, produit par echeances.py) → fin-<métier>-<dép>.html
- « appels d'offres ouverts » (out/<métier>-<date>.json, produits par fetch.py) → <métier>-<dép>.html
Pages métier : fin-<métier>.html et ouverts-<métier>.html. Plus : index, guide, a-propos, 404.

Usage : python3 site_gen.py out/electricite-<date>.json out/cvc-<date>.json …
Sortie : prototype/site/

Règles tirées de l'audit du 21/12/2026 (memoire/journal.md) :
- tous les compteurs viennent des fiches réellement affichées (une seule source de calcul) ;
- pas de préposition devant un nom de département (« en Ain » est faux) : on écrit « — Ain (01) » ;
- une page avec moins de MIN_INDEX fiches est en noindex et hors du plan du site ;
- le plan du site est écrit en dernier, à partir des fichiers produits.
"""
from __future__ import annotations

import html
import json
import re
import sys
import unicodedata
import urllib.parse
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

from score import analyse, metier_of

BASE = "https://lotavis.github.io"
GOOGLE_VERIF = "google59358c8720fda28c.html"
MIN_INDEX = 3           # en dessous : page utile au visiteur, mais pas proposée à Google
PETIT_MARCHE = 100_000  # « à taille d'artisan »

# Un seul nom par métier, partout.
COURT = {"electricite": "Électricité", "cvc": "Chauffage et plomberie", "couverture": "Couverture",
         "peinture": "Peinture", "menuiserie": "Menuiserie"}
ICONE = {"electricite": "⚡", "cvc": "🔥", "couverture": "🏠", "peinture": "🎨", "menuiserie": "🚪"}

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
    "974": "La Réunion", "975": "Saint-Pierre-et-Miquelon", "976": "Mayotte", "977": "Saint-Barthélemy",
    "978": "Saint-Martin", "986": "Wallis-et-Futuna", "987": "Polynésie française", "988": "Nouvelle-Calédonie",
}
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
        "novembre", "décembre"]

CSS = """
:root{--ink:#17202e;--muted:#556070;--line:#dfe3ea;--bg:#f8f8f5;--accent:#b4570a;--accent-ink:#fff;
--soft:#f2ecdf;--fort:#fde3ad;--card:#fff}
@media(prefers-color-scheme:dark){:root{--ink:#eef0f3;--muted:#a9b1bd;--line:#333a45;--bg:#14181d;
--accent:#f0a04b;--accent-ink:#17202e;--soft:#252b33;--fort:#5a4310;--card:#1c2128}}
*{box-sizing:border-box}
body{margin:0;font:17px/1.55 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:var(--ink);
background:var(--bg);overflow-wrap:anywhere}
a{color:inherit}
a:focus-visible,button:focus-visible,input:focus-visible,select:focus-visible{outline:3px solid var(--accent);outline-offset:2px}
.saut{position:absolute;left:-999px}.saut:focus{left:8px;top:8px;background:var(--card);padding:8px 12px;z-index:9}
header,main,footer{max-width:860px;margin:0 auto;padding:16px 20px}
header{display:flex;flex-wrap:wrap;align-items:center;gap:8px 22px;border-bottom:1px solid var(--line)}
.brand{font-weight:800;font-size:22px;text-decoration:none;letter-spacing:-.01em}.brand span{color:var(--accent)}
header nav{display:flex;flex-wrap:wrap;gap:4px 18px;font-size:16px}
header nav a{display:inline-block;padding:8px 0;text-decoration:none;border-bottom:2px solid transparent}
header nav a:hover{border-color:var(--accent)}
.fil ol{list-style:none;margin:0;padding:0;display:flex;flex-wrap:wrap;font-size:15px;color:var(--muted)}
.fil li{padding:6px 0}.fil li+li:before{content:"›";margin:0 8px}
h1{font-size:30px;line-height:1.18;margin:14px 0 10px;letter-spacing:-.01em}
h2{font-size:21px;margin:34px 0 6px}
h3{font-size:17px;margin:26px 0 4px;color:var(--muted)}h3:first-letter{text-transform:uppercase}
.lead{color:var(--muted);margin:0 0 18px;font-size:18px}
.sous{color:var(--muted);margin:0 0 14px;font-size:16px}
.aide{background:var(--soft);border-radius:12px;padding:14px 16px;margin:0 0 18px;font-size:16px}
.btn{display:inline-block;background:var(--accent);color:var(--accent-ink);font-weight:700;border:0;
border-radius:10px;padding:13px 20px;font-size:17px;text-decoration:none;cursor:pointer}
.choix{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px;margin:18px 0 8px;
display:grid;grid-template-columns:1fr 1fr auto;gap:10px;align-items:end}
.choix label{display:block;font-size:14px;color:var(--muted);margin-bottom:4px}
.choix select,.outil input[type=search]{width:100%;font:inherit;padding:11px 10px;border:1px solid var(--line);
border-radius:10px;background:var(--bg);color:var(--ink)}
ul.fiches,ul.deps,ul.metiers,ul.liens{list-style:none;margin:0;padding:0}
.c{border:1px solid var(--line);background:var(--card);border-radius:14px;padding:16px;margin:12px 0}
.c .quoi{font-weight:700;font-size:18px;line-height:1.32;margin:0 0 4px}
.c .qui{color:var(--muted);margin:0 0 12px;font-size:16px}
.faits{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin:0}
.faits div{background:var(--bg);border-radius:9px;padding:8px 10px}
.faits dt{font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.04em}
.faits dd{margin:0;font-weight:700;font-size:17px}
.tags{margin-top:10px}.tag{display:inline-block;font-size:14px;padding:3px 10px;border-radius:99px;
background:var(--soft);margin:0 6px 6px 0}.tag.fort{background:var(--fort);font-weight:700}
.actions{display:flex;flex-wrap:wrap;gap:6px 18px;margin-top:4px;font-size:15px}
.actions a{display:inline-block;padding:6px 0}
.ref{color:var(--muted);font-size:13px;margin:6px 0 0}
.metiers{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:10px}
.metiers a{display:block;border:1px solid var(--line);background:var(--card);border-radius:14px;padding:14px;
text-decoration:none;height:100%}.metiers a:hover,.deps a:hover,.liens a:hover{border-color:var(--accent)}
.metiers i{font-style:normal;font-size:26px;display:block}.metiers b{display:block;font-size:17px;line-height:1.25}
.metiers span{color:var(--muted);font-size:14px}
.deps{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:8px}
.deps a{display:flex;justify-content:space-between;gap:10px;border:1px solid var(--line);background:var(--card);
border-radius:10px;padding:12px;text-decoration:none}.deps b{font-variant-numeric:tabular-nums;margin-right:8px}
.deps em{font-style:normal;color:var(--muted);white-space:nowrap}
.outil{display:flex;flex-wrap:wrap;gap:10px 18px;align-items:center;margin:0 0 10px}
.outil label{display:flex;gap:8px;align-items:center;font-size:16px;min-height:44px}
.outil input[type=checkbox]{width:22px;height:22px}
.liens{display:flex;flex-wrap:wrap;gap:8px;margin-top:8px}
.liens a{display:inline-block;border:1px solid var(--line);background:var(--card);border-radius:99px;
padding:8px 14px;text-decoration:none;font-size:15px}
.modele{background:var(--card);border:1px dashed var(--muted);border-radius:12px;padding:14px 16px;
white-space:pre-wrap;font:15px/1.5 ui-monospace,Menlo,monospace}
.note{color:var(--muted);font-size:14px}
[hidden]{display:none!important}
footer{color:var(--muted);font-size:14px;border-top:1px solid var(--line);margin-top:34px}
footer a{display:inline-block;padding:6px 0;margin-right:16px}
@media(max-width:560px){h1{font-size:25px}.faits{grid-template-columns:1fr 1fr}.choix{grid-template-columns:1fr}}
@media print{header nav,.outil,.choix,.liens,.saut,footer a,.actions{display:none}
.c{break-inside:avoid;border-color:#999}body{background:#fff;color:#000}}
"""

FAVICON = ("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E"
           "%3Crect width='64' height='64' rx='14' fill='%2317202e'/%3E"
           "%3Cpath d='M20 14v36h24v-8H29V14z' fill='%23fff'/%3E"
           "%3Ccircle cx='48' cy='18' r='6' fill='%23f0a04b'/%3E%3C/svg%3E")

# Petits outils sans dépendance : recherche de département, « seulement les petits marchés », choix de l'accueil.
JS = """<script>
(function(){var q=document.getElementById('q');if(q){q.addEventListener('input',function(){
var v=q.value.toLowerCase().normalize('NFD').replace(/[\\u0300-\\u036f]/g,'');
document.querySelectorAll('.deps li').forEach(function(li){li.hidden=!!v&&li.dataset.k.indexOf(v)<0})})}
var p=document.getElementById('petits');if(p){var f=function(){
document.querySelectorAll('.fiches li[data-m]').forEach(function(li){li.hidden=p.checked&&+li.dataset.m>=SEUIL});
document.querySelectorAll('h3[data-mois]').forEach(function(h){var n=h.nextElementSibling;
h.hidden=!n||!n.querySelector('li:not([hidden])')})};p.addEventListener('change',f)}
var g=document.getElementById('go');if(g){g.addEventListener('submit',function(e){e.preventDefault();
var m=document.getElementById('m').value,d=document.getElementById('d').value;
location.href=d?('fin-'+m+'-'+d+'.html'):('fin-'+m+'.html')})}})();
</script>""".replace("SEUIL", str(PETIT_MARCHE))


def esc(t: object) -> str:
    return html.escape(str(t), quote=True)


def espace(n: int) -> str:
    """2267 → « 2 267 »."""
    return f"{n:,}".replace(",", " ")


def euro(n: int) -> str:
    return espace(n) + " €"


def pluriel(n: int, mot: str, mot_pluriel: str | None = None) -> str:
    return f"{espace(n)} {mot if n < 2 else (mot_pluriel or mot + 's')}"


def dep_nom(dep: str) -> str:
    return f"{DEPS[dep]} ({dep})" if dep in DEPS else f"Département {dep}"


def dep_tri(dep: str) -> tuple:
    return (len(dep), dep)  # 01…95, puis 971…


def sans_accent(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn")


def propre(texte: str, maxi: int = 170) -> str:
    """Rend un intitulé administratif lisible : plus de MAJUSCULES ni de tirets bas, coupé au mot."""
    t = "".join("'" if unicodedata.category(c) in ("Cc", "Cf") and c not in "\n\t" else c for c in (texte or ""))
    t = " ".join(t.replace("_", " ").split())
    lettres = [c for c in t if c.isalpha()]
    if lettres and sum(c.isupper() for c in lettres) / len(lettres) > 0.6:
        t = t.capitalize()
    else:  # texte mixte : on baisse seulement les mots longs écrits en capitales (les sigles courts restent)
        t = re.sub(r"\b[A-ZÀ-Ý]{5,}\b", lambda m: m.group(0).lower(), t)
        t = t[:1].upper() + t[1:]
    if len(t) > maxi:
        t = t[:maxi].rsplit(" ", 1)[0].rstrip(" ,;:-–'’") + "…"
    return t


def nom_acheteur(nom: str) -> str:
    t = " ".join((nom or "").split())
    lettres = [c for c in t if c.isalpha()]
    if lettres and sum(c.isupper() for c in lettres) / len(lettres) > 0.6:
        t = t.title()
        t = re.sub(r"\b(De|Du|Des|La|Le|Les|Et|En|Sur|Sous|D|L)\b", lambda m: m.group(1).lower(), t)
        t = t[:1].upper() + t[1:]
    t = re.sub(r"\b[dD] ([AEIOUYÉHaeiouyéh])", r"d'\1", t)   # « Côte D Azur » → « Côte d'Azur »
    t = re.sub(r"\s*\((Mairie)\)$", "", t)
    return t if len(t) <= 90 else t[:90].rsplit(" ", 1)[0] + "…"


def lot_lisible(lot: str) -> str:
    """« 05 : Plomberie - Cvc » → « Lot 5 : plomberie, CVC »."""
    t = propre(lot, 80)
    m = re.match(r"^(?:lot\s*)?n?°?\s*0*(\d{1,3})\s*[:\-–.]+\s*(.+)$", t, re.I)
    if m:
        t = f"Lot {m.group(1)} : {m.group(2)[0].lower()}{m.group(2)[1:]}"
    t = re.sub(r"\s+[-/]\s+", ", ", t)
    return re.sub(r"\b(cvc|cfo|cfa|vmc|ssi)\b", lambda x: x.group(1).upper(), t, flags=re.I)


def mois_restants(fin: str) -> int:
    return max(0, round((datetime.fromisoformat(fin).date() - date.today()).days / 30))


def fil(*etapes: tuple) -> str:
    items = "".join(f'<li><a href="{h}">{esc(t)}</a></li>' if h else f'<li aria-current="page">{esc(t)}</li>'
                    for t, h in etapes)
    ld = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": i + 1, "name": t,
         **({"item": f"{BASE}/{'' if h == './' else h}"} if h else {})}
        for i, (t, h) in enumerate(etapes)]}
    return (f'<nav class="fil" aria-label="Fil d\'Ariane"><ol>{items}</ol></nav>'
            f'<script type="application/ld+json">{json.dumps(ld, ensure_ascii=False)}</script>')


def page(fichier: str, title: str, desc: str, body: str, index: bool = True, extra_head: str = "") -> str:
    url = f"{BASE}/{'' if fichier == 'index.html' else fichier}"
    robots = "" if index else '<meta name="robots" content="noindex,follow">'
    return f"""<!DOCTYPE html>
<html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)}</title><meta name="description" content="{esc(desc)}">
<link rel="canonical" href="{url}">{robots}
<link rel="icon" href="{FAVICON}">
<meta property="og:type" content="website"><meta property="og:site_name" content="Lotavis">
<meta property="og:title" content="{esc(title)}"><meta property="og:description" content="{esc(desc)}">
<meta property="og:url" content="{url}"><meta property="og:locale" content="fr_FR">
<meta name="twitter:card" content="summary">{extra_head}
<style>{CSS}</style></head><body>
<a class="saut" href="#contenu">Aller au contenu</a>
<header><a class="brand" href="./">Lotavis<span>.</span></a>
<nav aria-label="Menu principal"><a href="./#renouveler">Contrats à renouveler</a>
<a href="./#ouverts">Appels d'offres</a><a href="guide.html">Guide</a></nav></header>
<main id="contenu">{body}</main>
<footer><p>Lotavis est gratuit. Données publiques officielles : BOAMP (DILA) et données essentielles de la
commande publique (data.gouv.fr, Licence Ouverte 2.0). Dernière mise à jour : {date.today():%d/%m/%Y}.
Lotavis n'est pas un service de l'administration.</p>
<a href="guide.html">Guide</a><a href="a-propos.html">À propos</a></footer>
{JS}</body></html>"""


# ---------- fiches ----------

def liens_acheteur(nom: str, ville: str | None, siret: str | None) -> str:
    quoi = urllib.parse.quote_plus(" ".join(x for x in (nom, ville) if x))
    out = (f'<a href="https://lannuaire.service-public.gouv.fr/recherche?whoWhat={quoi}" target="_blank" '
           'rel="noopener">Trouver son contact ↗</a>')
    if siret and re.fullmatch(r"\d{14}", siret):
        out += (f'<a href="https://annuaire-entreprises.data.gouv.fr/etablissement/{siret}" target="_blank" '
                'rel="noopener">Son adresse officielle ↗</a>')
    return out


def card_fin(c: dict) -> str:
    d = datetime.fromisoformat(c["fin_estimee"])
    reste = mois_restants(c["fin_estimee"])
    tags = ""
    if reste <= 4:
        tags += f'<span class="tag fort">Se termine dans {reste} mois</span>'
    if c["montant"] < PETIT_MARCHE:
        tags += '<span class="tag">Petit marché</span>'
    offres = c.get("offres_recues")
    if offres == 1:
        tags += '<span class="tag fort">1 seule entreprise avait répondu</span>'
    elif offres:
        tags += f'<span class="tag">{offres} entreprises avaient répondu</span>'
    if c.get("lots", 1) > 1:
        tags += f'<span class="tag">{c["lots"]} lots</span>'
    acheteur = nom_acheteur(c["acheteur"])
    ville = f" · {esc(c['ville'])}" if c.get("ville") and c["ville"].lower() not in acheteur.lower() else ""
    ref = f'<p class="ref">Référence du marché à citer : {esc(c["reference"])}</p>' if c.get("reference") else ""
    return f"""<li class="c" data-m="{c['montant']}"><p class="quoi">{esc(propre(c['objet']))}</p>
<p class="qui">{esc(acheteur)}{ville}</p>
<dl class="faits"><div><dt>Fin prévue</dt><dd>vers {d:%m/%Y}</dd></div>
<div><dt>Montant</dt><dd>{euro(c['montant'])}</dd></div>
<div><dt>Durée</dt><dd>{c['duree_mois']} mois</dd></div></dl>
<div class="tags">{tags}</div>
<div class="actions">{liens_acheteur(acheteur, c.get('ville'), c.get('acheteur_siret'))}
<a href="guide.html#message">Modèle de message</a></div>{ref}</li>"""


def card_ouvert(ao: dict) -> str:
    lim = ao.get("datelimitereponse")
    lim_txt = datetime.fromisoformat(lim[:10]).strftime("%d/%m/%Y") if lim else "voir l'avis"
    lots = "".join(f'<span class="tag">{esc(lot_lisible(l))}</span>' for l in ao["lots_elec"][:3]
                   if not l.startswith("Marché entier"))
    return f"""<li class="c"><p class="quoi">{esc(propre(html.unescape(ao['objet'])))}</p>
<p class="qui">{esc(nom_acheteur(html.unescape(ao.get('nomacheteur') or '')))}</p>
<dl class="faits"><div><dt>Répondre avant le</dt><dd>{lim_txt}</dd></div></dl>
<div class="tags">{lots}</div>
<div class="actions"><a href="{esc(ao.get('url_avis', ''))}" target="_blank" rel="noopener">Voir l'avis officiel ↗</a></div></li>"""


def liste_deps(prefixe: str, comptes: dict, mot: str) -> str:
    items = "".join(
        f'<li data-k="{esc(d.lower() + " " + sans_accent(DEPS.get(d, "")).lower())}">'
        f'<a href="{prefixe}-{d}.html"><span><b>{d}</b>{esc(DEPS.get(d, "Département " + d))}</span>'
        f'<em>{pluriel(n, mot)}</em></a></li>'
        for d, n in sorted(comptes.items(), key=lambda x: dep_tri(x[0])))
    return ('<div class="outil"><label for="q" class="saut">Chercher un département</label>'
            '<input id="q" type="search" placeholder="Tapez un numéro ou un nom de département" '
            f'autocomplete="off"></div><ul class="deps">{items}</ul>')


def resume_fin(items: list) -> str:
    """Quelques chiffres propres à la page : principaux acheteurs, montant médian, mois le plus chargé."""
    if len(items) < MIN_INDEX:
        return ""
    par_acheteur: dict = defaultdict(int)
    par_mois: dict = defaultdict(int)
    for c in items:
        par_acheteur[nom_acheteur(c["acheteur"])] += 1
        d = datetime.fromisoformat(c["fin_estimee"])
        par_mois[(d.year, d.month)] += 1
    top = sorted(par_acheteur.items(), key=lambda x: (-x[1], x[0]))[:3]
    montants = sorted(c["montant"] for c in items)
    mediane = montants[len(montants) // 2]
    (an, mo), n_mois = max(par_mois.items(), key=lambda x: (x[1], -x[0][0], -x[0][1]))
    acheteurs = ", ".join(f"{esc(a)} ({n})" for a, n in top)
    return (f'<p class="sous">Principaux acheteurs : {acheteurs}. Montant médian : {euro(mediane)}. '
            f"Mois le plus chargé : {MOIS[mo - 1]} {an} ({pluriel(n_mois, 'contrat')}).</p>")


def autres(dep: str, fin: dict, ouv: dict, courant: str) -> str:
    """Maillage : même département, autres métiers et autre liste (seulement les pages qui ont des fiches)."""
    liens = []
    for m, nom in COURT.items():
        for f, data, mot in ((f"fin-{m}-{dep}.html", fin, "contrats à renouveler"),
                             (f"{m}-{dep}.html", ouv, "appels d'offres ouverts")):
            n = len(data.get((m, dep), []))
            if f != courant and n:
                liens.append(f'<li><a href="{f}">{nom} : {mot} ({n})</a></li>')
    return f"<h2>Aussi dans ce département</h2><ul class=\"liens\">{''.join(liens)}</ul>" if liens else ""


# ---------- données ----------

def charger_fin() -> dict:
    src = Path(__file__).parent / "out" / "echeances.json"
    groups: dict = defaultdict(list)
    if src.exists():
        for r in json.loads(src.read_text()):
            if r["metier"] in COURT:
                groups[(r["metier"], r["dep"])].append(r)
    for v in groups.values():
        v.sort(key=lambda r: r["fin_estimee"])
    return groups


def charger_ouverts(sources: list) -> dict:
    groups: dict = defaultdict(list)
    for src in sources:
        metier = metier_of(src)
        if metier not in COURT:
            continue
        aos = json.loads(Path(src).read_text())
        if aos and "note" not in aos[0]:  # avis bruts de fetch.py → on les note
            aos = analyse(aos, metier=metier)
        vus = set()
        for a in aos:
            if not a["lots_elec"] or a.get("idweb") in vus:
                continue
            vus.add(a.get("idweb"))
            for d in sorted({str(x).zfill(2) for x in (a.get("code_departement") or [])}):
                groups[(metier, d)].append(a)
    for v in groups.values():
        v.sort(key=lambda a: a.get("datelimitereponse") or "9999")
    return groups


# ---------- construction ----------

def main() -> None:
    out = Path(__file__).parent / "site"
    out.mkdir(exist_ok=True)
    for old in [*out.glob("*.html"), *out.glob("*.xml"), *out.glob("*.txt")]:
        old.unlink()
    fin, ouv = charger_fin(), charger_ouverts(sys.argv[1:])
    # Une page département existe dès qu'une des deux listes a une fiche : adresses stables, liens croisés.
    paires = sorted(set(fin) | set(ouv))
    indexables: list = []

    def ecrire(fichier: str, title: str, desc: str, body: str, index: bool = True, extra: str = "") -> None:
        (out / fichier).write_text(page(fichier, title, desc, body, index, extra))
        if index:
            indexables.append(fichier)

    for metier, dep in paires:
        nom, m = dep_nom(dep), COURT[metier]
        # --- contrats à renouveler ---
        items, f = fin.get((metier, dep), []), f"fin-{metier}-{dep}.html"
        if items:
            petits = sum(c["montant"] < PETIT_MARCHE for c in items)
            acheteurs = len({c["acheteur"] for c in items})
            blocs, courant = [], None
            for c in items:
                d = datetime.fromisoformat(c["fin_estimee"])
                if (d.year, d.month) != courant:
                    if courant:
                        blocs.append("</ul>")
                    courant = (d.year, d.month)
                    blocs.append(f'<h3 data-mois>{MOIS[d.month - 1]} {d.year}</h3><ul class="fiches">')
                blocs.append(card_fin(c))
            blocs.append("</ul>")
            corps = (f'<p class="lead">{pluriel(len(items), "contrat")} d\'entretien ou de maintenance '
                     f'{"se terminent" if len(items) > 1 else "se termine"} dans les 12 mois, chez '
                     f'{pluriel(acheteurs, "acheteur public", "acheteurs publics")}. Dont '
                     f'{pluriel(petits, "petit marché", "petits marchés")} de moins de {euro(PETIT_MARCHE)}.</p>'
                     + resume_fin(items) +
                     '<p class="aide"><strong>Pourquoi c\'est utile :</strong> quand un contrat se termine, '
                     "l'acheteur relance un appel d'offres. Présentez-vous maintenant, avant que tout le monde "
                     'ne voie l\'annonce. <a href="guide.html">Comment faire, en 5 étapes</a></p>'
                     '<div class="outil"><label><input type="checkbox" id="petits"> '
                     f"Afficher seulement les petits marchés (moins de {euro(PETIT_MARCHE)})</label></div>"
                     + "".join(blocs)
                     + '<p class="note">La date de fin est une estimation : date de signature + durée déclarée par '
                       "l'acheteur. Un contrat peut être prolongé ou ne pas être relancé. Un appel à l'acheteur "
                       "permet de le vérifier.</p>")
        else:
            corps = ('<p class="lead">Aucun contrat repéré pour ce métier dans ce département en ce moment.</p>'
                     f'<p><a class="btn" href="fin-{metier}.html">Voir les autres départements</a></p>')
        ecrire(f, f"{m}, {nom} : contrats à renouveler | Lotavis",
               f"{m} — {nom} : {pluriel(len(items), 'contrat public', 'contrats publics')} d'entretien à "
               "renouveler dans les 12 mois. Acheteur, montant, date de fin, contact.",
               fil(("Accueil", "./"), (m, f"fin-{metier}.html"), (nom, None))
               + f"<h1>{m} : contrats publics à renouveler — {esc(nom)}</h1>" + corps
               + autres(dep, fin, ouv, f), index=len(items) >= MIN_INDEX)
        # --- appels d'offres ouverts ---
        items, f = ouv.get((metier, dep), []), f"{metier}-{dep}.html"
        if items:
            corps = (f'<p class="lead">{pluriel(len(items), "marché public", "marchés publics")} '
                     f'{"auxquels" if len(items) > 1 else "auquel"} votre entreprise peut répondre maintenant.</p>'
                     '<ul class="fiches">' + "".join(card_ouvert(a) for a in items) + "</ul>")
        else:
            corps = ('<p class="lead">Aucun appel d\'offres ouvert aujourd\'hui pour ce métier dans ce département. '
                     "La liste est mise à jour chaque matin.</p>"
                     + (f'<p><a class="btn" href="fin-{metier}-{dep}.html">Voir les contrats à renouveler</a></p>'
                        if fin.get((metier, dep)) else ""))
        ecrire(f, f"{m}, {nom} : appels d'offres ouverts | Lotavis",
               f"{m} — {nom} : {pluriel(len(items), 'marché public ouvert', 'marchés publics ouverts')}, "
               "mis à jour chaque matin. Date limite et lien vers l'avis officiel.",
               fil(("Accueil", "./"), (m, f"ouverts-{metier}.html"), (nom, None))
               + f"<h1>{m} : appels d'offres ouverts — {esc(nom)}</h1>" + corps
               + autres(dep, fin, ouv, f), index=len(items) >= MIN_INDEX)

    # --- pages métier + cartes d'accueil (compteurs = fiches réellement affichées) ---
    cartes_fin, cartes_ouv, tot_fin, tot_ouv = [], [], 0, 0
    for metier, m in COURT.items():
        cf = {d: len(v) for (mm, d), v in fin.items() if mm == metier}
        co = {d: len(v) for (mm, d), v in ouv.items() if mm == metier}
        uniques = len({a.get("idweb") for (mm, _), v in ouv.items() if mm == metier for a in v})
        n_fin = sum(cf.values())
        tot_fin += n_fin
        tot_ouv += uniques
        ecrire(f"fin-{metier}.html", f"{m} : contrats publics à renouveler | Lotavis",
               f"{m} : {pluriel(n_fin, 'contrat public', 'contrats publics')} d'entretien à renouveler dans les "
               "12 mois. Choisissez votre département.",
               fil(("Accueil", "./"), (m, None))
               + f"<h1>{m} : contrats publics à renouveler</h1>"
               f'<p class="lead">{pluriel(n_fin, "contrat")} se {"terminent" if n_fin > 1 else "termine"} dans les '
               "12 mois. Choisissez votre département.</p>"
               + (liste_deps(f"fin-{metier}", cf, "contrat") if cf else "<p>Aucun contrat repéré en ce moment.</p>")
               + f'<p style="margin-top:22px"><a href="ouverts-{metier}.html">{m} : voir aussi les appels '
                 "d'offres ouverts</a></p>")
        ecrire(f"ouverts-{metier}.html", f"{m} : appels d'offres ouverts | Lotavis",
               f"{m} : {pluriel(uniques, 'marché public ouvert', 'marchés publics ouverts')} en ce moment. "
               "Choisissez votre département.",
               fil(("Accueil", "./"), (m, None))
               + f"<h1>{m} : appels d'offres ouverts</h1>"
               f'<p class="lead">{pluriel(uniques, "marché ouvert", "marchés ouverts")} en ce moment. '
               "Un même marché peut couvrir plusieurs départements.</p>"
               + (liste_deps(metier, co, "marché") if co else
                  "<p>Aucun appel d'offres ouvert aujourd'hui. La liste est mise à jour chaque matin.</p>")
               + f'<p style="margin-top:22px"><a href="fin-{metier}.html">{m} : voir aussi les contrats à '
                 "renouveler</a></p>")
        cartes_fin.append(f'<li><a href="fin-{metier}.html"><i aria-hidden="true">{ICONE[metier]}</i><b>{m}</b>'
                          f'<span>{pluriel(n_fin, "contrat")}</span></a></li>')
        cartes_ouv.append(f'<li><a href="ouverts-{metier}.html"><i aria-hidden="true">{ICONE[metier]}</i><b>{m}</b>'
                          f'<span>{pluriel(uniques, "marché ouvert", "marchés ouverts")}</span></a></li>')
        print(f"{metier} : à renouveler {n_fin} ({len(cf)} dép.), ouverts {uniques} ({len(co)} dép.)")

    # --- accueil ---
    exemples = sorted((c for v in fin.values() for c in v
                       if c["montant"] < PETIT_MARCHE and c.get("offres_recues") == 1
                       and 30 < len(c["objet"]) < 130 and mois_restants(c["fin_estimee"]) >= 3),
                      key=lambda c: c["fin_estimee"])[:2]
    deps_opts = "".join(f'<option value="{d}">{d} · {esc(DEPS.get(d, d))}</option>'
                        for d in sorted({d for _, d in fin}, key=dep_tri))
    met_opts = "".join(f'<option value="{k}">{v}</option>' for k, v in COURT.items())
    ld_site = {"@context": "https://schema.org", "@type": "WebSite", "name": "Lotavis", "url": BASE + "/",
               "description": "Les contrats publics d'entretien qui vont être relancés, pour les artisans du bâtiment."}
    body = ("<h1>Artisans : sachez quel contrat public va se libérer près de chez vous</h1>"
            '<p class="lead">Mairies, écoles, hôpitaux : leurs contrats d\'entretien ont une date de fin. '
            "Lotavis vous la donne, pour vous présenter avant l'appel d'offres.</p>"
            '<form class="choix" id="go"><div><label for="m">Votre métier</label>'
            f'<select id="m">{met_opts}</select></div><div><label for="d">Votre département</label>'
            f'<select id="d"><option value="">Tous les départements</option>{deps_opts}</select></div>'
            '<button class="btn" type="submit">Voir les contrats</button></form>'
            '<p class="note">Gratuit, sans inscription.</p>')
    if exemples:
        body += ('<h2>Exemple : ce que vous allez trouver</h2><ul class="fiches">'
                 + "".join(card_fin(c) for c in exemples) + "</ul>")
    body += (f'<h2 id="renouveler">Contrats à renouveler ({espace(tot_fin)})</h2>'
             '<p class="sous"><strong>À préparer.</strong> Ces contrats se terminent dans les 12 mois : '
             "l'acheteur va relancer un marché.</p>"
             f'<ul class="metiers">{"".join(cartes_fin)}</ul>'
             f'<h2 id="ouverts">Appels d\'offres ouverts ({espace(tot_ouv)})</h2>'
             '<p class="sous"><strong>À répondre maintenant.</strong> Ces marchés sont publiés et attendent '
             "des offres.</p>"
             f'<ul class="metiers">{"".join(cartes_ouv)}</ul>'
             "<h2>Vous débutez dans les marchés publics ?</h2>"
             '<p><a class="btn" href="guide.html">Lire le guide en 5 étapes</a></p>')
    ecrire("index.html", "Lotavis : les contrats publics à renouveler, pour les artisans",
           "Contrats publics d'entretien qui se terminent bientôt et appels d'offres ouverts, par métier et par "
           "département. Gratuit, données officielles.", body,
           extra=f'<script type="application/ld+json">{json.dumps(ld_site, ensure_ascii=False)}</script>')

    # --- pages fixes ---
    ecrire("guide.html", "Se faire connaître d'un acheteur public : le guide | Lotavis",
           "Artisans : 5 étapes simples et un modèle de message pour vous présenter à une mairie ou un "
           "établissement public avant que son contrat ne soit relancé.",
           fil(("Accueil", "./"), ("Guide", None)) + GUIDE)
    ecrire("a-propos.html", "À propos de Lotavis",
           "Qui fait Lotavis, d'où viennent les données et comment elles sont traitées.",
           fil(("Accueil", "./"), ("À propos", None)) + A_PROPOS)
    p404 = page("404.html", "Page introuvable | Lotavis", "Cette page n'existe pas ou plus.",
                "<h1>Cette page n'existe pas, ou plus</h1>"
                '<p class="lead">Les listes changent chaque jour : un marché clôturé disparaît.</p>'
                '<p><a class="btn" href="/">Revenir à l\'accueil</a></p>', index=False)
    for rel in ('href="./#', 'href="./"', 'href="guide.html"', 'href="a-propos.html"'):
        p404 = p404.replace(rel, rel.replace('href="./', 'href="/').replace('href="g', 'href="/g')
                            .replace('href="a-', 'href="/a-'))
    (out / "404.html").write_text(p404)

    # --- plan du site : en dernier, à partir des fichiers réellement produits ---
    presents = [f for f in indexables if (out / f).exists()]
    urls = "".join(f"<url><loc>{BASE}/{'' if f == 'index.html' else f}</loc></url>" for f in presents)
    (out / "sitemap.xml").write_text(
        f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>')
    (out / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {BASE}/sitemap.xml\n")
    # Fichier de vérification Google Search Console (donné par Hugo, pas un secret).
    (out / GOOGLE_VERIF).write_text(f"google-site-verification: {GOOGLE_VERIF}")
    print(f"{len(list(out.glob('*.html')))} pages, dont {len(presents)} dans le plan du site -> {out}")


GUIDE = """
<h1>Comment se faire connaître d'un acheteur public avant l'appel d'offres</h1>
<p class="lead">Un contrat se termine bientôt près de chez vous ? Voici quoi faire, en 5 étapes simples.</p>

<h2>1. Trouvez la bonne personne</h2>
<p>Dans une mairie ou un établissement public, deux services comptent : le <strong>service technique</strong>
(il connaît le besoin) et le <strong>service des marchés</strong>, parfois appelé « commande publique »
(il lance la procédure). Sur chaque fiche Lotavis, le lien « Trouver son contact » ouvre l'annuaire officiel
de l'administration. Dans une petite commune, écrivez au secrétariat de mairie.</p>

<h2>2. Présentez-vous en une page</h2>
<p>Envoyez un message court avec : votre métier, votre zone d'intervention, deux ou trois chantiers comparables,
vos qualifications (Qualibat, Qualifelec, RGE…) et votre attestation d'assurance.</p>

<h2 id="message">Modèle de message à copier</h2>
<p class="modele">Objet : Présentation de notre entreprise de [votre métier] à [votre ville]

Bonjour,

Nous sommes une entreprise de [votre métier] installée à [ville]. Nous intervenons dans un rayon de [X] km.

Votre contrat « [objet du contrat] » (référence [référence du marché]) arrive bientôt à son terme.
Nous aimerions être informés de la prochaine consultation.

Quelques chantiers comparables : [chantier 1], [chantier 2].
Nos qualifications : [Qualibat, Qualifelec, RGE…]. Attestation d'assurance jointe.

Pouvez-vous nous indiquer sur quelle plateforme vous publiez vos marchés ?

Cordialement,
[Nom, entreprise, téléphone]</p>

<h2>3. Pensez aux petits marchés</h2>
<p>En dessous d'un certain montant, fixé par la loi, un acheteur public peut choisir une entreprise sans publier
d'annonce. Il consulte alors les entreprises qu'il connaît déjà. Être connu de lui, c'est avoir une chance d'être
appelé. Les montants en vigueur sont sur
<a href="https://entreprendre.service-public.gouv.fr/">le site officiel Entreprendre.Service-Public</a>.</p>

<h2>4. Surveillez la sortie de l'annonce</h2>
<p>Pour les marchés plus importants, l'acheteur publie une annonce sur son « profil d'acheteur » (sa plateforme
de marchés) et souvent au BOAMP. Demandez-lui quelle plateforme il utilise et créez-y une alerte gratuite.
La date de fin affichée sur Lotavis vous dit <em>quand</em> regarder.</p>

<h2>5. Restez dans les règles</h2>
<p>Un acheteur public doit traiter toutes les entreprises de la même façon. Vous pouvez vous présenter et poser
des questions générales. Vous ne pouvez pas demander d'information réservée ni d'avantage. Si une consultation
est déjà lancée, posez vos questions par la plateforme, comme tout le monde.</p>

<p class="aide"><strong>À savoir :</strong> la date de fin affichée sur Lotavis est une estimation. Un contrat
peut être prolongé, ou ne pas être relancé. Un simple appel à l'acheteur permet de le vérifier.</p>
<p class="note">Cette page donne une information générale. Elle ne remplace pas un conseil juridique.</p>
<p><a class="btn" href="./#renouveler">Voir les contrats à renouveler</a></p>"""

A_PROPOS = """
<h1>À propos de Lotavis</h1>
<p class="lead">Lotavis aide les artisans du bâtiment à repérer les contrats publics d'entretien qui vont être
relancés près de chez eux.</p>
<h2>D'où viennent les informations</h2>
<p>Toutes les données sont publiques et officielles :</p>
<ul><li>les <strong>contrats à renouveler</strong> viennent des « données essentielles de la commande publique »,
publiées par les acheteurs publics et regroupées sur data.gouv.fr (Licence Ouverte 2.0) ;</li>
<li>les <strong>appels d'offres ouverts</strong> viennent du BOAMP, le bulletin officiel des annonces de marchés
publics (DILA).</li></ul>
<p>Le site est mis à jour chaque matin, automatiquement.</p>
<h2>Ce que Lotavis calcule</h2>
<p>La date de fin d'un contrat est une <strong>estimation</strong> : date de signature + durée déclarée par
l'acheteur. Nous ne gardons que les contrats d'entretien, de maintenance et les accords-cadres, car un chantier
ponctuel n'est pas relancé. Les données d'origine peuvent contenir des erreurs de saisie des acheteurs.</p>
<h2>Ce que Lotavis n'est pas</h2>
<p>Lotavis n'est pas un service de l'administration et ne dépose aucune offre à votre place. Le site ne pose
aucun cookie et ne collecte aucune donnée sur ses visiteurs.</p>
<h2>Qui fait Lotavis</h2>
<p>Lotavis est un projet indépendant en cours de lancement. Les mentions légales complètes (éditeur, contact)
seront publiées ici avant toute offre commerciale.</p>"""


if __name__ == "__main__":
    main()
