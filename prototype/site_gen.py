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

import copy
import functools
import html
import json
import os
import re
import shutil
import statistics
import sys
import unicodedata
import urllib.parse
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from habillage import transformer, transformer_accueil, transformer_metier, transformer_texte

AVANT = os.environ.get("PAGES_AVANT")       # dossier où garder les pages département avant leur dessin

from accents import apprendre, corriger, ville_dans_nom
from lieux import dep_cp
from metiers import MOTS_METIER, hors_metier, illuminations_jointes, lot_electricien, lot_tous_corps, plat, plusieurs_metiers
from score import METIERS, analyse, metier_of, nom_de_lot, nommer_lots

# Domaine acheté par Hugo le 24/12/2026. À remplir (« lotavis.fr ») seulement quand la zone DNS mène à GitHub : dès que le
# fichier CNAME est publié, GitHub renvoie l'ancienne adresse vers le domaine, et le site serait coupé.
DOMAINE = "lotavis.fr"
BASE = f"https://{DOMAINE or 'lotavis.github.io'}"
GOOGLE_VERIF = "google59358c8720fda28c.html"
MIN_INDEX = 3           # en dessous : page utile au visiteur, mais pas proposée à Google
PETIT_MARCHE = 50_000   # par an, « à taille d'artisan » (avant le 23/12/2026 : 100 000 € sur toute la durée)
GROS_MARCHE = 300_000   # par an et par entreprise : au-delà, rangé en bas de page (décision de Hugo, 21/12/2026)


def par_annee(c: dict) -> float:
    """Montant par an, celui que la fiche affiche (« soit 38 304 € par an »). Moins d'un an : le montant entier."""
    # un avenant qui raccourcit le contrat sans changer le montant : le montant était prévu pour la durée signée
    return c["montant"] / max(c["duree_mois"] / 12, (c.get("duree_origine") or 0) / 12, 1)


PEU_DE_FICHES = 5       # jusque-là, tout se lit d'un coup : ni tri par date de parution, ni phrase sur l'ordre s'il suit la date limite


def dont_petits(items: list) -> str:
    """« , dont 1 à moins de 50 000 € par an ». Regard extérieur du 26/12 (électricien seul) : la page montrait 1 et 2,3 millions,
    « c'est pour les grosses boîtes », et le contrat à 35 000 € était sur l'autre page sans que rien ne le dise."""
    n = sum(petit(c) for c in items)
    return f", {f'dont {n} ' if n < len(items) else 'tous ' if n > 1 else ''}à moins de {euro(PETIT_MARCHE)} par an" if n else ""


# (SIREN, montant) écrit par l'acheteur sur des contrats sans rapport : une valeur de remplissage, pas un prix. Regard
# extérieur du 26/12 (« 240 € par an me paraît bizarre ») : l'office de tourisme d'Antibes déclare 1 000 € pour 22 contrats,
# extincteurs, portails, ascenseurs ou chauffage. Les autres montants partagés (973 contrats lus) sont des plafonds ronds.
MONTANTS_SYMBOLIQUES = {("414416420", 1000)}


def symbolique(c: dict) -> bool:
    return ((c.get("acheteur_siret") or "")[:9], c["montant"]) in MONTANTS_SYMBOLIQUES


def petit(c: dict) -> bool:
    """Moins de 50 000 € par an. Regard extérieur du 23/12 (chauffagiste, 3 salariés) : le seuil sur toute la durée
    cachait un contrat de 38 304 € par an sur 4 ans, à sa taille. Aucun ancien « petit marché » n'est perdu."""
    return par_annee(c) < PETIT_MARCHE and not symbolique(c) and not c.get("montant_flou")     # Florange, contrôle n° 68


def gros(c: dict) -> bool:
    """Plus de 300 000 € par an et par entreprise titulaire."""
    return par_annee(c) / max(c.get("attributaires") or 1, 1) > GROS_MARCHE

# Un seul nom par métier, partout.
COURT = {"electricite": "Électricité", "cvc": "Chauffage et plomberie", "couverture": "Couverture",
         "peinture": "Peinture", "menuiserie": "Menuiserie"}
ICONE = {"electricite": "⚡", "cvc": "🔥", "couverture": "🏠", "peinture": "🎨", "menuiserie": "🚪"}

DEPS = {
    "01": "Ain", "02": "Aisne", "03": "Allier", "04": "Alpes-de-Haute-Provence", "05": "Hautes-Alpes",
    "06": "Alpes-Maritimes", "07": "Ardèche", "08": "Ardennes", "09": "Ariège", "10": "Aube", "11": "Aude",
    "12": "Aveyron", "13": "Bouches-du-Rhône", "14": "Calvados", "15": "Cantal", "16": "Charente",
    "17": "Charente-Maritime", "18": "Cher", "19": "Corrèze", "2A": "Corse-du-Sud", "2B": "Haute-Corse",
    "21": "Côte-d'Or", "22": "Côtes-d'Armor", "23": "Creuse", "24": "Dordogne", "25": "Doubs",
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
@media(max-width:420px){header nav{gap:4px 14px;font-size:15px}}
.fil ol{list-style:none;margin:0;padding:0;display:flex;flex-wrap:wrap;font-size:15px;color:var(--muted)}
.fil li{padding:6px 0}.fil li+li:before{content:"›";margin:0 8px}
h1{font-size:30px;line-height:1.18;margin:14px 0 10px;letter-spacing:-.01em}
h2{font-size:21px;margin:34px 0 6px}
.faits dd small{display:block;font-size:14px;font-weight:400}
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
.lots>details>summary{cursor:pointer;list-style:none}.lots>details>summary::-webkit-details-marker{display:none}
.lots .ouvrir{display:inline-block;margin-top:8px;text-decoration:underline}
.lots ul.fiches .c{margin:10px 0 0;border-style:dashed}
.travaux{margin:0 0 6px}.travaux .dit{margin-right:4px}
.faits{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin:0}
.faits div{background:var(--bg);border-radius:9px;padding:8px 10px}
.faits dt{font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.04em}
.faits dd{margin:0;font-weight:700;font-size:17px}
.tags{margin-top:10px}.tag{display:inline-block;font-size:14px;padding:3px 10px;border-radius:14px;
background:var(--soft);margin:0 6px 6px 0}.tag.lot{background:none;border:1px solid var(--muted);font-weight:700}.tag.lot b{display:block}.tag.fort{background:var(--fort);font-weight:700}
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
.outil input[type=checkbox]{width:22px;height:22px;flex:none}
.petits label{border:1px solid currentColor;border-radius:10px;padding:10px 14px;cursor:pointer}
.liens{display:flex;flex-wrap:wrap;gap:8px;margin-top:8px}
.liens a{display:inline-block;border:1px solid var(--line);background:var(--card);border-radius:99px;
padding:8px 14px;text-decoration:none;font-size:15px}
.modele{background:var(--card);border:1px dashed var(--muted);border-radius:12px;padding:14px 16px;
white-space:pre-wrap;font:15px/1.5 ui-monospace,Menlo,monospace}
.note{color:var(--muted);font-size:14px}.preuve{margin:0 0 10px}
.actions .joindre{padding:10px 14px;border:1px solid currentColor;border-radius:10px;font-weight:600;text-decoration:none}
.source{margin:8px 0 0;font-size:14px;color:var(--muted)}
.msg{margin-top:10px}.msg summary{cursor:pointer;color:var(--accent,inherit);text-decoration:underline;padding:6px 0}
.msg .modele{font-size:14px;margin:8px 0}.copier{font:inherit;padding:10px 14px;border-radius:10px;border:1px solid var(--muted);
background:var(--card);color:inherit;cursor:pointer}
[hidden]{display:none!important}
footer{color:var(--muted);font-size:14px;border-top:1px solid var(--line);margin-top:34px}
footer a{display:inline-block;padding:6px 0;margin-right:16px}
@media(max-width:560px){h1{font-size:25px}.faits{grid-template-columns:1fr 1fr}.choix{grid-template-columns:1fr}}
@media print{header nav,.outil,.choix,.liens,.saut,footer a,.actions:not(.contact){display:none}
.c{break-inside:avoid;border-color:#999}body{background:#fff;color:#000}}
"""

FAVICON = ("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E"
           "%3Crect width='64' height='64' rx='14' fill='%2317202e'/%3E"
           "%3Cpath d='M20 14v36h24v-8H29V14z' fill='%23fff'/%3E"
           "%3Ccircle cx='48' cy='18' r='6' fill='%23f0a04b'/%3E%3C/svg%3E")

# Petits outils sans dépendance : recherche de département, « seulement les petits marchés », choix de l'accueil.
JS = """<script>
(function(){document.addEventListener('click',function(e){var b=e.target.closest&&e.target.closest('.copier');if(!b)return;
var m=b.parentNode.querySelector('.modele'),t=m.textContent;var ok=function(){b.textContent='Copié : collez-le dans votre e-mail'};
var sel=function(){var r=document.createRange();r.selectNodeContents(m);getSelection().removeAllRanges();getSelection().addRange(r);
b.textContent='Texte sélectionné : appuyez sur Copier'};
if(navigator.clipboard&&window.isSecureContext){navigator.clipboard.writeText(t).then(ok,sel)}else{sel()}})})();
(function(){var q=document.getElementById('q'),villes={};if(q){q.addEventListener('input',function(){
// Contrôle n° 72 : « cote d or », « saint martin », « bouches du rhone » ne trouvaient rien. Mots séparés, sans signe ; un code postal vaut son département.
var mots=function(t){return t.toLowerCase().replace(/œ/g,'oe').normalize('NFD').replace(/[\\u0300-\\u036f]/g,'').split(/[^a-z0-9]+/).filter(Boolean)};
var v=mots(q.value),n=0,z=v.filter(function(x){return/^\\d{5}$/.test(x)})[0]||v.join('');if(/^\\d{5}$/.test(z))v=[/^20[01]/.test(z)?'2a':/^20/.test(z)?'2b':z.slice(0,/^9[78]/.test(z)?3:2)];
document.querySelectorAll('.deps li').forEach(function(li){var k=mots(li.dataset.k),oui=v.length?v.every(function(x){return k.some(function(y){return y.indexOf(x)===0})}):li.className!=='vide';
li.hidden=!oui;if(oui)n++});var rien=document.getElementById('rien'),ici=document.getElementById('ville');if(!rien||!ici)return;ici.hidden=true;
// Une ville (outils/villes.py) : la table de sa première lettre n'est lue que si on tape trois lettres. Même règle que cle() : st = saint, article en moins.
var c=v.map(function(x){return x==='st'?'saint':x==='ste'?'sainte':x});while(c.length>1&&(/^\\d+$/.test(c[c.length-1])||c[c.length-1]==='cedex'))c.pop();
if(c.length>1&&/^(le|la|les|l)$/.test(c[0]))c.shift();c=c.join(' ');
if(!/^[a-z]/.test(c)||c.length<3){rien.hidden=n>0;return}
rien.hidden=true;var tape=q.value,f=c[0],fin=function(t){if(q.value!==tape)return;var d=t[c]?t[c].split(' '):[],exact=d.length;
if(!n&&!exact&&c.length>3)Object.keys(t).forEach(function(k){if(k.indexOf(c)===0)t[k].split(' ').forEach(function(x){if(d.indexOf(x)<0)d.push(x)})});
document.querySelectorAll('.deps li').forEach(function(li){if(li.hidden&&d.indexOf(li.dataset.k.split(' ')[0].toUpperCase())>=0){li.hidden=false;n++}});
if(exact){ici.textContent='« '+tape.trim()+' » : '+(exact>1?'communes de ce nom dans les départements ':'commune du département ')+d.join(', ')+'.';ici.hidden=false}
rien.hidden=n>0};
villes[f]=villes[f]||fetch('villes/'+f+'.json').then(function(r){return r.ok?r.json():{}}).catch(function(){villes[f]=0;return{}});villes[f].then(fin)});
q.addEventListener('keydown',function(e){if(e.key!=='Enter')return;var l=document.querySelectorAll('.deps li:not([hidden]) a');if(l.length===1)location.href=l[0].href})}
var p=document.getElementById('petits');if(p){var f=function(){
document.querySelectorAll('.fiches li[data-m]').forEach(function(li){li.hidden=p.checked&&+li.dataset.m>=SEUIL});
document.querySelectorAll('h3[data-mois]').forEach(function(h){var n=h.nextElementSibling;
h.hidden=!n||!n.querySelector('li:not([hidden])')});
var re=document.getElementById('resume');if(re)re.hidden=p.checked;document.getElementById('tri').hidden=!p.checked;
var gr=document.getElementById('gros');if(gr){gr.hidden=p.checked;gr.nextElementSibling.hidden=p.checked}};p.addEventListener('change',f)}
var r=document.getElementById('recents');if(r){r.addEventListener('change',function(){
document.querySelectorAll('.fiches li.c').forEach(function(li){li.hidden=r.checked&&!li.hasAttribute('data-paru')});
var gr=document.getElementById('gros');if(gr){var ul=gr.nextElementSibling.nextElementSibling;
var vide=!ul.querySelector('li:not([hidden])');gr.hidden=vide;gr.nextElementSibling.hidden=vide}
document.querySelectorAll('.groupe').forEach(function(g){g.hidden=!g.querySelector('li:not([hidden])')})})}
var g=document.getElementById('go');if(g){g.addEventListener('submit',function(e){e.preventDefault();
var m=document.getElementById('m').value,d=document.getElementById('d').value;
location.href=d?('fin-'+m+'-'+d+'.html'):('fin-'+m+'.html')});
// Regard extérieur du 02/01/2027 (couvreur, Nièvre) : page vide après le clic. Le nombre est dit avant.
var dire=function(){var m=document.getElementById('m'),d=document.getElementById('d'),p=document.getElementById('combien');if(!p)return;p.textContent='';p.hidden=!d.value;
if(!d.value)return;var n=((' '+g.dataset[m.value]+' ').split(' '+d.value+':')[1]||'0:0').split(' ')[0].split(':'),c=+n[0],o=+n[1],nom=d.options[d.selectedIndex].text.split(' · ')[1];
p.append(m.options[m.selectedIndex].text+', '+nom+' : '+(c?c+(c>1?' contrats':' contrat'):'aucun contrat')+' à renouveler en ce moment');
if(o){var a=document.createElement('a');a.href=m.value+'-'+d.value+'.html';a.textContent=o+(o>1?" appels d'offres ouverts":" appel d'offres ouvert");p.append(c?', et ':'. Mais vous pouvez répondre à ',a)}p.append('.')};
g.addEventListener('change',dire);addEventListener('pageshow',dire)}})();
document.querySelectorAll('li[data-ferme]').forEach(function(li){if(Date.now()>+li.dataset.ferme){
li.style.opacity='.55';var e=li.querySelector('.eph');if(e){li.classList.remove('urgent','proche');e.querySelector('.fin').textContent='Fermé';e.querySelector('.a').textContent='à '+li.dataset.heure;
var x=e.querySelector('.dans');x.removeAttribute('data-jour');x.textContent='trop tard pour répondre';return}
var dd=li.querySelector('.faits dd');if(dd)dd.textContent='Fermé aujourd\u2019hui à '+li.dataset.heure+' : trop tard pour répondre'}});
// Regards extérieurs du 26/12 (Hérault, réponse le 4 janvier) : « rien ne me dit que c'est très court ». Compté à la date du
// visiteur, donc juste même si la mise à jour tarde.
document.querySelectorAll('.fiches li.c').forEach(function(li){var dt=li.querySelector('.faits dt'),dd=li.querySelector('.faits dd');
if(!dt||!dd||!/ avant le$/.test(dt.textContent))return;var m=/^(\\d\\d)\\/(\\d\\d)\\/(\\d{4})/.exec(dd.textContent);if(!m)return;
var a=new Date(),n=Math.round((Date.UTC(+m[3],m[2]-1,+m[1])-Date.UTC(a.getFullYear(),a.getMonth(),a.getDate()))/864e5);
if(n<1||n>14)return;var s=document.createElement('small');s.textContent=n===1?'Demain':'Dans '+n+' jours';dd.appendChild(s)});
document.querySelectorAll('.dans[data-jour]').forEach(function(x){var m=x.dataset.jour.split('-'),a=new Date(),
n=Math.round((Date.UTC(+m[0],m[1]-1,+m[2])-Date.UTC(a.getFullYear(),a.getMonth(),a.getDate()))/864e5);
x.textContent=n<0?'date passée':n===0?'aujourd\u2019hui':n===1?'demain':'dans '+n+' jours'});
// Avis nouveaux depuis la dernière visite : la liste des avis vus reste dans le navigateur, rien n'est envoyé.
(function(){var p=document.getElementById('nouveaux');if(!p)return;try{
var l=[].slice.call(document.querySelectorAll('li[data-id]')),de=function(x){return x.dataset.id.split(' ')},ids=[].concat.apply([],l.map(de));
var c='lotavis:'+location.pathname.split('/').pop(),a=JSON.parse(localStorage.getItem(c)||'null');
var d=new Date(),j=('0'+d.getDate()).slice(-2)+'/'+('0'+(d.getMonth()+1)).slice(-2)+'/'+d.getFullYear();
// s : la liste gardée compte les avis rectifiés (depuis le 29/12/2026) ; sans elle, ils passeraient tous pour nouveaux.
var n={j:j,v:ids,s:1};if(a){if(a.j===j){n.b=a.b;n.k=a.k;n.t=a.t}else{n.b=a.v;n.k=a.j;n.t=a.s}}
localStorage.setItem(c,JSON.stringify(n));if(!n.b)return;
var t=l.filter(function(x){var i=de(x);return(i.length<2||n.t)&&!i.some(function(y){return n.b.indexOf(y)>=0})});if(!t.length)return;
t.forEach(function(x){var s=document.createElement('span');s.className='tag fort';s.textContent='Ajouté depuis votre visite du '+n.k;
var g=x.querySelector('.tags');g.insertBefore(s,g.firstChild)});
p.textContent=t.length+(t.length>1?' avis ajoutés':' avis ajouté')+' depuis votre visite du '+n.k.slice(0,5)+' (date gardée sur votre appareil).';
p.hidden=false}catch(e){}})();
</script>""".replace("SEUIL", str(PETIT_MARCHE))


def esc(t: object) -> str:
    return html.escape(str(t), quote=True)


def espace(n: int) -> str:
    """2267 → « 2 267 »."""
    return f"{n:,}".replace(",", "\u202f")     # espace fine insécable : « 920 000 € » ne se coupe pas


def euro(n: int) -> str:
    return espace(n) + "\u00a0€"


def pluriel(n: int, mot: str, mot_pluriel: str | None = None) -> str:
    return f"{espace(n)} {mot if n < 2 else (mot_pluriel or mot + 's')}"


def dep_nom(dep: str) -> str:
    return f"{DEPS[dep]} ({dep})" if dep in DEPS else f"Département {dep}"


def dep_tri(dep: str) -> tuple:
    return (len(dep), dep)  # 01…95, puis 971…


# Seuls les bouts accentués sont transformés, et gardés : lire tout l'avis prenait la moitié de la génération, 230 s sur 460
# (mesuré par échantillons le 29/12/2026).
_ACCENTUES = re.compile(r"[^\x00-\x7f]+")


@functools.lru_cache(maxsize=65536)
def _sans_signes(bout: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", bout) if unicodedata.category(c) != "Mn")


def sans_accent(t: str) -> str:
    return t if t.isascii() else _ACCENTUES.sub(lambda m: _sans_signes(m.group()), t)


_COMMUNS = None
PETITS_MOTS = {"de", "du", "la", "le", "et", "en", "au", "un", "ou", "a", "d", "l", "y", "se", "sa", "ce", "ne",
               "si", "il", "on", "par", "sur", "des", "les", "aux", "une"}


def _baisser(mot: str) -> str:
    """Un mot écrit en capitales dans la source : sigle, nom propre ou mot commun ?
    Sigle ou nom propre connu → sa forme apprise (casse_table.json). Mot commun (communs.json) → minuscules.
    Ni l'un ni l'autre → nom propre probable (« NEYRAT »), majuscule initiale."""
    global _COMMUNS, _CASSE
    if _COMMUNS is None:
        f = Path(__file__).parent / "communs.json"
        _COMMUNS = set(json.loads(f.read_text())) if f.exists() else set()
        f = Path(__file__).parent / "casse_table.json"
        _CASSE = json.loads(f.read_text()) if f.exists() else {}
    cle = sans_accent(mot).lower()
    if cle in _CASSE:
        forme = _CASSE[cle]
        return forme if forme.isupper() else mot[:1].upper() + mot[1:].lower()
    if len(mot) < 3:      # « DE », « AU » en minuscules ; « AM », « PF » restent des sigles
        return mot.lower() if cle in PETITS_MOTS else mot
    if cle in _COMMUNS or not _COMMUNS:
        return mot.lower()
    return mot[:1].upper() + mot[1:].lower()


NOMS_PROPRES_COMPOSES = ("Verrières-le-Buisson", "Monte Cristo", "Deux Rives", "Porte Océane", "Porte de DrômArdèche", "Convergence Garonne")


# Départements nommés sans code dans le titre, lus à la main : {(SIREN, référence): départements}. Le 23/12/2026, 42 titres
# sur 774 citaient un autre département que le leur ; 5 couvrent vraiment plusieurs départements, les autres sont des
# « lot », « Loire », « Rhône » d'un nom de lieu ou d'organisme.
ZONES_LUES = {
    # DIR Sud-Ouest, appel d'urgence : A68 (31, 81), A64 (31), tunnels de Foix (09) et de Saint-Béat (31), écrits dans 22-140373
    ("130001670", "2023170012079600"): ["31", "81", "09"],
    ("183400084", "2560176"): ["34", "30"],     # Crous : Montpellier et Nîmes, écrits dans le titre
    # CCI Occitanie, chauffage : lot 1 toute la région sauf Aveyron et Lozère, lot 2 ces deux-là (23-67535, contrôle n° 59)
    ("130022478", "20232023S1367200"): ["31", "09", "11", "30", "32", "34", "46", "65", "66", "81", "82"],
    ("130022478", "20232023S1367400"): ["12", "48"],
    ("362801011", "2022i6yp80000000"): ["54", "57"],      # Vivest : Saint-Avold, Forbach, Nancy (contrôle n° 49)
    ("775685316", "2771964"): ["81", "64", "12"],         # Sécurité sociale des mines : Tarn, Pyrénées-Atlantiques, Aveyron
    ("130029754", "20232023S2377000"): ["59", "62"],      # Université de Lille, « Bassin minier » : Arras, Douai, Valenciennes (23-102959)
    ("130029754", "20232023S2377200"): ["59", "62"],      # idem, « Littoral » : Gravelines, Outreau, Wimereux
    ("130029754", "2023S23772"): ["59", "62"],
    ("130001761", "2023130018359800"): ["30", "13", "34", "84"],     # DIR Méditerranée, district Rhône Cévennes : 4 zones dans 22-116640 (contrôle n° 77)
    ("130012354", "2023130018963500"): ["78", "91", "92", "93", "94", "95"],     # routes d'Île-de-France : lieu écrit dans 23-36842
    ("263400160", "20232023S0837200"): ["34", "12"],      # hôpitaux Est-Hérault et Sud-Aveyron (contrôle n° 56)
    ("160000170", "2023120008678300"): ["75", "78"],    # musées de France : « deux sites (Paris et Versailles) »
    ("305918732", "2023jsj5i0000000"): ["90", "70"],      # Neolia : idem, la source dit 67 (contrôle n° 48)
    ("305918732", "2021w9cju0000000"): ["90", "70"],      # Neolia : « Territoire de Belfort et Haute-Saône »
    ("305918732", "2023fl7iw0000000"): ["90", "70"],      # Neolia : idem, menuiserie (contrôle n° 61)
    ("305918732", "20236ru180000000"): ["90", "70"],      # Neolia : lieu « 90 ET 70 » dans la source
    ("436880520", "2023unugr0000000"): ["69", "01"],      # SDH : « Agence de Lyon, Rhône Ain »
}


def deps_contrat(c: dict) -> list:
    """Départements d'un contrat. Contrôle n° 33 : « départements de l'Isère (38) de la Savoie (73) et de la
    Haute-Savoie (74) » n'était rangé qu'en 69 (siège du SGAMI) ; « Ain (01) et Rhône (69) » qu'en 69. Seuls les
    codes écrits entre parenthèses comptent : derrière le nom du département qui leur correspond (« Isère (38) »),
    ou en liste d'au moins deux (« Paris Est (75, 77, 94) »). Un nom seul (« Nord », « Loire ») ne compte pas.
    Sans code lisible, le département de la source."""
    lue = ZONES_LUES.get(((c.get("acheteur_siret") or "")[:9], c.get("reference")))
    if lue:
        return list(lue)
    o = (c.get("objet") or "").replace("’", "'")
    trouves = []
    for m in re.finditer(r"\(((?:\d{2}|2A|2B|97\d)(?:\s*,\s*(?:\d{2}|2A|2B|97\d))*)\)", o):
        codes = re.findall(r"\d{2,3}|2A|2B", m.group(1))
        if len(codes) == 1:
            avant = sans_accent(o[max(0, m.start() - 30):m.start()]).lower().replace("-", " ")
            nom = sans_accent(DEPS.get(codes[0], "")).lower().replace("-", " ")
            if not nom or nom not in avant:
                continue
        trouves += [x for x in codes if x in DEPS and x not in trouves]
    return trouves or [c["dep"]]


def annees_du_titre(c: dict) -> tuple | None:
    """(début, fin) quand le titre annonce une dernière année plus tôt que la fin calculée. Contrôle n° 43 (Sèvre Loire
    Habitat, « années 2024/2026 », fin calculée 04/2027) : 4 contrats sur 791."""
    m = re.search(r"(?<!\d)(20[12]\d)\s*(?:/|-|–|à|au)\s*(20[23]\d)(?!\d)", c["objet"])
    return m.groups() if m and m.group(1) < m.group(2) < c["fin_estimee"][:4] else None


def fin_autre(c: dict) -> tuple | None:
    """(fin calculée, autre fin possible) quand la source donne deux durées pour le même contrat."""
    if not c.get("duree_autre"):
        return None
    f = datetime.fromisoformat(c["fin_estimee"])
    n = f.year * 12 + f.month - 1 + c["duree_autre"] - c["duree_mois"]
    return f"{f:%m/%Y}", f"{n % 12 + 1:02d}/{n // 12}"


def phrase_fin(fin: str) -> str:
    """Regard extérieur du 23/12 (menuisier) : le message affirmait à la mairie une date que la page dit estimée."""
    return f"devrait arriver à son terme vers {fin}, selon les données publiques. Pouvez-vous me confirmer la date ?"


def modele_message(objet: str, quelle: str, fin: str, de_metier: str) -> str:
    """Un seul message pour la fiche (rempli) et le guide (à trous). Regard extérieur du 23/12 (chauffagiste) :
    « deux messages différents, lequel j'envoie ? »"""
    return (f"Objet : prochaine consultation, {objet}\n\n"
            f"Bonjour,\n\n"
            f"Votre contrat « {objet} » ({quelle}) {phrase_fin(fin)}\n"
            f"Notre entreprise {de_metier}, [nom], est installée à [ville]. Nous aimerions être informés de la "
            f"prochaine consultation et savoir sur quelle plateforme vous la publierez.\n\n"
            f"Chantiers comparables : [chantier 1], [chantier 2].\n"
            f"Nous pouvons vous envoyer nos qualifications et notre attestation d'assurance.\n\n"
            f"Cordialement,\n[Nom, téléphone]")


def texte_message(c: dict) -> str:
    """Regard extérieur (22/12, couvreur du Calvados) : il partait sur la lettre générale du guide, à remplir à la
    main sur son téléphone. Le message est rempli avec ce contrat ; il ne reste que ce que nous ne savons pas."""
    signe = f"{datetime.fromisoformat(c['notifie_le']):%d/%m/%Y}"
    r = (c.get("reference") or "").strip()
    m = COURT[c["metier"]].lower()
    objet = c.get("objet_lisible") or propre(c["objet"])
    # regard extérieur du 26/12 (CNRS) : « Votre contrat « La consultation concerne la maintenance… » », « j'aurais l'air d'un robot »
    if (phrase := _A_POUR_OBJET.match(objet)) and len(objet) - phrase.end() > 20:
        objet = objet[phrase.end():].rstrip(" .")
        objet = _sans_articles(objet[:1].upper() + objet[1:])
    texte = modele_message(objet,
                           f"référence {r}, signé le {signe}" if len(r) >= 6 else f"signé le {signe}",
                           f"{datetime.fromisoformat(c['fin_estimee']):%m/%Y}",
                           f"d'{m}" if m[0] in "aeéiou" else f"de {m}")
    annees = annees_du_titre(c)
    if annees:      # la fiche dit de demander la date : le message la demande
        fin = phrase_fin(f"{datetime.fromisoformat(c['fin_estimee']):%m/%Y}")
        assert fin in texte
        texte = texte.replace(fin, f"couvre les années {annees[0]} à {annees[1]}. À quelle date se termine-t-il exactement ?")
    fin2 = fin_autre(c)
    if fin2 and not annees:      # la phrase sur les années du titre demande déjà la date exacte
        fin = phrase_fin(fin2[0])
        assert fin in texte
        texte = texte.replace(fin, f"arrive à son terme en {fin2[0]} ou en {fin2[1]}. Pouvez-vous me confirmer la date ?")
    return texte


AUTRES_CONTRATS = "Cet acheteur a d'autres contrats sur cette page : parlez-en dans le même coup de téléphone."


def quoi_dire(c: dict) -> str:
    """Regard extérieur du 23/12 (couvreur, Saumur) : « j'appelle, et je dis quoi ? » Le message écrit ne se lit pas
    à voix haute."""
    m, r = COURT[c["metier"]].lower(), (c.get("reference") or "").strip()
    de = f"d'{m}" if m[0] in "aeéiou" else f"de {m}"
    ref = f", référence {r}" if 6 <= len(r) <= 10 else ""       # « 20232023M0320000 » ne se dit pas à voix haute
    # regard extérieur (28/12, électricien, Nord) : « à l'accueil, on va me demander lequel ». Le titre, coupé au mot.
    objet = titre_clair(c.get("objet_lisible") or propre(c["objet"]))[0]
    def coupe(t, n):
        if len(t) <= n:
            return t
        t = re.sub(r"(?:[\s,;:.(–-]+(?:de|des|du|et|ou|les?|la|dans|en|à|au|aux|sur|par|pour|tous|[Ll]ot))*[\s,;:.(–-]*$", "", t[:n].rsplit(" ", 1)[0])
        return t + "…"
    # même jour (plombière, Rhône) : la phrase s'arrêtait avant « Lot 29 - plomberie chauffage VMC », son seul lot
    lots = [x.start() for x in re.finditer(r"\b[Ll]ot (?:n ?° ?)?\d", objet)]
    if len(objet) > 100 and lots and lots[-1] > 60:
        objet = coupe(objet[:lots[-1]].rstrip(" ,;:.-–("), 75) + ", " + coupe(objet[lots[-1]:], 80).replace("Lot", "lot", 1)
        objet = objet.replace("…, ", "… ")
    objet = coupe(objet, 150 if lots else 100)
    return (f'<details class="msg"><summary>Que dire au téléphone ?</summary><p class="modele">'
            f"« Bonjour, [nom], entreprise {de} à [ville]. Qui s'occupe de vos contrats {de} ? »\n\n"
            f"« Vous avez un contrat signé le {datetime.fromisoformat(c['notifie_le']):%d/%m/%Y}{esc(ref)} : {esc(objet.rstrip(' .'))}{'' if objet.endswith('…') else '.'} Quand se "
            "termine-t-il ? Comptez-vous le relancer, et sur quelle plateforme ? »\n\n"
            + ("" if (coordonnees_contrat(c) or {}).get("mel_avis") else
               "Demandez aussi un e-mail direct : vous y enverrez le message prêt, plus bas. ") +
            AUTRES_CONTRATS + "</p></details>")


def deja_ouvert(c: dict) -> bool:
    """L'appel d'offres qui remplace ce contrat est ouvert : on répond, on n'écrit plus pour « la prochaine
    consultation » (contrôle n° 37, Sénat)."""
    ao = c.get("appel_ouvert") or {}
    return bool(ao) and ao.get("sur", True) and (ao.get("date_limite") or "9")[:10] >= date.today().isoformat()


def avant_le(ao: dict, dep: str) -> str:
    """« avant le 07/01/2027 à 12h00 » : date limite d'une relance ouverte, à l'heure écrite par l'acheteur quand elle est connue.
    Pas outre-mer : l'heure écrite y est tantôt locale, tantôt celle de Paris."""
    if not ao.get("date_limite"):
        return ""
    jour = datetime.fromisoformat(ao["date_limite"])
    jour = jour.astimezone(ZoneInfo("Europe/Paris")) if jour.tzinfo else jour
    return f" avant le {jour:%d/%m/%Y}" + (f" à {ao['heure']}" if ao.get("heure") and dep not in FUSEAUX else "")


def message_pret(c: dict) -> str:
    if deja_ouvert(c):
        return ""
    texte = texte_message(c)
    co = coordonnees_contrat(c) or {}
    sans_mel = ("Nous n'avons pas d'e-mail pour cet acheteur : demandez-le d'abord au téléphone. " if co.get("telephone") and
                not mel_utile(co.get("courriel")) else "")
    return (f'<details class="msg"><summary>Lire ou copier le message prêt</summary>'
            # regard extérieur (29/12, Vaulx-en-Velin) : un message prêt, et aucun e-mail où l'envoyer
            f'<p class="source">{sans_mel}Complétez les mots entre [crochets] avant d\'envoyer.</p>'
            f'<p class="modele">{esc(texte)}</p>'
            f'<button type="button" class="copier">Copier le message</button> '
            f'<a href="guide.html#message">Conseils</a></details>')


# Rappel d'agenda (comparaison du 28/12 : « raison de revenir », 2 sur 5). Un fichier par contrat, sans e-mail ni compte. Sur les
# 13 contrats dont l'appel d'offres est déjà paru, il est sorti 2,5 à 12 mois avant la fin, 6,6 au milieu : d'où les 6 mois.
AGENDAS: dict = {}


def premiere_fin(c: dict) -> date:
    """La fin la plus proche quand deux sont possibles : années écrites dans le titre, ou deux durées publiées."""
    fin = date.fromisoformat(c["fin_estimee"][:10])
    if annees := annees_du_titre(c):
        fin = min(fin, date(int(annees[1]), 12, 31))
    n = fin.year * 12 + fin.month - 1 + min(0, (c.get("duree_autre") or c["duree_mois"]) - c["duree_mois"])
    return date(n // 12, n % 12 + 1, min(fin.day, 28))


def jour_du_rappel(c: dict) -> date:
    """Six mois avant la fin ou, s'il est trop tard, le début du mois suivant. Un jour ouvré."""
    fin = premiere_fin(c)
    n = fin.year * 12 + fin.month - 1 - 6
    auj = date.today()
    proche = auj.year * 12 + auj.month - 1 + (1 if auj.day <= 20 else 2)      # au moins dix jours devant soi
    n = max(n, proche)
    jour = date(n // 12, n % 12 + 1, 2)      # pas le 1er : janvier, mai et novembre sont fériés
    return jour + timedelta(days={5: 2, 6: 1}.get(jour.weekday(), 0))


def rappel_agenda(c: dict, titre: str, acheteur: str) -> str:
    """Lien vers le fichier agenda du contrat ; rien si l'appel d'offres est déjà ouvert (on répond) ou si la fin est trop proche
    (on appelle aujourd'hui) : on n'attend pas."""
    jour, ref = jour_du_rappel(c), c.get("reference") or ""
    if deja_ouvert(c) or (premiere_fin(c) - jour).days < 60:
        return ""
    cle = re.sub(r"[^a-z0-9]+", "-", f'{(c.get("acheteur_siret") or "")[:9]}-{ref}-{c["notifie_le"][:10]}-{c["metier"]}'.lower()).strip("-")
    # France Loire, État en Occitanie : plusieurs lots sous un seul numéro
    if ref in ("2024GPAT12300000", "2023PFRAOCC008") and (lot := re.search(r"\blot (\d[\d.]*)", c["objet"])):
        cle += "-lot-" + lot[1].replace(".", "-")
    tel = (coordonnees_contrat(c) or {}).get("telephone")
    notes = "\n".join(x for x in (
        f"Contrat : {titre}", f"Acheteur : {acheteur}", f"Fin estimée : vers {date.fromisoformat(c['fin_estimee'][:10]):%m/%Y}, à confirmer avec l'acheteur",
        f"Référence à citer : {ref}" if len(ref) >= 6 else "", f"Téléphone : {tel}" if tel else "",
        "Demandez si l'appel d'offres est paru, sinon quand il paraîtra et sur quel site.",
        f"Fiche : {BASE}/fin-{c['metier']}-{deps_contrat(c)[0]}.html") if x)
    AGENDAS.setdefault(cle, fichier_agenda(cle, jour, f"Appeler {acheteur} : contrat bientôt fini", notes))
    # même regard : « j'appelle maintenant, comme dit le haut de page, ou j'attends avril ? » Le rappel vient après l'appel.
    six = (premiere_fin(c) - jour).days > 170
    return (f'<p class="rappel">{"Déjà appelé" if tel else "Déjà écrit"} ? <a href="agenda/{cle}.ics">Mettre un rappel dans mon agenda</a> : le {jour:%d/%m/%Y}'
            f'{", six mois avant la fin" if six else ""}, pour voir si l\'appel d\'offres est paru.</p>')


def rappel_page(metier: str, dep: str, fin: bool) -> str:
    """« Rien ne me dit quand repasser » (deux regards extérieurs le 31/12/2026). Un rappel qui se répète dans l'agenda du visiteur, sans
    compte ni e-mail. Appels d'offres : un lundi sur deux (1 882 avis mesurés : 34 jours pour répondre au milieu, plus de 21 pour 9 sur 10).
    Contrats : le premier lundi du mois."""
    auj = date.today()
    lundi = auj + timedelta(days=7 - auj.weekday())
    if fin:
        mois = auj.year * 12 + auj.month
        premier = date(mois // 12, mois % 12 + 1, 1)
        lundi = premier + timedelta(days=-premier.weekday() % 7)
    f = f"{'fin-' if fin else ''}{metier}-{dep}"
    quoi = "les contrats à renouveler" if fin else "les appels d'offres"
    AGENDAS.setdefault(f"page-{f}", fichier_agenda(
        f"page-{f}", lundi, f"Lotavis : {quoi}, {COURT[metier].lower()}, {dep_nom(dep)}", f"Voir ce qui est nouveau : {BASE}/{f}.html",
        "FREQ=MONTHLY;BYDAY=1MO" if fin else "FREQ=WEEKLY;INTERVAL=2;BYDAY=MO"))
    return (f'<p class="rappel" id="rappel">Cette liste est refaite chaque jour. Pour penser à repasser : <a href="agenda/page-{f}.ics">un rappel dans mon agenda</a>, '
            f'{"le premier lundi du mois" if fin else "un lundi sur deux"}. Sans compte ni e-mail.</p>')


def fichier_agenda(cle: str, jour: date, resume: str, notes: str, repete: str = "") -> bytes:
    """Fichier iCalendar (RFC 5545) : lignes de 75 octets au plus, fins de ligne CRLF, virgules et points-virgules protégés."""
    def dit(x):
        return x.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")
    out = []
    for ligne in ("BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Lotavis//Rappel//FR", "BEGIN:VEVENT", f"UID:{cle}@lotavis",
                  "DTSTAMP:20261228T000000Z", f"DTSTART;VALUE=DATE:{jour:%Y%m%d}", f"DTEND;VALUE=DATE:{jour + timedelta(days=1):%Y%m%d}",
                  *([f"RRULE:{repete}"] if repete else []),
                  f"SUMMARY:{dit(resume)}", f"DESCRIPTION:{dit(notes)}", "BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{dit(resume)}",
                  "TRIGGER:PT9H", "END:VALARM", "END:VEVENT", "END:VCALENDAR"):
        morceau = ""
        for lettre in ligne:
            if len((morceau + lettre).encode()) > 74:
                out.append(morceau)
                morceau = " "
            morceau += lettre
        out.append(morceau)
    return ("\r\n".join(out) + "\r\n").encode()


# Fautes de frappe recopiées des avis (regard extérieur du 24/12 : « textes mal relus »). Trouvées en comparant chaque mot
# rare des fiches aux mots fréquents, puis relues une par une.
FAUTES = {"focntionnement": "fonctionnement", "plublic": "public", "industtriel": "industriel", "chmabres": "chambres", "aluminuim": "aluminium", "aluminum": "aluminium", "batiement": "bâtiment", "bâtiement": "bâtiment",
          "bâtimiments": "bâtiments", "batimiments": "bâtiments", "cimatisation": "climatisation",
          "climatisaiton": "climatisation", "extention": "extension", "maintenace": "maintenance",
          "ventilaiton": "ventilation", "revêtemets": "revêtements", "ravaux": "travaux",
          "chaudiéres": "chaudières", "côtentin": "Cotentin", "de allier": "de l'Allier", "marchés susbsequent": "marchés subséquents"}        # contrôle n° 64
FAUTES_RE = re.compile(r"\b(?:" + "|".join(FAUTES) + r")\b", re.I)


def sans_faute(t: str) -> str:
    def juste(m):
        mot, v = m.group(0), FAUTES[m.group(0).lower()]
        return v.upper() if mot.isupper() else v.capitalize() if mot[0].isupper() else v
    return FAUTES_RE.sub(juste, t)


def propre(texte: str, maxi: int = 300) -> str:
    """Rend un intitulé administratif lisible : plus de MAJUSCULES ni de tirets bas, coupé au mot."""
    # \x91, \x92, \x19 : apostrophes mal encodées. Les autres caractères invisibles (trait d'union
    # conditionnel, espace sans chasse) sont retirés, pas changés en apostrophe.
    t = "".join("'" if c in "\x91\x92\x19" else " " if c in "\n\t\r" else ""
                if unicodedata.category(c) in ("Cc", "Cf") else c for c in (texte or ""))
    t = " ".join(t.replace("_", " ").split())
    lettres = [c for c in t if c.isalpha()]
    tout = bool(lettres) and sum(c.isupper() for c in lettres) / len(lettres) > 0.6
    # Texte tout en capitales : chaque mot est relu. Texte mixte : seuls les mots de 4 lettres ou plus
    # écrits en capitales le sont (les sigles courts restent).
    t = re.sub(r"[A-ZÀ-Ý]{2,}" if tout else r"(?<![A-Za-zÀ-ÿ])[A-ZÀ-Ý]{4,}(?![A-Za-zÀ-ÿ])",
               lambda m: _baisser(m.group(0)), t)
    if tout:
        t = re.sub(r"(?<![A-Za-zÀ-ÿ])([DLNSJ])(?=['’])", lambda m: m.group(1).lower(), t)
    else:
        t = re.sub(r"\b([DL])(?=['’][a-zà-ÿ])", lambda m: m.group(1).lower(), t)
        t = re.sub(r"(?<=\s)(ET|OU|DE|DES|DU|LA|LE|LES|AU|AUX|EN|SUR|POUR|PAR|UN|UNE)(?=\s)", lambda m: m.group(0).lower(), t)
    mots = re.findall(r"[A-Za-zÀ-ÿ]{4,}", t)
    if len(mots) >= 4 and sum(w[0].isupper() for w in mots) / len(mots) > 0.7:
        # « Marché Public De Travaux De Rénovation » : les mots communs et les petits mots redescendent
        _baisser("x")
        t = re.sub(r"(?<![A-Za-zÀ-ÿ'’])[A-ZÀ-Ý][a-zà-ÿ]+", lambda m: m.group(0).lower()
                   if sans_accent(m.group(0)).lower() in _COMMUNS | PETITS_MOTS and sans_accent(m.group(0)).lower() not in _CASSE
                   else m.group(0), t)
        # contrôle n° 34 : « Propriété de Monte Cristo » → « monte Cristo ». Une règle générale (mot courant suivi d'un
        # nom propre) changeait 125 textes, surtout à tort (« Communauté de Communes ») : table des noms relevés.
        for nom in NOMS_PROPRES_COMPOSES:
            t = re.sub(re.escape(nom), nom, t, flags=re.I)
        t = re.sub(r"\b([DL])(?=['’])", lambda m: m.group(1).lower(), t)
    t = sans_faute(t)
    t = re.sub(r"\bPuy[ -]l['’][ée]v[êèe]que\b", "Puy-l'Évêque", t, flags=re.I)      # 26-118798, 26-107237
    t = t[:1].upper() + t[1:]
    return couper(t, maxi)


def couper(t: str, maxi: int) -> str:
    """Raccourcit sans perdre la fin : dans un objet long, le lot et le lieu sont écrits en dernier
    (« … en Occitanie - Gard : Étanchéité »). On garde le début, puis « … », puis ce dernier morceau."""
    if len(t) <= maxi:
        return t
    morceaux = list(re.finditer(r"\s[-–/:]\s|\s*/\s*(?=lot\b)|[,.;]?\s+(?=lot\s*n?°?\s*\d)", t, re.I))
    queues = [q for q in (t[m.end():].strip(" -–/:,;") for m in reversed(morceaux)) if 4 <= len(q) <= maxi // 2]
    # De préférence le morceau qui commence par « Lot » ; sinon le plus court qui dise quelque chose.
    fin = next((q for q in queues if re.match(r"lot\b", q, re.I)), "") \
        or next((q for q in queues if len(q) >= 12), "") or (queues[0] if queues else "")
    # La source répète parfois le début à la fin (« LOT 1 : Secteur X - … LOT 1 : Secteur X ») : la fin
    # n'apprend alors rien, on garde plus de début.
    if fin and sans_accent(fin).lower()[:15] in sans_accent(t[:maxi]).lower():
        fin = ""
    if len(set(re.findall(r"lot\s*n?°?\s*0*(\d+)", t, re.I))) > 1:   # une liste de lots : la fin n'est qu'un lot parmi d'autres
        fin = ""
    tete = t[:maxi - len(fin) - (2 if fin else 0)].rsplit(" ", 1)[0].rstrip(" ,;:-–/'’")
    return f"{tete}… {fin}" if fin else tete + "…"


REGIONS = ["Auvergne-Rhône-Alpes", "Bourgogne-Franche-Comté", "Bretagne", "Centre-Val de Loire", "Grand Est",
           "Hauts-de-France", "Île-de-France", "Normandie", "Nouvelle-Aquitaine", "Occitanie", "Pays de la Loire",
           "Provence-Alpes-Côte d'Azur", "La Réunion", "Guadeloupe", "Martinique", "Guyane", "Mayotte"]
# Régions, et départements dont le nom a plusieurs mots (« Puy-de-Dôme ») : aucun risque de nom commun.
_LIEUX = {re.sub(r"[\s-]+", " ", sans_accent(n).lower()): n
          for n in REGIONS + [d for d in DEPS.values() if re.search(r"[\s-]", d)]}
_NOMS_LIEUX = re.compile(r"(?<![a-z])(?:" + "|".join(
    r"[\s-]+".join(re.escape(x) for x in k.split()) for k in sorted(_LIEUX, key=len, reverse=True)) + r")(?![a-z])")


def noms_lieux(t: str) -> str:
    """« puy de dôme » → « Puy-de-Dôme », « grand est » → « Grand Est »."""
    plat = sans_accent(t).lower()
    if len(plat) != len(t):
        return t
    out, i = [], 0
    for m in _NOMS_LIEUX.finditer(plat):
        out += [t[i:m.start()], _LIEUX[re.sub(r"[\s-]+", " ", m.group(0))]]
        i = m.end()
    return "".join(out) + t[i:]
_CASSE = None


_SIGLES_LUS = re.compile(r"\b(?:Chan|Cma|Epms|Arac|Uer|Pmpp|Sebl|Cavp|Stfr|Cnea|Semec|Chbt|Ngap|Aml|Aelb|Sagpc|Chdlc|Psvl|Mci|Tdlh|"
                         r"Siemp|Cerp|Aooe|Chlv|Ghh|Driea|Macte|Dgeep|Chisc|Gbat|Pss|Cosor|Cpes|Siel|Etfe|Esh|Gs|Madd|"
                         r"Cvps|Oph|Btc|Eppcm|fjt)\b")      # relevés sur toutes les fiches le 01/01/2027


def casse(t: str) -> str:
    """Rend leur majuscule aux noms propres et leurs capitales aux sigles (table apprise par casse_source.py).
    Ne touche qu'aux mots écrits tout en minuscules, ou aux sigles écrits « Sdis »."""
    global _CASSE
    if _CASSE is None:
        f = Path(__file__).parent / "casse_table.json"
        _CASSE = json.loads(f.read_text()) if f.exists() else {}

    def un(m):
        mot = m.group(0)
        forme = _CASSE.get(sans_accent(mot).lower())
        if not forme:
            return mot
        if forme.isupper():
            return forme if not mot.isupper() and len(mot) == len(forme) else mot
        if sum(c.isupper() for c in forme) >= 2 and not mot.isupper():      # « Ddfip » → « DDFiP »
            return forme
        return forme if mot.islower() and sans_accent(forme).lower() == sans_accent(mot).lower() else mot
    t = re.sub(r"[A-Za-zÀ-ÖØ-öø-ÿ]{3,}", un, t)
    # contrôle n° 50 : « bois-Colombes », « bras-Panon », « ventilations-Lot 2 »
    t = re.sub(r"(?<=[a-zà-ÿ]{4})-(?=Lots? )", " - ", t)
    t = re.sub(r"\b(Saint|Sainte)-([a-zà-ÿ])", lambda m: f"{m.group(1)}-{m.group(2).upper()}", t)      # « Saint-mihiel »
    # contrôle n° 57 : « Sites de la Cma », « bâtiments du Min d'Angers ». Relevé sur toutes les fiches, formes exactes.
    t = _SIGLES_LUS.sub(lambda m: m.group(0).upper(), t)
    t = re.sub(r"\bdu Min (?=d['’])", "du MIN ", t)
    t = re.sub(r"\bGpt de commandes\b", "Groupement de commandes", t)
    t = re.sub(r"\bdu [Ss]is (?=du |de |d['’])", "du SIS ", t)      # service d'incendie et de secours ; « bâtiment sis 20 rue » reste
    t = re.sub(r"\bà les[- ]Clayes-sous-[bB]ois\b", "aux Clayes-sous-Bois", t)
    return re.sub(r"\b(bois(?=-Colombes)|bras(?=-Panon)|quimper(?=-Cornouaille)|est(?=-Hérault))",
                  lambda m: m.group(0).capitalize(), t)


SIGLES = {"tgbt", "vmc", "cvc", "ssi", "gtb", "gtc", "cta", "ecs", "pmr", "erp", "sdis", "ccas", "chu", "hlm",
          "caf", "cpam", "pmi", "ehpad", "cci", "ght", "oph", "crous", "sncf", "ratp", "led", "pvc", "bt", "hta"}


def sans_code(t: str) -> str:
    """« LAX2023-02 - Marché d'entretien… » → « Marché d'entretien… ». Le code interne de l'acheteur, en tête,
    ne dit rien à l'artisan ; la référence à citer est affichée plus bas."""
    # un à cinq morceaux « de code » (un chiffre dedans, ou 2 à 5 capitales), puis un tiret ou deux-points…
    m = re.match(r"^\(?(?:(?:[\w./-]*\d[\w./-]*|[A-Z]{2,5}|à)\s+){0,5}[\w./-]*\d[\w./-]*\)?\s*[-–:_]\s*(?=[A-Za-zÀ-ÿ])", t) \
        or re.match(r"^\(?(?:[A-Za-z]{1,6}[ .]?)?[\w./]*\d[\w./-]*\)?\s*[-–:_]\s*(?=[A-Za-zÀ-ÿ])", t) \
        or re.match(r"^[A-Za-z]{0,4}\d{4,}[A-Za-z0-9-]*\s+(?:[A-Z0-9]{2,5}\d\s+)?(?=[A-ZÀ-Ý]?[a-zà-ÿ]{3})", t)   # … ou rien : « 2022F17 Accord-cadre »
    if m and not re.match(r"(?i)(lots?|tranche|phase|secteur|b[aâ]t|zone|n°)", t) and len(t) - m.end() >= 15:
        t = t[m.end():]
        t = t[:1].upper() + t[1:]
    return t


_LETTRE = r"(?:b[aâ]timents?|bat|lots?|tranches?|zones?|types?|cat[ée]gories?|phases?|classes?|secteurs?|blocs?|ailes?|halls?|niveaux?|sites?|groupes?|n°|option|variante|annexe|vitamine|h[ée]patite|il|elle|on|qui|y|n['’]y)"


def a_accent(t: str) -> str:
    """Dans un objet de marché, « a » seul entre deux mots est presque toujours « à » (« marot a Rouen »).
    Sauf la lettre qui désigne un bâtiment ou un lot (« Bâtiment A », « lots A et B »)."""
    def un(m):
        avant = t[max(0, m.start() - 14):m.start()].lower()
        # « lot 13 A CVC » : la lettre du lot ; « lots n° 1 A 9 » : un vrai « à »
        if re.search(r"(?<![a-zà-ÿ])" + _LETTRE + (r"\s*$" if t[m.end():].lstrip()[:1].isdigit() else r"(?:\s*\d+)?\s*$"), avant):
            return m.group(0)
        # contrôle n° 42 (Limoges) : « bâtiment du Forum A … bâtiment Forum B », le même mot porte une autre lettre
        mot = re.search(r"([A-Za-zÀ-ÿ]{3,})\s*$", t[:m.start()])
        if m.group(0) == "A" and mot and re.search(rf"\b{mot.group(1)}\s+[B-H]\b", t):
            return m.group(0)
        return "à"
    return re.sub(r"(?<=[a-zà-ÿ0-9)] )[aA](?= (?!et |ou |pour |été |lieu |fait |pu |dû |vocation |[a-zA-Z]\b)[A-Za-zÀ-ÿ0-9])", un, t)


_ABREV = {"trv": "travaux", "tvx": "travaux", "entre": "entretien", "entr": "entretien", "maint": "maintenance",
          "renovat": "rénovation", "renov": "rénovation", "amenag": "aménagement", "ens": "ensembles",
          "ouvr": "ouvrages", "batis": "bâtis", "bat": "bâtiments", "inst": "installations", "equip": "équipements"}


def abreviations(t: str) -> str:
    """« TRV ENTRE.DE MAINT.RENOVAT.AMENAG.ENS. » (contrôle n° 21, une fiche sur 828) → mots entiers.
    Seulement si l'objet aligne au moins deux abréviations collées par un point : ailleurs « bat » ou « ens »
    peuvent être autre chose."""
    if len(re.findall(r"\b[A-Za-zÀ-ÿ]{2,}\.(?=[A-Za-zÀ-ÿ])", t)) < 2:
        return t
    def mot(m):
        cle = plat(m.group(1))
        return _ABREV.get(cle, m.group(1))
    t = re.sub(r"\b([A-Za-zÀ-ÿ]{2,})\b", mot, t)
    t = re.sub(r"\s*\.\s*(?=[A-Za-zÀ-ÿ])", ", ", t.lower()).rstrip(". ")
    t = re.sub(r"\bentretien, de\b", "d'entretien, de", t)
    return t[:1].upper() + t[1:]


_ABREV_SURES = [(r"\bmaint\b\.?", "maintenance"), (r"\b(trx|tvx|trv)\b\.?", "travaux"),
                (r"\b(eqpts|equipts|eqpt|[ée]qts)\b\.?", "équipements"), (r"\bprest(a)?\b\.?", "prestations"),
                (r"\bmodif\b\.?", "modification"), (r"\br[ée]gul\b\.?", "régulation"), (r"\bbats\b\.?", "bâtiments"),
                (r"\bexploit(?= et\b)", "exploitation"), (r"\bequip(?= scolaires)", "équipements"),
                (r"\btx(?= d[e'’])", "travaux"), (r"(?<=[ée]quipements )elec\b", "électriques"),
                # SYANE (contrôle n° 30) : « maintenance et GER EP » = gros entretien et renouvellement de l'éclairage public
                (r"\bGER EP\b", "gros entretien et renouvellement de l'éclairage public"),
                # regard extérieur 22/12 : « ECS », « G.E.R. » non compris (39 et 1 objets ; tous en chauffage)
                (r"\bECS\b", "eau chaude sanitaire"), (r"\bG\.E\.R\.?(?=\W|$)", "gros entretien et renouvellement")]


def abreviations_sures(t: str) -> str:
    """« Prest entretien maint et modif … régul trafic » (contrôle n° 29, 12 fiches) : abréviations qui ne veulent
    rien dire d'autre. « BAT A0 », « MOE », « EXPLOIT-MARCHE » restent (bâtiment A0, maîtrise d'œuvre, code)."""
    t = re.sub(r",(?=[A-Za-zÀ-ÿ]{3})", ", ", t)                       # « entretien,travaux »
    # en capitales seulement si tout l'objet l'est : « chauffage, d'ECS » → « d'eau chaude sanitaire », pas « d'EAU »
    tout_cap = t.isupper()
    t = re.sub(r"(?i)(eau chaude sanitaire)\s*\(\s*ECS\s*\)", r"\1", t)      # « eau chaude sanitaire (ECS) »
    t = re.sub(r"(?i)(renouvellement)\s*\(\s*G\.?E\.?R\.?\s*\)", r"\1", t)  # « gros entretien renouvellement (G.E.R.) »
    for motif, mot in _ABREV_SURES:
        t = re.sub(motif, lambda m: mot.upper() if tout_cap and len(m.group(0)) > 1 else mot, t, flags=re.I)
    return t


# Mots entiers des objets, pour reconnaître un mot coupé par la source (« site de la Mét », « toitures terrass ») : contrôle n° 49.
MOTS_ENTIERS: set = set()


def objet_lisible(texte: str, table: dict, maxi: int = 300, decp: bool = False) -> str:
    """Objet relu : entités et balises HTML retirées, apostrophes réparées, accents remis, sigles en capitales."""
    t = html.unescape(html.unescape(texte or ""))
    t = re.sub(r"<[^>]{0,20}>", " ", t)
    t = re.sub(r"(?:&|(?<=[ldLD])et)?#8217[,;]?", "'", t)              # « let#8217,agence » = « l&#8217;agence »
    # contrats aux codes larges (24/12/2026) : « menuiserie et#8211, hygiène », « terrassesnnLa consultation est divisée »,
    # « quincailleries. nPhase 1 Candidatures. », objet répété après « La présente consultation concerne », sigles internes.
    t = re.sub(r"\s*(?:&|et)#8211[,;]?", " –", t)
    avant = t
    t = re.sub(r"\.?\s*n{1,2}(?:La consultation est divisée|Phase \d).*$", "", t)
    t = re.sub(r"(?<=\w{4}[ )])- La présente consultation concerne un marché de .*$", "", t)
    t = re.sub(r"\s*\(Montant annuel forfaitaire.*$", "", t)
    if t != avant:                       # la fin coupée par la source vient d'être retirée : le reste est entier
        decp = False
    t = re.sub(r"^AO (?=Maintenance)", "", t)
    # contrôle n° 64 : « 26MC0393AOO_ MAINTENANCE… (AML/VF) », « 26NOVO25 CONSTRUCTION… » (référence et initiales internes)
    t = re.sub(r"^\s*\d\d[A-Z]{2,}\d{2,}[A-Z]*_?\s+(?=[A-ZÀ-Ý]{4,})", "", t)
    t = re.sub(r"\s*\(AML/VF\)\s*$", "", t)
    t = re.sub(r"(?<=\(\d\d\))\.(?=[A-Z])", ". ", t)       # contrôle n° 63 : « Cherbourg (50).Ensemble de bureaux »
    t = re.sub(r'^CVC_4_ARA_2023 - Maintenance/Exploitation CVC "services" du ',
               "Chauffage, ventilation et climatisation des services de l'État : maintenance et exploitation, ", t)
    t = re.sub(r"^CVC_4_ARA_2023 - Maintenance/Exploitation CVC des logements de Gendarmerie du ",
               "Chauffage, ventilation et climatisation des logements de gendarmerie : maintenance et exploitation, ", t)
    t = re.sub(r"\bEntrtetien\b", "Entretien", t)
    t = re.sub(r"(?<=\w) +,(?= )", ",", t)                # Toulon Habitat : « toitures terrasses , des couvertures »
    t = re.sub(r"\bdes installation\s*$", "des installations", t)          # LMH, 5 contrats : « garantie totale des installation »
    t = re.sub(r"[ .]*(?:Les prestations sont les suivantes\s*:\s*){2,}.*$", "", t, flags=re.S)     # Lille, Pont de Bois : la liste est coupée
    t = re.sub(r"(?i)\b(vent)ill(ation)", r"\1il\2", t)
    t = re.sub(r"(?<=[A-Za-zÀ-ÿ])\?(?=[A-Za-zÀ-ÿ])", "'", t)          # « D?ENTRETIEN »
    # contrôle n° 33 : « terrassesAccord-cadre », « d'AzurTravaux », « DrômArdèche » (retour à la ligne perdu).
    # Pas dans un code (« 2021-MaintClim-00 », « BAMAC-2026-353-TravauxChevaleret ») : précédé d'un tiret, on laisse.
    t = re.sub(r"(?<![\w-])(?!DrômArdèche)([A-Za-zÀ-ÿ]*[a-zà-ÿ]{3})(?=[A-ZÀ-Ý][a-zà-ÿ]{3,})", r"\1 ", t)  # nom officiel
    t = re.sub(r"(?i)^(.{20,}?)\s+\1$", r"\1", t.strip())      # « … Côte d'Azur Travaux … Côte d'Azur » (Nice, répété)
    # contrôle n° 34 : deux lignes de la source collées (« … commune de Dardilly Travaux 2024-2027 », « … Fécamp
    # Relance de la précédente consultation ») : un tiret les sépare. Pas après un article (« des Travaux »).
    t = re.sub(r"^Marchés? publics? de travaux allotis\s+", "", t, flags=re.I)
    t = re.sub(r"^(Relance|Accord-cadre) (?=(?:Travaux|Marché)\b)", r"\1 : ", t)
    t = re.sub(r"(?<=[A-Za-zÀ-ÿ]{3})(?<!ème)(?<!eme)(?<!\bdes)(?<!\bles)(?<!\baux)(?<!\btype)(?<!\bGros)(?<!\bgros)"
               r" (?=(?:Relance|Travaux|Marché|Accord-cadre|Réfection)\b(?! [A-ZÀ-Ý]))", " - ", t)
    # « AO/PA N°26126 : », « AOO n° 11/2023-Gestion… », « PA N°26165 : » : numéro de procédure en tête (n° 33)
    t = re.sub(r"^\s*(?:AO|AOO|AOR|AO/PA|PA|MAPA)\s*n\s*°\s*[\d/.-]*\d\s*[:–-]?\s*", "", t, flags=re.I)
    # regard extérieur (22/12) : « D 6 - Petits travaux… », « Lot 19 - E4 - Maintenance… », « … - Lot 20 – E6 » :
    # code interne de l'acheteur (une lettre et un chiffre) qui ne dit rien à l'artisan. Le numéro de lot reste.
    t = re.sub(r"^((?i:Lot)\s*\d+)\s*[-–]\s*[A-H]\s?\d\s*[-–:]\s*", r"\1 : ", t)
    t = re.sub(r"^[A-H]\s?\d\s*[-–]\s+(?=[A-ZÀ-Ý][A-Za-zà-ÿ]{3})", "", t)
    t = re.sub(r"(\b(?i:Lot)\s*\d+)\s*[-–]\s*[A-H]\s?\d\s*(?:[-–]\s*)?$", r"\1", t)
    t = abreviations(t)
    t = abreviations_sures(t)
    # « d entretien » → « d'entretien », mais pas « Bâtiment D et E » ni « Lot L Électricité »
    majuscules = t.upper() == t
    t = re.sub(r"\b([dl]|[DL](?=.)) (?!(?:et|ou|ET|OU)\b)(?=[aeiouyéèêhAEIOUYÉÈH])",
               lambda m: m.group(1) + "'" if m.group(1).islower() or majuscules else m.group(0), t)
    # « relatif a la réalisation », « a bons de commande » : dans un objet de marché, « a » seul est « à »
    t = " ".join(t.replace("á", "à").replace("Á", "À").split())
    # consignes de la consultation passée (« Visite obligatoire : demande par mail : x@y.fr ») et adresses
    t = re.sub(r"\s*[-–:]?\s*(?:demande par mail\s*:?\s*)?[\w.+-]+@[\w-]+(?:\.[\w-]+)+", "", t, flags=re.I)
    t = re.sub(r"\s*[-–]?\s*visite[s]? (?:obligatoire|sur site|conseill[ée]e)[^-–]*?(?=\s[-–]\s|$)", "", t, flags=re.I)
    t = re.sub(r"^\s*[-–]\s*", "", t)
    t = re.sub(r"\s+[-–]\s+[-–]\s+", " - ", t)                        # « … du CNED - - Site du Cned de Lille »
    t = re.sub(r"^(?:le pr[ée]sent (?:march[ée]|accord[- ]cadre|contrat)|la pr[ée]sente (?:consultation|proc[ée]dure))"
               r"(?: public)? (?:a pour objet|concerne|porte sur|est relati(?:f|ve) [àa])\s*:?\s*"
               r"(?:(?:la|le|les|des|une?) |l['’ ]|d['’])?", "", t, flags=re.I)
    # « … Glaine-Montaigut Prestations supplémentaires éventuelles (PSE). » (contrôle n° 31) : mention de procédure
    t = re.sub(r"[\s.:;,-]*prestations? suppl[ée]mentaires? [ée]ventuelles?(?:\s*\(PSE\))?\.?\s*$", "", t, flags=re.I)
    t = re.sub(r"^ACBC\b[ :-]*", "Accord-cadre à bons de commande : ", t)
    t = re.sub(r"^AC\b[ :-]*(?=(pour|de|d'|à|relatif)\b)", "Accord-cadre ", t, flags=re.I)
    t = re.sub(r"^AC\b[ :-]*(?=[a-zA-ZÀ-ÿ])", "Accord-cadre : ", t)
    t = t[:1].upper() + t[1:]
    # (ancienne règle retirée au contrôle n° 27 : elle ôtait le dernier mot, souvent entier : « personnes [âgées] ».
    # La coupure de la source est signalée plus bas, mot gardé.)
    t = propre(corriger(t, table), 10_000).rstrip(" -–/:,;")
    t = a_accent(t).replace("?uvre", "œuvre")
    t = re.sub(r"(?<=[a-zà-ÿ] )À(?= [A-ZÀ-Ý]?[a-zà-ÿ])", "à", t)                    # « Polytech À Angers »
    t = re.sub(r"(?<=[a-zà-ÿ]-)(SUR|SOUS|EN|LES|LE|LA|DE|DU|DES)(?=-)", lambda m: m.group(1).lower(), t)
    t = re.sub(r"\b(de|et|à|sur|pour|par|dans) ([LD]) (?=[AEIOUYÉÈH])",
               lambda m: f"{m.group(1)} {m.group(2).lower()}'", t)
    t = sans_code(t)
    # chaîne de codes internes : « Marché -Mise au point 23U055-23C077-23S018-23E013- Travaux… » (n° 18)
    t = re.sub(r"^.{0,30}?(?:\b\d{2}[A-Z]\d{3}\b\s*-?\s*){2,}", "", t).lstrip(" -–:")
    t = re.sub(r"(?<=\d) \? (?=[a-zà-ÿ])", " - ", t)                 # « lot 29 ? plomberie »
    t = noms_lieux(casse(t))
    t = a_grave(t)
    # Contrôle n° 25 : la source coupe l'objet vers 255 octets (« … P0 et P1-P2 t », « des menuise »). On ne sait
    # pas si le dernier mot est entier : on le garde et on signale la coupure par « … » avant `couper`.
    # Et à 100 caractères tout juste (« … ET D’AME », « SUR LE PATRI », contrôle n° 26) : 9 objets, au moins 4 coupés.
    # Seulement pour les contrats (DECP) : un objet BOAMP de 100 caractères n'est pas coupé (« … - 2 Lots », contrôle
    # n° 31), et un objet BOAMP coupé est déjà remplacé par l'intitulé complet (`_objet_complet`).
    # Et à 196 octets, sur « … terrassesAccord-cadre à » (Trets, contrôle n° 33) : un objet qui finit sur un mot
    # outil est coupé, quelle que soit sa longueur (1 objet de plus sur tout le fichier).
    # Contrôle n° 55 : 63 titres finissaient par « … », 9 sans être coupés (plus de 257 signes, guillemet fermant, lot entier).
    if decp and (len((texte or "").encode()) >= 250 and len(texte or "") <= 257
                 and not re.search(r"(?i)installations (?:collectives tertiaires|pour logements individuels)$", texte.strip())
                 or len(texte or "") == 100
                 or re.search(r"(?i)\s(à|de|du|des|la|le|les|et|pour|en|sur|aux|au|par|avec)$", (texte or "").strip())) \
            and not re.search(r"[.)!»”\"…]\s*$", t):
        t = re.sub(r"\s+[a-zà-ÿ]{1,2}$", "", t)     # « Le lot 2 c » (contrôle n° 28) : un reste de mot, sans sens
        fin = re.search(r"[A-Za-zÀ-ÿ]+$", t)
        # début d'un mot connu, sans en être un : « terrass ». Un nom entier mais inconnu (« Morlaix ») reste.
        if fin and fin.group(0).lower() not in MOTS_ENTIERS \
                and any(m.startswith(fin.group(0).lower()) for m in MOTS_ENTIERS):
            t = t[:fin.start()].rstrip()
        t = t.rstrip(" ,;:-–/'’") + "…"
    t = re.sub(r"(?<=\b[dlDL]['’])Une?\b", lambda m: m.group(0).lower(), t)   # « modification d'Un bâtiment »
    t = re.sub(r"^[A-H]\s?\d\s*[-–]\s+(?=[A-ZÀ-Ý][A-Za-zà-ÿ]{3})", "", t)   # « 16 - D 6 - Petits… » : « 16 - » retiré plus haut
    t = re.sub(r"^(?i:exploit)-(?=marchés?\b)", "", t)   # contrôle n° 35 : « EXPLOIT-MARCHE » (code de la Régie Parcs d'Azur)
    t = t[:1].upper() + t[1:]
    t = couper(t, maxi)
    if t.count(")") > t.count("("):                    # la coupe a laissé une parenthèse fermante seule
        t = t[::-1].replace(")", "", t.count(")") - t.count("("))[::-1].rstrip(" -–:,;")
    if t.count("(") > t.count(")") and not t.endswith("…"):   # parenthèse jamais fermée dans la source
        t = t.rstrip(" -–:,;") + ")"
    return re.sub(r"[A-Za-zÀ-ÿ]+", lambda m: m.group(0).upper() if m.group(0).lower() in SIGLES else m.group(0), t)


_LIEN = (r"(?:(?:est |sont )?relati(?:f|ve)s?(?: à l['’]|(?: à la| aux?| à des| à) )|concernant (?:l['’]|(?:la|le|les) )?|pour (?:l['’]|(?:la|le|les|des) )?"
         r"|de (?:la |l['’])?|d['’]|des |du )")
_CADRE = re.compile(
    r"(?i)^(?:march[ée] )?(?:d['’])?accord[- ]cadre(?: composite)?(?:,? (?:mono|multi)[- ]attributaires?)?(?: à bons? de commandes?)?"
    r"(?:,? (?:mono|multi)[- ]attributaires?,?)?(?: (?:et )?à marchés subséquents(?: (?:mono|multi)[- ]attributaires?)?)?"
    r"(?: sur bordereaux? de prix unitaires?)?,?(?: ?[:–-] ?(?:pour (?:l['’]|(?:la|le|les|des) ))?| " + _LIEN + r"| (?=travaux\b|entretien\b))")
_FORMULES = [re.compile("(?i)^" + f) for f in (
    r"march[ée] de travaux sous forme d['’]un accord[- ]cadre (?:multi|mono)[- ]attributaire à bons de commande ayant pour objet (?:l['’]|(?:la|le|les|des) )",
    r"avis de publicité (?:mapa )?(?:de |pour )?(?:la |le |les |l['’])?",
    r"(?:(?:le présent|le|ce) march[ée]|la (?:présente )?consultation|(?:l['’]|le présent )accord[- ]cadre(?: à bons de commande)?|(?:[àa] )?présente consultation) (?:a pour objet|concerne|porte sur|traite) ?:? ?"
    r"(?:l['’]|d['’]|(?:la|le|les|des|un|une) )?",
    r"march[ée] public (?:de |relatif aux? )(?=travaux|prestations)", r"march[ée] public relatif aux? ",
    r"march[ée] de (?=travaux|prestations)", r"les prestations sont relatives à (?:des |la |l['’])?",
    r"travaux relatifs (?:à l['’]opération de |à la |à l['’]|au )(?=re|ré|dé|con|cré|amé|ext|mis)",
    r"le projet (?:consiste en|a pour objet) (?:la |le |les |l['’]|une? )",
    r"il s['’]agit de confier à une entreprise habilitée les prestations de ",
    r"de fixer les (?=conditions d['’]exploitation)", r"de la (?=maintenance )", r"de garantir la (?=maintenance )",
    # 31/12 : « L'opération consiste en la construction… », « Les travaux portent des travaux d'entretien… » (sic), « La fourniture de prestations de travaux »
    r"l['’]opération (?:consiste (?:à |en )|porte sur )(?:(?:la|le|les|une?) |l['’])?", r"les travaux portent (?:sur )?(?:des |les |la |le |l['’])",
    r"la fourniture de prestations de (?=travaux)", r"les (?=travaux de )",
    r"prestations suivantes ?: ?(?:- ?)?(?=entretien )")]


CADRE_TAG = '<span class="tag">Accord-cadre : travaux commandés au fur et à mesure</span>'
# Case officielle « accord-cadre » des avis FNSimple (`techAchat`), lue le 31/12/2026 (contrôle n° 87, Triel). Certains acheteurs la
# cochent pour un chantier unique (hôtel de ville de Bouillante) : chaque avis est lu, le journal de la mise à jour signale les autres.
CADRES_LUS = set("""
26-107925 26-108542 26-110398 26-113020 26-114300 26-114302 26-114722 26-116913 26-117120 26-117458 26-117980 26-118133 26-118149 26-118288
26-119111 26-119135 26-120042 26-120148 26-120580 26-121327 26-121343 26-121731 26-122506 26-122804 26-123064 26-123169 26-123842 26-124231
26-124583 26-124692 26-125823 26-125870 26-125924
""".split())
# Un seul chantier, ou un forfait mêlé de commandes, ou rien dans le texte pour le confirmer
CADRES_ECARTES = set("""
26-111451 26-113925 26-115715 26-115866 26-116809 26-117728 26-117753 26-118376 26-119343 26-119436 26-119575 26-119646 26-119950 26-120659
26-121914 26-122198 26-123008 26-125259 26-125494
""".split())


_CADRES_DITS: set = set()      # un avis paraît sur plusieurs pages : signalé une fois


def case_cadre(a: dict) -> bool:
    """La case « accord-cadre » de l'avis est cochée (deux formes de `donnees` : texte ou objet)."""
    d = a.get("donnees")
    return bool(re.search(r'"techAchat":\s*\{[^}]*"accordCadre"', d if isinstance(d, str) else json.dumps(d or {})))


# Regard extérieur du 26/12 (couvreur, Hérault) : « Relance lots 05 et 09, je ne sais pas ce que ça veut dire ». La raison n'est
# pas dite : l'avis ne la donne pas toujours. La case ProcedureRelaunchIndicator n'est pas lue : 8 avis affichés la cochent
# sans parler d'un premier appel, dont des renouvellements (26-115296). Les phrases sur les recours citent aussi une décision « sans suite ».
RELANCE_TAG = ('<span class="tag">Relance : l\'acheteur recommence cet appel d\'offres, en tout ou en partie. '
               'Vous pouvez répondre même si vous n\'aviez pas répondu la première fois</span>')
_RELANCE_TITRE = re.compile(r"(?<!plan de )(?<!plan )(?<!france )(?<![a-z])relancee?(?![a-z])(?! du marche)")
_RELANCE_TEXTE = re.compile(r"(?:fait suite|faisant suite|par suite|consecuti\w+|relancee?s?|suite a|apres)\b[^.;|]{0,90}?(?:sans suite|infructu)|"
                            r"(?:a|ont) ete declaree?s? (?:sans suite|infructu)|"
                            # « Relance du marché 2022-FA-0020 » (26-122627) est un renouvellement : seuls les lots comptent
                            r"\brelance (?:du |des |de )?lots?\b|decision de relance|intitule : relance\b(?! du marche)")


def est_relance(ao: dict, texte: str) -> bool:
    titre, t = sans_accent(ao.get("objet") or "").lower(), sans_accent(texte).lower()
    if _RELANCE_TITRE.search(titre):
        return True
    return any(not re.search(r"recours|contest|\bpeut\b|\bpeuvent\b|\bpourra|\breserve", t[max(0, m.start() - 100):m.end()]) for m in _RELANCE_TEXTE.finditer(t))


def typo(t: str) -> str:
    """Titre affiché seulement, en dernier (contrôle du dessin, 30/12/2026) : « mairie " commune de St Georges sur l'Aa " » et
    « installations électriques - des bâtiments du Cned ». Le message à l'acheteur et les rapprochements gardent la source."""
    t = re.sub(r'["“]\s*([^"“”]+?)\s*["”]', "«\u00a0\\1\u00a0»", t)
    t = re.sub(r"^(Lot \d+) PTD ?- ?(travaux )(entretien .*?) \1$", r"\1 : \2d'\3", t)      # Var, menuiserie
    t = re.sub(r"^TX (?=March)", "", t)      # reste de « SGAMI33-2026-46-TX » (contrôle n° 83)
    t = re.sub(r"(?<= )([dl]) (?=[aeiouyéèêàhœ][a-zéèêàâîôûç]{2})", r"\1'", t)      # « reprise partielle d étanchéité »
    # titres maladroits relevés sur les planches (31/12) ; chaque motif ne vise qu'une forme lue dans la source
    t = re.sub(r"^A\d{4} (?=EPSM )", "", t)                                       # numéro interne (Carhaix)
    t = re.sub(r"\b\d\df\d{3} (?:\d\df\d{3} )?(?=prestations )", "", t)          # « 23f117 23f118 prestations… »
    t = re.sub(r"^Travaux de pour (?=l['’])", "Travaux pour ", t)
    t = re.sub(r"^Travaux (Lot \d+) (?=travaux )", r"\1 : ", t)
    t = re.sub(r"^Travaux, l['’]exploitation et la maintenance de chauffage (?=des installations de chauffage)", "Travaux, exploitation et maintenance ", t)
    t = re.sub(r"(Plomberie, chauffage, ventilation, climatisation \(CVC\)) - relance - \1 (?=pour )", r"\1 ", t, flags=re.I)
    t = re.sub(r"^La commune de (\S+) possède des (.+) qui nécessitent une maintenance préventive et un entretien régulier\.?$",
               r"Maintenance préventive et entretien régulier des \2 de la commune de \1", t)
    return re.sub(r"(?<=\w) - (?=(?:des|du|et) |de l['’])", " ", t)


def courants(t: str) -> str:
    """« CFO/CFA » écrit en entier. Seulement les deux ensemble : « CFA » seul est aussi un centre d'apprentis."""
    if re.search(r"(?i)courants? forts?\b.*courants? faibles?|forts et faibles", t):      # déjà écrit : « … faibles (CFO/CFA) »
        return " ".join(re.sub(r"(?i)\s*\(\s*CF[OA] ?/ ?CF[OA]\s*\)", "", t).split())
    sep = r"(?:\s|[,/–&+-]|\bet\b)+"
    t = re.sub(rf"(?i)-?\bCFO{sep}CFA\b", " courants forts et faibles", t)
    return " ".join(re.sub(rf"(?i)-?\bCFA{sep}CFO\b", " courants faibles et forts", t).replace("( courants", "(courants").split())


_A_POUR_OBJET = next(f for f in _FORMULES if "a pour objet|concerne" in f.pattern)     # « Le marché a pour objet la … »


def _sans_articles(t: str) -> str:
    """« Exploitation, la maintenance et la réparation » : le premier article est parti, les suivants aussi."""
    for _ in range(4):
        t = re.sub(r"(?i)^((?:(?!des?\b|du\b|sur\b|pour\b|dans\b|en\b)[\wÀ-ÿ]+(?: (?!et\b|des?\b|du\b|sur\b|pour\b|dans\b|en\b)[\wÀ-ÿ]+)?(?:, | et ))+)"
                   r"(?:à la |aux? |de (?:la )?|les |la |le |[ld]['’])", r"\1", t)
    return t


def sans_doublon_titre(t: str) -> str:
    """« Travaux de plomberie de Nice - travaux de plomberie de Nice » : la source colle l'intitulé et la description.
    Contrôle n° 61 : retiré seulement quand une moitié reprend l'autre mot pour mot depuis son début."""
    mots = lambda x: re.findall(r"[a-z0-9]+", sans_accent(re.sub(r"(?i)\(\d+ lots?\)", "", x)).lower())
    for m in re.finditer(r"\s+[-–+]\s+|\s*[-–:]\s+(?=lot\b)|\s*:\s+|\.\s+", t, re.I):
        tete, queue = t[:m.start()], t[m.end():]
        lot = re.match(r"(?i)lot\s*(?:n\s*[°o]?\s*)?\d+\s*[:-]\s*", queue)
        a, b = mots(tete), mots(queue[lot.end():] if lot else queue)
        if len(a) >= 4 and b[:len(a)] == a:
            return queue[:1].upper() + queue[1:]
        if len(b) >= 4 and a[:len(b)] == b and not lot and "…" not in queue:
            return tete
        # « Maintenance des installations de… de la CCI du Var - Accord-cadre de maintenance des installations… pour le Port » :
        # la seconde partie redit la première et précise le lieu (31/12, 6 fiches). Jamais après « + » (deux contrats en un)
        # ni après un numéro de lot, qui serait perdu.
        reste = re.sub(r"(?i)^accord[- ]cadre (?:de |pour )(?:la |l['’])?", "", queue).strip("«»\"“” \u00a0")
        pleins = lambda x: [w for w in x if len(w) > 3]
        if (not lot and "+" not in m.group(0) and not re.search(r"(?i)\blot\s*(?:n\s*°\s*)?\w{1,4}$", tete) and len(reste) >= 60
                and len(pleins(mots(reste))) >= 5 and pleins(mots(reste))[:3] == pleins(a)[:3]):
            return reste[:1].upper() + reste[1:]
    return t


def titre_clair(t: str) -> tuple[str, bool]:
    """(titre sans la formule administrative du début, vrai si c'était un accord-cadre). Pour l'affichage seulement : le
    message à l'acheteur, les rapprochements et les montants gardent l'objet entier.
    Regard extérieur du 24/12 (électricien) : « alloti en sept (7) lots », « Avis de publicité MAPA » ne disent rien du chantier."""
    entier, cadre = t, False
    for _ in range(3):
        avant = t
        for f in (_CADRE, *_FORMULES):
            m = f.match(t)
            # il doit rester un vrai titre : 2 mots au moins, et pas un simple numéro de lot
            if m and len(re.findall(r"[A-Za-zÀ-ÿ]{3,}", t[m.end():])) >= 2 and not re.match(r"(?i)\s*(?:lots?\b|consultation|\d)", t[m.end():]):
                cadre |= f is _CADRE or "accord" in m.group(0).lower()
                t = t[m.end():].lstrip(" :-–")
        if t == avant:
            break
    if t != entier:     # « l'entretien et la maintenance » : le premier article est parti, les suivants aussi
        t = _sans_articles(t)
    t = re.sub(r"(?i)[ ,]+allotis?e?s? en \w+(?: \(\d+\))? lots", "", t)
    t = re.sub(r"(?i)\.? les prestations attendues sont détaillées dans le CCAP\.?$", "", t)      # contrôle n° 57
    # « …, décomposé en 5 lots : - Lot 01 : installation… » : les lots du métier sont en étiquettes
    t = re.sub(r"(?i)[ ,]+décomposée?s? en (?:\d+|\w+) lots ?: ?- ?lot .*$", "", t)
    t = re.sub(r"(?i)\bprocédure de MAPA (?=petits lots$)", "", t)
    t = re.sub(r"(?i)\s*[-–(]*\s*(?:procédure (?:de )?)?\bMAPA\)?$", "", t)
    # contrôle n° 82 : « mairie de Braine-. », « et d'un d'un plateau », « maintenance de de climatiseurs » viennent de la source
    t = re.sub(r"\.?\s*-\.\s*$", "", t)
    # planches du 30/12 : une phrase de procédure ou un début de liste après le vrai titre
    t = re.sub(r"(?i)[. ]+(?:- )?(?:le (?:présent )?marché (?:est (?:passé|de type)|a pour objet)|les prestations du marché se décomposent|"
               r"cette prestation comprend|la présente consultation concerne|les prestations et fournitures, faisant l['’]objet du présent|il se décompose en \w+ lots$).*$", "", t)
    t = re.sub(r"\. ?- ?(?=[A-ZÀ-Ý])", " - ", t)       # « Pays de la Loire. - Lot 2A »
    t = re.sub(r"\.? - \d\d-\d\d-\d{3}$", "", t)       # numéro interne de l'acheteur (contrôle n° 86, Inria)
    t = re.sub(r"(?i)(?<![\w'’-])(d['’]une?|de|des|du|le|la|les|et) \1(?= )", r"\1", t)
    t = sans_doublon_titre(courants(t))
    t = t[:1].upper() + t[1:]
    return (t, cadre) if t else (entier, False)


SIGLES_ACHETEUR = {
    "aura", "paca", "sivom", "sivu", "crous", "sictom", "smictom", "ccas", "cias", "sdis", "opac", "oph", "chu",
    "chr", "chru", "ght", "cnrs", "inrae", "drac", "ddt", "ddtm", "dreal", "cpam", "caf", "sncf", "ratp", "edf",
    "onf", "vnf", "cci", "cma", "siaep", "sde", "sdea", "sieds", "sem", "spl", "epfl", "epfli", "ephad", "ehpad",
    "msa", "ars", "dgfip", "ddfip", "drfip", "dpgil", "sgami", "esid", "usid", "ugap", "cea", "insa", "iut", "hlm",
    "sa", "sas", "scic", "gip", "epic", "epa", "cdc", "cnfpt", "cdg", "sidec", "syded", "sydev", "sdee", "sdec",
}


ABREV_ACHETEUR = (
    (r"\bC[ôo]tentin\b", "Cotentin"),                                 # contrôle n° 64 : « SOC HLM du Côtentin »
    (r"^Commune Guignes - Place Charles Denis Cadas$", "Commune de Guignes"),
    (r"\bC(?:en)?tre com(?:munal)? action sociale\b(?: d(?:e|u|es)?\b)?", "Centre communal d'action sociale de"),
    (r"\s*\(CCAS\)", ""),
    (r"\bCCI NCA\b", "CCI Nice Côte d'Azur"),
    (r"\bCaisse primaire (centrale )?assur\w* maladi\w*", lambda m: "Caisse primaire " + (m.group(1) or "").lower() + "d'assurance maladie"),
    (r"\bGroup hospit\b", "Groupe hospitalier"), (r"\bPiti[ée] Salpet\b", "Pitié-Salpêtrière"),
    (r"\bCentre r[ée]gional oeuvres univ scolaires\b", "Centre régional des œuvres universitaires et scolaires"),
    (r"\bCommunaut[ée] (d')?agglo\b(?! du pays)", "Communauté d'agglomération"),
    (r"\bCt[ée] de Cnes\b|\bCommunaut[ée] de Cnes\b", "Communauté de communes"),      # 26-125259, « Cté de Cnes Castillon/Pujols »
    (r"\bfoncier C(?:œ|oe)ur de France\b", "Foncier Cœur de France"),
    (r"\bCtre\b", "Centre"), (r"\bS Sa[oô]ne\b", "sur Saône"),
    (r"\bFeder nat collect conced r[ée]gie\b", "Fédération nationale des collectivités concédantes et régies"),
    (r"\bS\.?A\.? habit loyer mod[ée]r[ée]\b", "SA d'habitations à loyer modéré"),
    (r"\bSynd mixte dep eau assainis\b", "Syndicat mixte départemental de l'eau et de l'assainissement"),
)


def nom_acheteur(nom: str) -> str:
    t = propre(" ".join((nom or "").split()), 10_000)
    # contrôle n° 27 : « Intercommunald'Énergies » (espace oublié par la source), « Caisse des dépots »
    t = re.sub(r"(?<=[a-zà-ÿ]{4})([dl]['’])(?=[A-ZÀ-Ý])", r" \1", t)
    # contrôle n° 55 : nom abrégé par la source ; « Semdas » dans ses avis (22-54277, 22-107057)
    t = re.sub(r"(?i)^SOC Econom Mixte pour Devell Aunis Saint.*$", "Semdas, société d'économie mixte (Aunis et Saintonge)", t)
    t = re.sub(r"\b([Dd])[ée]pots?\b", lambda m: m.group(0)[0] + "épôt" + ("s" if m.group(0).endswith("s") else ""), t)
    # « 29 CHI » : un sigle seul derrière un numéro de département
    m = re.fullmatch(r"(\d{2,3}|2[AB])\s*[-–]?\s*(CHI|CHU|CHR|CHRU|CH)", t, flags=re.I)
    if m:
        return ({"chi": "Centre hospitalier intercommunal", "chu": "Centre hospitalier universitaire",
                 "chr": "Centre hospitalier régional", "chru": "Centre hospitalier régional universitaire",
                 "ch": "Centre hospitalier"}[m.group(2).lower()]
                + f" ({m.group(1)} {m.group(2).upper()})")   # sigle gardé : le nom n'est pas vérifié (n° 28)
    t = re.sub(r"^(?:\d{2,3}|2[AB])\s*[-–]?\s+(?=[A-Za-zÀ-ÿ]{2}.*\s)", "", t)      # « 05 - CCSS des Hautes-Alpes »
    t = re.sub(r"\s+[ÉE]tablissement public (?:à|a) caract[èe]re .*$", "", t, flags=re.I)
    t = re.sub(r"\bCCSS\b", "Caisse commune de sécurité sociale", t)
    t = re.sub(r"^EFS\b", "Établissement français du sang", t)
    t = re.sub(r"(?i)(?<=sang )gest\b", "Grand Est", t)                       # « EFS GEST » (contrôle n° 28)
    t = re.sub(r"^CC (?=d[eu']|des )", "Communauté de communes ", t)
    t = re.sub(r"^CA (?=d[eu']|des )", "Communauté d'agglomération ", t)
    # « CA Cholet Agglomération », « CC Liffré-Cormier Communauté », « CH Agen-Nérac » : 45 fiches relues le 30/12.
    # Quand le nom dit déjà « communauté » ou « agglo », le sigle est retiré : il répète.
    m = re.match(r"^(CC|CA|Cc|Ca) (?!d[eu]\b|des\b|d['’])(.+)$", t)
    if m:
        t = (m[2][:1].upper() + m[2][1:] if re.search(r"(?i)\bagglo|\bcommunaut", m[2])
             else {"CC": "Communauté de communes ", "CA": "Communauté d'agglomération "}[m[1].upper()] + m[2])
    t = re.sub(r"^C[Hh] (?=[A-ZÀ-Ýdl])", "Centre hospitalier ", t)
    t = re.sub(r"(?i)-travaux$", "", t)      # « CH Saint-Brieuc-Paimpol-Tréguier-travaux »
    t = re.sub(r"^CHS (?=d[eu])", "Centre hospitalier spécialisé ", t)
    t = re.sub(r"^CHD (?=[A-Z])", "Centre hospitalier départemental ", t)
    t = re.sub(r"^SM (?=[A-Zd])", "Syndicat mixte ", t)
    t = re.sub(r"^SI (?=[A-Zd])", "Syndicat intercommunal ", t)
    t = re.sub(r"^CD des A-M\b", "Conseil départemental des Alpes-Maritimes", t)
    # « Ville De Grenoble », « Tarn Et Garonne », « Département de L Isère »
    t = re.sub(r"(?<= )(De|Du|Des|La|Le|Les|Et|En|Sur|Sous|Aux|Au|D|L)(?= |['’])", lambda m: m.group(1).lower(), t)
    t = re.sub(r"\b([dl]) (?=[AEIOUYÉÈHaeiouyéèh])", r"\1'", t)
    # Abréviations du répertoire SIRENE (« Ctre COM Action Sociale », « Caisse Primaire Assur Maladi ») : 18 noms,
    # 37 fiches au contrôle n° 8.
    for motif, clair in ABREV_ACHETEUR:
        t = re.sub(motif, clair, t, flags=re.I)
    # « Commune le Cannet », « Commune Emerainville » : le « de » manque dans la source (6 acheteurs, 29/12/2026)
    t = re.sub(r"(?i)^commune le (?=[a-zà-ÿ])", "Commune du ", t)
    t = re.sub(r"(?i)^commune (?=l(?:a|es) [a-zà-ÿ]|(?!d[eu]?s? |[dl]['’]|les? |la |nouvelle|urbaine)[a-zà-ÿ]{3})", "Commune de ", t)
    t = noms_lieux(casse(re.sub(r"\s*\((Mairie)\)$", "", t)))
    # Sigles d'acheteurs : « Région aura Dpgil » se lisait comme un verbe (contrôle n° 6).
    t = re.sub(r"[A-Za-zÀ-ÿ]+", lambda m: m.group(0).upper() if m.group(0).lower() in SIGLES_ACHETEUR else m.group(0), t)
    t = re.sub(r"\bsecr[ée]tariat gen\b(?: pour)?", "secrétariat général pour les", t, flags=re.I)      # contrôle n° 52, 16 fiches
    t = re.sub(r"\b(Sce|Ctre|Dpt|Cte)\b\.?", lambda m: {"sce": "Service", "ctre": "Centre", "dpt": "Département",
                                                       "cte": "Communauté"}[m.group(1).lower()], t, flags=re.I)
    # après « Commune de », « Ville de », « Mairie de » vient un nom propre
    t = re.sub(r"(?i)^((?:commune|ville|mairie) (?:de la |de l'|du |des |de |d'))([a-zà-ÿ])",
               lambda m: m.group(1) + m.group(2).upper(), t)
    t = re.sub(r"\b([Dd])e (?=[AEIOUYÉÈÊÎaeiouyéèêî][a-zà-ÿ])", lambda m: m.group(1) + "'", t)   # « Commune de Obernai »
    t = re.sub(r"(?<=[a-zà-ÿ]-)(SUR|SOUS|EN|LES|LE|LA|DE|DU|DES)(?=-)", lambda m: m.group(1).lower(), t)
    t = re.sub(r"\b([Dd])e ?'", r"\1'", t)
    t = re.sub(r"(?i)^((?:groupe hospitalier|h[ôo]pital) .+?) \(\d{2,3} CH\)$", r"\1", t)      # « Groupe Hospitalier du Havre (76 CH) »
    t = t[:1].upper() + t[1:]
    # jusqu'à 100 lettres sans parenthèse : 90 coupait « Alpes-Méditerranée », « l'Environnement », « Île-de-France »
    if len(t) <= (90 if "(" in t else 100):
        return t
    # contrôle n° 23 : « Sema71 agissant … Bourgogne-Franche-Comté -… », « Lille Métropole Habitat … (OPAC Lille
    # Métropole… » : on retire d'abord la parenthèse (le second nom), puis on coupe à une virgule ou un tiret.
    sans = re.sub(r"\s*\([^)]*(?:\)|$)", "", t).strip()
    if 15 <= len(sans) <= 100:
        return sans
    t = sans if len(sans) >= 15 else t
    coupe = max(t.rfind(" - ", 0, 90), t.rfind(", ", 0, 90), t.rfind(" : ", 0, 90))
    if coupe >= 30:
        return t[:coupe].rstrip(" ,;:-–")
    return t[:90].rsplit(" ", 1)[0].rstrip(" ,;:-–") + "…"


_PAS_A = r"(?<!\bbâtiment)(?<!\bbatiment)(?<!\bbloc)(?<!\baile)(?<!\blot)(?<!\btranche)(?<!\bzone)(?<!\bniveau)"


def a_grave(t: str) -> str:
    """« relatif A l'entretien » → « relatif à l'entretien » (source en capitales remise en minuscules : l'accent
    de « à » manquait, contrôle n° 21) ; « etancheité » → « étanchéité ». « Bâtiment A de la CCI » reste."""
    t = re.sub(rf"(?<=[a-zà-ÿ]){_PAS_A} A (?=l['’]|la |le |les |des |un |une |\w+er\b)", " à ", t)
    t = re.sub(r"\b([Dd])[ée]pots?\b", lambda m: m.group(0)[0] + "épôt" + ("s" if m.group(0).endswith("s") else ""), t)
    return re.sub(r"\b([Ee])tanch[eé]it[eé]", lambda m: ("É" if m.group(1) == "E" else "é") + "tanchéité", t)


def macro_autre_metier(metier: str, lot: str) -> bool:
    """« Macro-lot : CVC & Régulation, Gaz, Électricité » : un seul titulaire pour tout, mené par le premier
    métier nommé. Contrôle n° 24 : rangé aussi en électricité, où un électricien ne peut pas le prendre seul."""
    o = plat(lot)
    if not re.search(r"\bmacro", o):
        return False
    rang = {m: min((x.start() for w in mots for x in re.finditer(rf"\b{w}", o)), default=None)
            for m, mots in MOTS_METIER.items()}
    rang = {m: r for m, r in rang.items() if r is not None}
    return bool(rang) and min(rang, key=rang.get) != metier


def lot_lisible(lot: str, metier: str | None = None) -> str:
    """« 05 : Plomberie - Cvc » → « Lot 5 : plomberie, CVC ».
    Coupé à 80 caractères ; si la coupure cache le mot du métier, on le remet après « … » (contrôle n° 16 :
    « … prises de courant et… » affiché en chauffage, « chauffage » était caché)."""
    lot = re.sub(r"(?i)\b(rev[êe]tements?\s+)mureaux\b", r"\1muraux", lot or "")      # 26-125315 : pris pour la ville des Mureaux
    t = a_accent(casse(propre(corriger(html.unescape(lot), TABLE_ACCENTS), 10_000)))
    t = re.sub(r"^([Ll]ot\s*\d+)(?=[A-ZÀ-Ý][a-zà-ÿ]{3})", r"\1 : ", t)      # 26-125259 : « lot 4Couverture tuiles »
    # contrôle n° 75 (26-121849) : « Construction dun bâtiment EFS sur l'Ile de Nantes Lot 04 menuiseries intérieures »
    t = re.sub(r"(?i)^(?:construction|r[ée]novation|r[ée]habilitation)\b[^:]{15,}?\blot\s*(?:n\s*°\s*)?0*(\d{1,2})\s+(?=[a-zà-ÿ]{5})", r"Lot \1 : ", t)
    t = re.sub(r"\s+é\s+(?=[A-ZÀ-Ý])", ", ", t)
    t = a_grave(t)                     # puce perdue : « extérieur é Alimentation »
    m = re.match(r"^(?:lot\s*)?n?°?\s*0*(\d{1,3})\s*[:\-–.]+\s*(.+)$", t, re.I)
    if m:
        reste = re.sub(r"^lot\s*n?°?\s*0*%s\s*[:\-–.]*\s*" % m.group(1), "", m.group(2), flags=re.I) or m.group(2)
        # « 4 : Lot n°13 - Menuiseries » : 4 est le rang dans l'avis, 13 le numéro de l'acheteur, celui qu'on cite
        # (contrôle n° 23). « 10 : lot électricité » : le mot « lot » en trop.
        num = m.group(1)
        # « 2 : (Lot n° 11) : Peinture » (contrôle n° 24) : même chose entre parenthèses
        dedans = re.match(r"^\(?\s*lot\s*n?°?\s*0*(\d{1,3})\s*\)?\s*[:\-–.,]*\s*(.+)$", reste, re.I)
        if dedans:
            num, reste = dedans.group(1), dedans.group(2)
        reste = re.sub(r"^lot\s+(?=[A-Za-zÀ-ÿ])", "", reste, flags=re.I)
        premier = re.match(r"[A-Za-zÀ-ÿ]+", reste)
        # minuscule au premier mot, sauf sigle (« VRD ») ou nom propre (« Saint-Denis »)
        if premier and not premier.group(0).isupper() and casse(premier.group(0).lower()) == premier.group(0).lower():
            reste = reste[0].lower() + reste[1:]
        t = f"Lot {num} : {reste}"
    t = re.sub(r"\s+[-/]\s+", ", ", t)
    # code interne de l'acheteur en tête (« 2026M0240, Travaux de… », contrôle n° 27) : chiffres et lettres mêlés
    t = re.sub(r"^((?:Lot \d+ : )?)(?=[A-Z0-9]*\d)(?=[A-Z0-9]*[A-Z])[A-Z0-9]{6,}\s*[,:–-]\s*", r"\1", t)
    t = re.sub(r"\b(cvc|cfo|cfa|vmc|ssi)\b", lambda x: x.group(1).upper(), t, flags=re.I)
    # Contrôle n° 27 : à 80 caractères, 84 étiquettes coupées (« Fermeture de baies en… »). 160 tient en deux lignes.
    if len(t) <= 160:
        return t
    court = t[:160].rsplit(" ", 1)[0].rstrip(" ,;:-–")
    mots = METIERS[metier]["keywords"] if metier in METIERS else ()
    if mots and not any(k in court.lower() for k in mots):
        fin = next((m for m in re.finditer(r"[^,;]+", t[len(court):]) if any(k in m.group(0).lower() for k in mots)), None)
        if fin:
            return court + " … " + fin.group(0).strip(" ,;:-–")[:40]
    return court + "…"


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


def menu_haut(fichier: str) -> str:
    """Le menu du haut garde le métier et le département de la page. Regard extérieur du 31/12/2026 (chauffagiste, Loiret) :
    « Appels d'offres » ramenait à l'accueil, il fallait tout choisir à nouveau. Chaque page de contrats a sa page d'appels d'offres."""
    m = re.fullmatch(rf"(fin-|ouverts-)?({'|'.join(METIERS)})(-\w+)?\.html", fichier)
    fin, ouverts, ici = "./#renouveler", "./#ouverts", None
    if m:
        fin, ouverts = f"fin-{m[2]}{m[3] or ''}.html", f"{m[2]}{m[3]}.html" if m[3] else f"ouverts-{m[2]}.html"
        ici = fin if m[1] == "fin-" else ouverts
    liens = "".join(f'<a href="{h}"{" aria-current=page" if h in (ici, fichier) else ""}>{t}</a>\n'
                    for h, t in ((fin, "Contrats à renouveler"), (ouverts, "Appels d'offres"), ("guide.html", "Guide")))
    return f'<nav aria-label="Menu principal">{liens.strip()}</nav>'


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
{menu_haut(fichier)}</header>
<main id="contenu">{body}</main>
<footer><p>Lotavis est gratuit. Données publiques officielles : BOAMP (DILA) et données essentielles de la
commande publique (data.gouv.fr, Licence Ouverte 2.0). Dernière mise à jour : {date.today():%d/%m/%Y}.
Lotavis n'est pas un service de l'administration.</p>
<a href="guide.html">Guide</a><a href="repondre.html">Répondre à un appel d'offres</a><a href="a-propos.html">À propos</a><a href="a-propos.html#mentions">Mentions légales</a></footer>
{JS}</body></html>"""


# ---------- fiches ----------

_CONTACTS = None


_ANNUAIRE: dict | None = None


def coordonnees(nom_source: str, ville: str | None) -> dict | None:
    """Téléphone et e-mail de l'acheteur, lus par annuaire.py dans l'annuaire de l'administration (Licence Ouverte),
    pour la fiche que contacts.py a trouvée. None si l'acheteur n'a pas de fiche vérifiée."""
    global _ANNUAIRE
    if _ANNUAIRE is None:
        f = Path(__file__).parent / "out" / "annuaire.json"
        _ANNUAIRE = json.loads(f.read_text()) if f.exists() else {}
    m = re.search(r"/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$", contact_verifie(nom_source, ville) or "")
    return _ANNUAIRE.get(m.group(1)) if m else None


def coordonnees_annuaire(c: dict) -> dict | None:
    """La fiche trouvée par le nom d'abord ; sinon celle qui porte le SIRET de l'acheteur (annuaire.py)."""
    co = coordonnees(c["acheteur"], c.get("ville"))
    if co is None:
        _ = coordonnees("", None)  # charge le fichier
        co = (_ANNUAIRE or {}).get(f"siret:{c.get('acheteur_siret')}")
    return co


_AVIS_CONTACTS = None
_MELS_MARCHES = None


def coordonnees_contrat(c: dict) -> dict | None:
    """L'annuaire de l'administration d'abord ; s'il n'a ni téléphone ni e-mail, le contact de service que l'acheteur
    écrit dans ses appels d'offres (contacts_avis.json, relu à la main, écrit par avis_contacts.py)."""
    global _AVIS_CONTACTS, _MELS_MARCHES
    if (c.get("acheteur_siret") or "")[:9] in ("445520398", "446320285") and "secteur Caudry" in (c.get("objet_lisible") or c["objet"]):
        return {"courriel": "caudry@groupe-sai.fr", "lieu": "de l'agence de Caudry", "nom": "Avesnoise Promocil", "paru": "2026-12-30",
                "site": "https://www.groupe-sai.fr/contact", "telephone": "03 27 75 71 00"}       # contrôle n° 83 : l'agence du secteur
    if _MELS_MARCHES is None:
        f = Path(__file__).parent / "mels_marches.json"
        _MELS_MARCHES = json.loads(f.read_text()) if f.exists() else {}
    co = coordonnees_annuaire(c)
    if co and (co.get("telephone") or co.get("courriel")):
        # Contrôle n° 68 (Vélizy, Castelnau-le-Lez) : l'annuaire donne l'e-mail de l'accueil, parfois celui de la communication,
        # quand les avis de l'acheteur donnent celui du service des marchés. Cherché par outils/contacts_marches.py, relu à la main.
        mel = _MELS_MARCHES.get(c.get("acheteur_siret"))
        return {**co, "courriel": mel["courriel"], "mel_avis": mel} if mel else co
    if _AVIS_CONTACTS is None:
        f = Path(__file__).parent / "contacts_avis.json"
        _AVIS_CONTACTS = json.loads(f.read_text()) if f.exists() else {}
        # Regard extérieur du 28/12 (couvreur, Yonne) : « chez moi il n'y avait personne à appeler ». Contacts de service lus
        # un par un dans les avis européens (outils/ted_contacts.py) ou au BOAMP par le nom ; ils passent après contacts_avis.json.
        f = Path(__file__).parent / "contacts_ted.json"
        _AVIS_CONTACTS = {**(json.loads(f.read_text()) if f.exists() else {}), **_AVIS_CONTACTS}
    co = _AVIS_CONTACTS.get(c.get("acheteur_siret")) or co
    mel = _MELS_MARCHES.get(c.get("acheteur_siret"))       # l'avis lu ne donnait qu'un téléphone (hôpital de Valence, Var Habitat)
    return {**co, "courriel": mel["courriel"], "mel_avis": mel} if co and mel and not co.get("courriel") else co


def contact_verifie(nom_source: str, ville: str | None) -> str | None:
    """Adresse de la fiche de CET acheteur dans l'annuaire de l'administration, ou None.
    Vérifié une fois par acheteur par contacts.py ; None si l'acheteur n'a pas encore été vérifié ou si
    aucune formulation ne trouve (bailleurs sociaux, sociétés d'économie mixte…)."""
    global _CONTACTS
    if _CONTACTS is None:
        f = Path(__file__).parent / "contacts.json"
        _CONTACTS = json.loads(f.read_text()) if f.exists() else {}
    return _CONTACTS.get(f"{' '.join((nom_source or '').lower().split())}|{(ville or '').lower()}") or None


_ETATS = None


def etat_acheteur(siret: str | None) -> tuple:
    """(« actif » | « dissous » | « déménagé », date) d'après etat_siret.json (API recherche-entreprises).
    Une seule fonction pour le lien et l'étiquette (contrôle n° 12 : 26 acheteurs fermés, 44 fiches)."""
    global _ETATS
    if _ETATS is None:
        f = Path(__file__).parent / "etat_siret.json"
        _ETATS = json.loads(f.read_text()) if f.exists() else {}
    e = _ETATS.get(siret or "")
    if not e:
        return "actif", None
    if e[0] == "C":
        return "dissous", e[2]
    if e[1] == "F":
        return "déménagé", e[2]
    return "actif", None


# Qui a remplacé un acheteur fermé : {SIREN fermé: (nom à demander, SIRET)}. Lu le 24/12/2026 dans le répertoire des
# entreprises (même ville, même activité, dates qui se suivent) ; Lille : communiqué de la Caisse des Dépôts de 07/2025.
# Pas de successeur prouvé : Le Logement Dunois, Office Auxerrois de l'Habitat, aviation civile de Saint-Pierre.
# Quand le nom du lot de la relance ne dit pas qu'il couvre ce contrat. Regard extérieur du 24/12 (plombier, Nord) : « ni
# Littoral ni Bassin minier dans les lots de l'avis ». Descriptions des lots lues dans l'avis le 24/12/2026.
_GRFRT = ("Dans cet avis, cherchez le lot « GRFRT » : il regroupe Arras, Douai, Valenciennes, Gravelines, Wimereux, Outreau, "
          "Roubaix, Tourcoing et Villeneuve-d'Ascq")
LOTS_RELANCE = {("2023202300005500", "874269-2026"): "Dans le nouvel avis : lot 2, couverture et zinguerie",      # numéros lus au journal européen
                ("2023202300005600", "874269-2026"): "Dans le nouvel avis : lot 7, installation électrique",
                ("2023202300005700", "874269-2026"): "Dans le nouvel avis : lot 3, menuiseries tous types",
                ("2023202300006000", "874269-2026"): "Dans le nouvel avis : lot 8, plomberie et sanitaire",
                ("25-033-2", "839434-2026"): "Dans le nouvel avis : lot 2, électricité",
                ("25-033-3", "839434-2026"): "Dans le nouvel avis : lot 3, multi-travaux",
                ("2023S23772", "26-102749"): _GRFRT, ("20232023S2377000", "26-102749"): _GRFRT,
                ("20232023S2375200", "26-102749"): _GRFRT}


SUCCESSEURS = {
    "413782509": ("la société d'économie mixte qui a gardé le nom Lille Métropole Habitat", "98241496300024"),
    "398729004": ("Troyes Aube Habitat", "34149806100017"),
    "200006336": ("Archéologie Alsace, devenue syndicat mixte", "20009474600019"),
    "197517188": ("l'université Paris-Panthéon-Assas", "13002995200012"),
    "130008857": ("Manufactures nationales - Sèvres et Mobilier national", "93910627400011"),
    "582008728": ("CDC Habitat Social", "55204648400325"),
    # Lus le 30/12/2026 au registre officiel (recherche-entreprises.api.gouv.fr) ; fusion de L'Avesnoise : avis du CRHH, DREAL, 17/06/2024.
    "446320285": ("Avesnoise Promocil, à Maubeuge, qui l'a absorbé", "44552039800030"),
    "245701362": ("Thionville Fensch Agglomération, à Yutz", "99236773000015"),
    "182010033": ("l'établissement public du commerce et de l'industrie de Corse", "99902196700016"),
    "130012354": ("la DRIEAT Île-de-France (environnement, aménagement, transports)", "13002932500011"),
}


def lien_adresse(siret: str | None) -> str:
    etat, _ = etat_acheteur(siret)
    if etat == "dissous" and (siret or "")[:9] in SUCCESSEURS:
        return (f'<a href="https://annuaire-entreprises.data.gouv.fr/etablissement/{SUCCESSEURS[siret[:9]][1]}" '
                'target="_blank" rel="noopener">Adresse postale de l\'organisme qui l\'a remplacé ↗</a>')
    if not siret or not re.fullmatch(r"\d{14}", siret) or etat == "dissous":
        return ""
    # établissement fermé, organisme actif : la fiche de l'organisme donne l'adresse du siège actuel
    url = (f"https://annuaire-entreprises.data.gouv.fr/entreprise/{siret[:9]}" if etat == "déménagé"
           else f"https://annuaire-entreprises.data.gouv.fr/etablissement/{siret}")
    return f'<a href="{url}" target="_blank" rel="noopener">Adresse postale de l\'acheteur ↗</a>'


# Acheteurs dont la page en cours a déjà donné le contact en entier : {(SIREN, téléphone)}. Vidé au début de chaque page.
CONTACTS_DITS: set = set()


def cle_contact(c: dict) -> tuple | None:
    tel = (coordonnees_contrat(c) or {}).get("telephone")
    return ((c.get("acheteur_siret") or c["acheteur"])[:9], tel) if tel else None


def mel_utile(courriel: str | None) -> str:
    """Le premier e-mail à afficher, ou "" : mal formé, ou celui d'un service où le message se perdrait. L'annuaire en écrit
    parfois deux dans la même case, séparés par un point-virgule : la fiche n'en montrait aucun (29/12/2026)."""
    for m in re.split(r"[;,\s]+", (courriel or "").strip()):
        if (re.fullmatch(r"[^@\s<>\"]+@[^@\s<>\"]+\.[a-z]{2,}", m, flags=re.I)
                and not re.match(r"(communication|presse|etat-?civil|urbanisme|webmaster|population|emploi|personn?el|comptecitoyen|service-administres|rp|(?:le[.-]?)?maire|secretariat[.-]?du[.-]?maire|dgs?)\b", m, flags=re.I)):
            return m
    return ""


def bloc_contact(c: dict, place: str = "fiche") -> str:
    """Un seul endroit pour joindre l'acheteur : appeler, écrire, puis la source et l'adresse. Le numéro de
    l'annuaire est celui de l'accueil : la fiche dit quel service demander.
    Deux regards extérieurs (29/12, Orne et Somme) : « les trois lots répètent le même numéro et les mêmes boutons, je défile
    longtemps ». Le bloc entier n'est écrit qu'une fois par acheteur et par page ; ses autres fiches gardent les boutons, car le
    filtre « plus petit » peut cacher la première. place : « groupe », le téléphone sur la carte repliée des lots ; « lot », dessous."""
    co = coordonnees_contrat(c) or {}
    fiche = contact_verifie(c["acheteur"], c.get("ville")) or ""
    if not fiche.startswith("https://lannuaire.service-public.gouv.fr/"):
        fiche = ""
    tel, courriel = co.get("telephone"), co.get("courriel") or ""
    # une adresse de la communication, de l'état civil… n'est pas l'accueil : le message s'y perdrait (regard
    # extérieur du 23/12 : communication@ville-vaulx-en-velin.fr)
    courriel = mel_utile(courriel)
    if deja_ouvert(c):
        courriel = ""
    if place == "groupe":       # l'e-mail cite un lot précis : il reste sur la fiche du lot
        courriel = ""
    boutons = ""
    if tel and place != "lot":
        boutons += f'<a class="joindre" href="tel:{tel.replace(" ", "")}">Appeler le {esc(tel)}</a>'
    if courriel:
        sujet, corps = texte_message(c).split("\n\n", 1)
        lien = (f'mailto:{courriel}?subject={urllib.parse.quote(sujet.removeprefix("Objet : "))}'
                f'&body={urllib.parse.quote(corps)}')
        boutons += f'<a class="joindre" href="{esc(lien)}">Écrire un e-mail déjà rédigé</a>'
    mel_avis = co.get("mel_avis") if courriel else None
    du_service = (f'{"E-mail de l’acheteur" if mel_avis.get("autre") else "E-mail du service des marchés"}, lu dans <a href="https://www.boamp.fr/pages/avis/?q=idweb:{esc(mel_avis["idweb"])}" '
                  f'target="_blank" rel="noopener">un de ses avis officiels ↗</a>, paru le '
                  f'{datetime.fromisoformat(mel_avis["paru"]):%d/%m/%Y}.' if mel_avis else "")
    out = f'<div class="actions contact">{boutons}</div>' if boutons else ""
    if place == "lot":
        return out + ('<p class="source">Le téléphone est le même pour tous : il est au-dessus de cette liste.'
                      + (" " + du_service if du_service else "")
                      + (" Avant d'envoyer l'e-mail, complétez les mots entre [crochets]." if courriel else "") + "</p>")
    if tel and (cle := cle_contact(c)) in CONTACTS_DITS:
        return out + ('<p class="source">Cet acheteur a une autre fiche sur cette page : un seul appel suffit.'
                      + (" Avant d'envoyer l'e-mail, complétez les mots entre [crochets]." if courriel else "") + "</p>")
    if tel:
        CONTACTS_DITS.add(cle)
    if boutons:
        quoi = ("Numéro et e-mail de l'accueil" if tel and courriel and not mel_avis else "Numéro de l'accueil" if tel else
                "E-mail de l'accueil")
        source = (f'<a href="{esc(fiche)}" target="_blank" rel="noopener">annuaire officiel ↗</a>' if fiche
                  else "annuaire officiel")
        quand = f", fiche mise à jour le {co['mis_a_jour']}" if co.get("mis_a_jour") else ""
        if co.get("site"):         # numéro lu sur le site de l'acheteur, faute d'annuaire et d'avis (29/12/2026)
            quoi = quoi.replace("de l'accueil", co.get("lieu") or "de l'acheteur")
            source = (f'<a href="{esc(co["site"])}" target="_blank" rel="noopener">le site de l\'acheteur ↗</a>, '
                      f'lu le {datetime.fromisoformat(co["paru"]):%d/%m/%Y}')
        elif co.get("ted"):
            quoi = quoi.replace("de l'accueil", "de l'acheteur")
            source = (f'<a href="https://ted.europa.eu/fr/notice/-/detail/{esc(co["ted"])}" target="_blank" rel="noopener">'
                      f'un de ses avis au journal officiel européen ↗</a>, paru le {datetime.fromisoformat(co["paru"]):%d/%m/%Y}')
        elif co.get("idweb"):      # contact lu dans un appel d'offres du même acheteur, pas dans l'annuaire
            quoi = quoi.replace("de l'accueil", "de l'acheteur")
            source = (f'<a href="https://www.boamp.fr/pages/avis/?q=idweb:{esc(co["idweb"])}" target="_blank" rel="noopener">'
                      f'un de ses avis officiels ↗</a>, paru le {datetime.fromisoformat(co["paru"]):%d/%m/%Y}')
        out += ('<p class="source">'
                + (f'{quoi} : {"demandez" if tel else "adressez-vous au"} {"le " if tel else ""}service technique ou {"le" if tel else "au"} service des marchés. Source : {source}{quand}.' if tel or not mel_avis else "")
                + (" " if tel and mel_avis else "") + du_service
                + (" Avant d'envoyer l'e-mail, complétez les mots entre [crochets]." if courriel else "") + "</p>")
        if tel and not deja_ouvert(c):
            out += quoi_dire(c)
        liens = lien_adresse(c.get("acheteur_siret"))
    else:
        liens = (f'<a href="{esc(fiche)}" target="_blank" rel="noopener">Coordonnées (annuaire officiel) ↗</a>'
                 if fiche else "") + lien_adresse(c.get("acheteur_siret"))
    return out + (f'<div class="actions">{liens}</div>' if liens else "")




# Regards extérieurs (22 au 24/12) : « ACOSS », « SMMAG », « GHT » ne disent pas qui appelle. Seulement des sigles d'un
# seul sens, relevés sur les fiches affichées ; ceux du métier (CVC, TGBT, CFO) n'y sont pas : l'artisan les connaît.
SIGLES_DITS = {
    "ACOSS": "caisse nationale des Urssaf", "ANSM": "agence nationale de sécurité du médicament",
    "ASNR": "autorité de sûreté nucléaire et de radioprotection",
    "C2RMF": "centre de recherche et de restauration des musées de France", "CGSS": "caisse générale de sécurité sociale",
    "CPAM": "caisse primaire d'assurance maladie", "CREPS": "centre public de formation sportive",
    "CROUS": "logements et restaurants étudiants", "DISP": "direction interrégionale des services pénitentiaires",
    "DRAC": "direction régionale des affaires culturelles", "EFS": "établissement français du sang",
    "EPSM": "établissement public de santé mentale", "GHT": "groupement hospitalier de territoire",
    "GHU": "groupe hospitalier universitaire", "INRAE": "institut public de recherche agricole",
    "IRVE": "bornes de recharge pour véhicules électriques", "MAPA": "marché à procédure adaptée",
    "OPH": "office public de l'habitat", "PMI": "protection maternelle et infantile",
    "SDIS": "service départemental d'incendie et de secours", "SDMIS": "service d'incendie et de secours du Rhône",
    "SGAMI": "services administratifs du ministère de l'Intérieur", "SID": "service d'infrastructure de la défense",
    "SMMAG": "syndicat mixte des mobilités de l'aire grenobloise", "TCE": "tous corps d'état",
    "UGECAM": "établissements de soins de l'assurance maladie",
    # regards extérieurs du 24 et du 26/12 : « CVC », « SSI », pas compris
    "CVPS": "chauffage, ventilation, plomberie et sanitaire",      # regard extérieur du 01/01 (Dijon, 26-114056)
    "CVC": "chauffage, ventilation et climatisation", "CTA": "centrale de traitement d'air", "SSI": "système de sécurité incendie",
    "GTB": "gestion technique du bâtiment", "GTC": "gestion technique centralisée", "VDI": "réseau informatique et téléphone",
    "SIS": "service d'incendie et de secours", "CCAS": "centre communal d'action sociale",
    # regard extérieur du 26/12 (plombière, Nice) : « P2/P3 » pas compris, 27 fiches. P0 et P5 changent de sens selon l'acheteur.
    "ECS": "eau chaude sanitaire", "CH": "centre hospitalier",
    "P1": "fourniture de l'énergie", "P2": "entretien courant et dépannage", "P3": "gros entretien et remplacement du matériel",
    # relevés le 02/01/2027, chaque fiche lue : lieux de soins, lycées, gares, que rien n'expliquait
    "CATTP": "centre d'accueil thérapeutique à temps partiel", "CIS": "centre d'incendie et de secours", "CMP": "centre médico-psychologique",
    "DIR": "direction interdépartementale des routes", "EPMS": "établissement public médico-social", "FJT": "foyer de jeunes travailleurs",
    "LP": "lycée professionnel", "MAS": "maison d'accueil spécialisée", "MIN": "marché d'intérêt national",
    "PASA": "pôle d'activités et de soins adaptés", "PEM": "pôle d'échanges multimodal (gare)",
    "SSLIA": "pompiers de l'aéroport", "STEP": "station d'épuration", "USLD": "unité de soins de longue durée",
    # sens lus dans des avis le 02/01/2027 : PFI (22-52349, 22-84073), MCI (21-18680, 21-82866), P5 (21-8412, 21-93060)
    "PFI": "chauffage payé au forfait, avec intéressement aux économies", "MCI": "énergie payée au compteur, avec intéressement aux économies",
    "P5": "travaux hors forfait", "ERT": "établissement recevant des travailleurs",
}
# Sigles à plusieurs sens : expliqués seulement si la fiche contient aussi ce texte (sans accents, en minuscules).
# « CIS » est le Centre Ingénierie et Santé des Mines de Saint-Étienne, « LP » et « MIN » s'écrivent pour autre chose.
SIGLES_CONTEXTE = {"MCI": r"chauff", "P5": r"travaux p5", "PFI": r"chauff",
                   "CIS": r"incendie et de secours|pompiers", "CMP": r"cattp|psychiatri|sante mentale|centre hospitalier", "DIR": r"\bdir (?:med|so\b|ouest|est|nord|centre|ile|massif|atl)",
                   "LP": r"\bau lp\b|\bdu lp\b|lycee", "MAS": r"\b(?:la|une) mas\b", "MIN": r"\b(?:du|au|le) min d", "PEM": r"\b(?:du|au|le) pem\b"}


def avec_sigles(fiche: str) -> str:
    """Ajoute « Sigles : … » à une fiche qui en porte, sauf si elle écrit déjà le nom en entier."""
    visible = "".join(re.findall(r'<p class="qu(?:oi|i)">.*?</p>|<span class="tag(?: lot)?">.*?</span>', fiche, re.S))
    texte = html.unescape(re.sub(r"<[^>]+>", " ", visible))
    plat = " ".join(sans_accent(texte).lower().replace("’", "'").split())
    # « P1, P2, P3. », « P2-P3 » : ces trois-là se lisent aussi après un tiret et avant un point
    motif = lambda k: rf"(?<![\w.]){k}(?!\w)" if re.fullmatch("P[1-3]", k) else rf"(?<![\w.-]){k}(?![\w.])"
    dits = [f"{k} = {v}" for k, v in SIGLES_DITS.items()
            if re.search(motif(k), texte) and sans_accent(v).lower() not in plat
            and re.search(SIGLES_CONTEXTE.get(k, ""), plat)
            and not (k == "EPSM" and "epms" in plat)]       # Carhaix : « EPSM » écrit pour l'Epms, un établissement médico-social
    if not dits:
        return fiche
    note = f'<p class="note">{"Sigles" if len(dits) > 1 else "Sigle"} : {esc(" ; ".join(dits))}.</p>'
    avant, balise, apres = fiche.partition('<div class="tags">')
    return avant + note + balise + apres


# Contrôle n° 83 : le montant signé est très loin de celui de l'avis d'origine ; « en général un maximum » serait faux. Avis lus le 30/12/2026.
MONTANTS_ORIGINE = {
    ("271927212", "202323005800"): ("4 800 000 € pour 48 mois", "23-155837"),       # Corrèze Habitat, chaufferies
    ("130025810", "2177901"): ("160 000 € pour chaque lot", "22-141507"),           # rectorat de Normandie, chéneaux
}


def card_fin(c: dict, place: str = "fiche") -> str:
    d = datetime.fromisoformat(c["fin_estimee"])
    reste = mois_restants(c["fin_estimee"])
    tags = ""
    annees = annees_du_titre(c)
    if reste <= 4 and not annees and not fin_autre(c):       # deux dates sur la même fiche : « je crois laquelle ? »
        tags += f'<span class="tag fort">Se termine dans {reste} mois</span>'
    ao_ = c.get("appel_ouvert")
    if ao_ and not ao_.get("sur", True):
        paru = datetime.fromisoformat(ao_["parution"][:10]).strftime("%d/%m/%Y") if ao_.get("parution") else ""
        clos = ao_.get("date_limite") and ao_["date_limite"][:10] < date.today().isoformat()
        tags += (f'<span class="tag">Un appel d\'offres proche de cet acheteur est paru le {paru}'
                 f'{" (clos)" if clos else ""} : il remplace peut-être ce contrat. '
                 f'<a href="{esc(ao_.get("url") or "")}" target="_blank" rel="noopener">Vérifier l\'avis ↗</a></span>')
    elif ao_:
        quand = avant_le(ao_, c["dep"])
        tags += (f'<span class="tag fort">Déjà remis en concurrence : l\'appel d\'offres est ouvert, répondez{quand}. '
                 f'<a href="{esc(ao_.get("url") or "")}" target="_blank" rel="noopener">Voir l\'avis ↗</a></span>')
        lot_ = LOTS_RELANCE.get((c.get("reference"), ao_.get("idweb")))
        if lot_:
            tags += f'<span class="tag">{esc(lot_)}</span>'
    fin2 = fin_autre(c)
    if fin2:
        tags += (f'<span class="tag fort">Deux durées publiées ({c["duree_mois"]} et {c["duree_autre"]} mois) : fin en '
                 f"{fin2[0]} ou {fin2[1]}. Demandez la date à l'acheteur</span>")
    if annees:
        tags += (f'<span class="tag fort">Le titre annonce {annees[0]} à {annees[1]} : le contrat finit peut-être '
                 f"dès fin {annees[1]}. Demandez la date à l'acheteur</span>")
    # Regard extérieur du 23/12 (plombier, Albi) : quatre fiches de congélateurs et de froid d'hôpital sur six
    o_ = plat(c["objet"])
    if c["metier"] == "cvc" and re.search(r"frigorifi|congelateur|chambres? froides?", o_) \
            and not re.search(r"chauff|clim|ventil|plomb|cvc|sanitaire", o_):
        tags += '<span class="tag">Travail de frigoriste (froid, congélateurs)</span>'
    if c.get("sans_concurrence"):
        tags += ('<span class="tag fort">Attribué la dernière fois sans mise en concurrence : l\'acheteur peut '
                 "reprendre la même entreprise. Demandez-lui s'il lancera une consultation.</span>")
    etat, quand = etat_acheteur(c.get("acheteur_siret"))
    if etat == "dissous":
        # Ajaccio : fermée en 2020, contrat signé à ce nom en 2025. La date embrouille, elle n'est pas dite (contrôle n° 83).
        q = f" le {datetime.fromisoformat(quand):%d/%m/%Y}" if quand and quand > (c.get("notifie_le") or "") else ""
        suite = SUCCESSEURS.get((c.get("acheteur_siret") or "")[:9])
        tags += (f'<span class="tag fort">Cet acheteur a changé de structure{q}. Adressez-vous à {esc(suite[0])}</span>'
                 if suite else
                 f'<span class="tag fort">Cet acheteur a cessé d\'exister{q} : le contrat a pu passer à '
                 "l'organisme qui l'a repris</span>")
    # Regard extérieur du 23/12 (menuisier, Cournon) : « 800 000 €, c'est garanti ? c'est un maximum ? »
    # Contrôle n° 48 : la source le déclare pour des centaines de contrats dont le titre ne le dit pas.
    if c.get("accord_cadre") or re.search(r"accords?[ -]cadres?|bons? de commande", o_):
        tags += ("<span class=\"tag\">Accord-cadre : l'acheteur commande les travaux au fur et à mesure. "
                 "Le montant est en général un maximum, pas une somme garantie</span>")
    if petit(c):
        tags += '<span class="tag">Moins de ' + euro(PETIT_MARCHE) + ' par an</span>'
    zone = deps_contrat(c)
    if len(zone) > 1:   # regard extérieur : un lot de 3 départements, le même titulaire doit couvrir les trois
        tags += (f'<span class="tag">Un seul titulaire pour {len(zone)} départements : '
                 f'{esc(", ".join(DEPS.get(d, d) for d in zone))}</span>')
    offres = c.get("offres_recues")
    if c.get("sans_concurrence") and (offres or 0) > 1:
        # regard extérieur (23/12) : « sans concurrence, mais deux ont répondu ? » La source se contredit (hôpital de
        # Villefranche, 2 fiches) : on garde l'avertissement, pas le nombre.
        offres = None
    if offres == 1:
        tags += '<span class="tag fort">1 seule entreprise avait répondu</span>'
    elif offres:
        tags += f'<span class="tag">{offres} entreprises avaient répondu</span>'
    # Regard extérieur du 23/12 : « Caluire apparaît deux fois. Erreur, ou deux contrats ? » Compté dans la source par
    # echeances.compter_titres (contrôle n° 39).
    # un lot tenu par 2 entreprises, déclaré une fois par entreprise, n'est pas 2 contrats (Sénat 2610299)
    if c.get("memes_titres", 1) > c.get("attributaires", 1):
        tags += (f'<span class="tag">Au moins {c["memes_titres"]} contrats distincts portent ce titre chez cet acheteur : '
                 'citez la référence</span>')
    if c.get("lots", 1) > 1:
        tags += f'<span class="tag">{c["lots"]} lots</span>'
    if c.get("attributaires", 1) > 1:
        tags += f'<span class="tag">Tenu par {c["attributaires"]} entreprises</span>'
    acheteur = c.get("acheteur_lisible") or nom_acheteur(c["acheteur"])
    # regard extérieur (24/12, électricien) : « Le Havre alors que je suis dans le 13 ». C'est la ville du siège.
    loin = "siège : " if c.get("dep_acheteur") and str(c["dep_acheteur"]) != str(c.get("dep")) else ""
    ville = f" · {loin}{esc(c['ville'])}" if c.get("ville") and c["ville"].lower() not in acheteur.lower() else ""
    # Une référence de moins de 6 caractères (« M », « 2 ») ne permet pas à l'acheteur de retrouver le marché.
    ref = (f'<p class="ref">Référence du marché à citer : {esc(c["reference"])}</p>'
           if len(c.get("reference") or "") >= 6 else
           # contrôle n° 23 : 15 fiches sans référence, publiée tronquée par la source (« 2 », « S25 »)
           # contrôle n° 31 : « S25 » est publié, mais l'acheteur l'emploie pour 9 marchés : on le dit
           (f'<p class="ref">Référence « {esc(c["reference"])} », trop courte pour désigner ce seul marché : citez aussi '
            if (c.get("reference") or "").strip() else '<p class="ref">Référence non publiée par l\'acheteur : citez ')
           + f'l\'objet et la date de signature ({datetime.fromisoformat(c["notifie_le"]):%d/%m/%Y}).</p>')
    # regard extérieur 22/12 : « 1 000 000 € sur 48 mois, ça fait combien par an ? »
    par_an = (f'<br><small>soit {euro(round(par_annee(c)))} par an</small>'
              if (c.get("duree_mois") or 0) > 12 and not fin2 else "")
    if fin2:        # regard extérieur du 23/12 (couvreur, Baugé) : « c'est à moi de le calculer »
        bas, haut = sorted(round(c["montant"] * 12 / n) for n in (c["duree_mois"], c["duree_autre"]))
        par_an = f"<br><small>soit {euro(bas)} à {euro(haut)} par an, selon la durée</small>"
    if c.get("duree_origine"):    # contrôle n° 59
        par_an = f'<br><small>montant prévu à la signature pour {c["duree_origine"]} mois</small>'
        tags += (f'<span class="tag">Durée changée en cours de contrat : {c["duree_origine"]} mois à la signature, '
                 f'{c["duree_mois"]} aujourd\'hui</span>')
    if c.get("montant_flou"):     # contrôle n° 58 : une année ou toute la durée, la source ne permet pas de trancher
        par_an = ""
        tags = ('<span class="tag fort">Montant à vérifier : la source ne dit pas s\'il vaut pour un an ou pour toute la '
                'durée. Demandez-le à l\'acheteur</span>') + tags
    if symbolique(c):
        par_an = ""
        tags = tags.replace("Le montant est en général un maximum, pas une somme garantie", "Demandez-lui le montant")
    if c.get("montant_autre"):
        par_an = ""
        tags = (f'<span class="tag fort">Deux montants publiés : {euro(c["montant"])} dans les données des contrats signés, '
                f'{euro(c["montant_autre"])} dans <a href="https://www.boamp.fr/pages/avis/?q=idweb:{esc(c["montant_autre_avis"])}" '
                'target="_blank" rel="noopener">l\'avis d\'attribution ↗</a>. Demandez à l\'acheteur lequel est le bon</span>') + tags
    if dit := MONTANTS_ORIGINE.get(((c.get("acheteur_siret") or "")[:9], c.get("reference"))):
        tags = (f'<span class="tag fort"><a href="https://www.boamp.fr/pages/avis/?q=idweb:{dit[1]}" target="_blank" rel="noopener">'
                f"L'avis d'origine ↗</a> annonçait {esc(dit[0])} : demandez à l'acheteur combien il a vraiment dépensé</span>"
                + tags.replace(". Le montant est en général un maximum, pas une somme garantie", ""))
    titre, cadre = titre_clair(c.get("objet_lisible") or propre(c["objet"]))
    titre = re.sub(r"\bsis (?=du (?:Haut|Bas)-Rhin)", "SIS ", titre)      # service d'incendie et de secours (contrôle n° 58)
    if cadre and "Accord-cadre" not in tags:
        tags += CADRE_TAG
    # Deux regards extérieurs (23 et 31/12) : le montant est en gros, la réserve en petit plus bas. Elle est écrite sous le montant.
    if "Le montant est en général un maximum" in tags and not c.get("montant_flou") and not c.get("montant_autre"):
        par_an += ("" if par_an else "<br>") + "<small>en général un maximum</small>"      # deux <small> de suite : un <br> ferait une ligne vide
        tags = tags.replace("Le montant est en général un maximum, pas une somme garantie", "Le montant n'est pas garanti")
    return avec_sigles(f"""<li class="c" data-m="{PETIT_MARCHE if symbolique(c) or c.get("montant_flou") else int(par_annee(c))}"><p class="quoi">{esc(typo(titre))}</p>
<p class="qui">{esc(acheteur)}{ville}</p>
<dl class="faits"><div><dt>Fin estimée</dt><dd>vers {d:%m/%Y}</dd></div>
<div><dt>{"Montant publié" if c.get("montant_flou") or c.get("montant_autre") else "Montant, toute la durée"}</dt><dd>{"non connu<br><small>l'acheteur a écrit 1 000 € sur 22 contrats très différents</small>" if symbolique(c) else euro(c['montant']) + par_an}</dd></div>
<div><dt>Durée</dt><dd>{c['duree_mois']}{f" ou {c['duree_autre']}" if fin2 else ""} mois</dd></div></dl>
<div class="tags">{tags}</div>
{ref}{bloc_contact(c, place)}{message_pret(c)}{rappel_agenda(c, titre, acheteur)}</li>""")


TABLE_ACCENTS = apprendre([])   # table apprise sur toute la source (accents_table.json)


_NOMS_SIRENE = None
# SIREN que le répertoire ne diffuse pas (défense). 130001902 : l'avis « DID SDS » du même SIREN écrit « ministère
# des Armées » et « direction d'infrastructure de la défense » (lu le 22/12/2026, contrôle n° 29) ; les « SID Nord-Ouest,
# Sud-Est… » sont ses services d'infrastructure.
_SIREN_NON_DIFFUSES = {"130001902": "MINISTERE DES ARMEES"}
# Nom SIRENE abrégé au point d'être illisible : 120010038 « DIR ADMINISTRATION GENER ET EQUIPEMENT », activité 84.23Z
# (Justice) lue au répertoire le 22/12/2026 : la direction de l'équipement du ministère de la Justice (« DI Bordeaux »).
_SIREN_MIEUX = {"120010038": "MINISTERE DE LA JUSTICE"}
_ABREV_SIRENE = {"SCE": "SERVICE", "SYND": "SYNDICAT", "ETS": "ETABLISSEMENT", "CONSTR": "CONSTRUCTION",
                 "AMENAG": "AMENAGEMENT", "AMENA": "AMENAGEMENT", "TRAIT": "TRAITEMENT", "INTER": "INTERCOMMUNAL",
                 "SI": "SYNDICAT INTERCOMMUNAL", "DIR": "DIRECTION", "GENER": "GENERALE"}


def _developpe_sigle(sigle: str, texte: str) -> str | None:
    """« SCB.. » et « … blanchisseries du Service Central des Blanchisseries de l'Assistance Publique » → « Service
    Central des Blanchisseries » : les initiales en capitales épellent le sigle (contrôle n° 32). Petits mots en
    minuscules permis entre deux ; rien d'autre."""
    lettres = re.sub(r"[^A-Z]", "", sans_accent(sigle).upper())
    if not 3 <= len(lettres) <= 6:     # 2 lettres (« UG ») : n'importe quelle paire de mots y répond (revue)
        return None
    mots = re.findall(r"[A-Za-zÀ-ÿ][\wÀ-ÿ'’-]*", texte or "")
    for i, w in enumerate(mots):
        if not w[0].isupper() or sans_accent(w[0]).upper() != lettres[0]:
            continue
        pris, j, k = [], i, 0
        while j < len(mots) and k < len(lettres):
            m = mots[j]
            if m[0].isupper():
                if sans_accent(m[0]).upper() != lettres[k]:
                    break
                k += 1
            elif sans_accent(m).lower() not in ("de", "des", "du", "d", "l", "la", "le", "et", "pour", "en") \
                    and not re.fullmatch(r"[dl]['’]\w+", m):
                break
            pris.append(m)
            j += 1
        if k == len(lettres) and len(pris) >= len(lettres):
            return " ".join(pris)
    return None


def _nom_sirene(ao: dict, nom: str) -> str | None:
    """« UG 02 » → « UGECAM d'Aquitaine (UG 02) » : nom lu au répertoire SIRENE par noms_acheteurs.py (contrôle
    n° 26). Le sigle d'origine reste entre parenthèses : il porte souvent le lieu (« SDIS 29 », « 63 CHU »)."""
    global _NOMS_SIRENE
    from noms_acheteurs import sigle_seul, siret_avis
    if not sigle_seul(nom):
        return None
    if _NOMS_SIRENE is None:
        f = Path(__file__).parent / "out" / "noms_acheteurs.json"
        _NOMS_SIRENE = json.loads(f.read_text()) if f.exists() else {}
    d = ao.get("donnees")
    try:
        d = json.loads(d) if isinstance(d, str) else (d or {})
    except ValueError:
        return None
    siret = siret_avis(d, _feuilles) or ""
    lu = _SIREN_MIEUX.get(siret[:9]) or (_NOMS_SIRENE.get(siret) or {}).get("nom") \
        or _SIREN_NON_DIFFUSES.get(siret[:9])
    if not lu:
        intitule = " ".join(v for c, v in _feuilles(d) if re.search(r"(/intitule|/description|cbc:Name(/#text)?)$", c))
        clair = _developpe_sigle(nom, html.unescape(intitule))
        return f"{clair} ({re.sub(r'[().]', '', nom).strip()})" if clair else None
    lu = " ".join(_ABREV_SIRENE.get(w, w) for w in lu.split())
    # le sigle lui-même, ou un morceau du sigle (« CITIA », « S PLM » → « SPLM », « BRL - DAP » → « BRL ») : rien à gagner
    if re.sub(r"[^a-z]", "", sans_accent(lu).lower()) in re.sub(r"[^a-z]", "", sans_accent(nom).lower()):
        return None
    sigle = re.sub(r"\s+", " ", re.sub(r"[().]", " ", nom.replace("\xa0", " "))).strip()
    sigle = re.sub(r"\bOph\b", "OPH", sigle)      # « Oph 05 », « Oph 65 » : écrits ainsi par la source (01/01/2027)
    propre_ = nom_acheteur(corriger(casse(lu.title()), TABLE_ACCENTS))
    return propre_ if sans_accent(sigle).lower() in sans_accent(propre_).lower() else f"{propre_} ({sigle})"


def acheteur_avis(ao: dict) -> str:
    """Nom de l'acheteur d'un avis. Certains avis mettent l'objet à sa place (« l'exploitation des installations
    de chauffage… », contrôle n° 11) : on affiche alors « Acheteur public de <ville> », lue dans l'avis."""
    nom = html.unescape(ao.get("nomacheteur") or "").strip()
    if nom == "S PLM":      # 26-119741 : le champ officiel dit « SPLM »
        return "SPLM"
    lisible = _nom_sirene(ao, nom)
    if lisible:
        return lisible
    # « 35 CHU » sans SIRET : l'avis portait sur le CH Guillaume Régnier, pas sur le CHU (contrôle n° 28). Le nom
    # écrit dans l'objet passe avant le sigle, que `nom_acheteur` ne fait qu'étendre.
    if re.fullmatch(r"(\d{2,3}|2[AB])\s*[-–]?\s*(CHI|CHU|CHR|CHRU|CH)", nom, flags=re.I):
        cite = re.search(r"\b((?i:centre hospitalier|groupe hospitalier|h[oô]pital))\s+((?i:d[eu]s?\s+|de l['’]\s*|d['’])?"
                         r"[A-ZÀ-Ý][\wÀ-ÿ'’-]+(?:\s+[A-ZÀ-Ý][\wÀ-ÿ'’-]+){0,3})", html.unescape(ao.get("objet") or ""))
        if cite:
            return nom_acheteur(corriger(f"{cite.group(1)} {cite.group(2)}", TABLE_ACCENTS))
    # (un nom en minuscule est souvent juste : « mairie d'Audeux », « in'li Aura ») : seuls les mots d'un objet comptent
    if nom and not (re.match(r"(?i)(l'|le |la |les )?(exploitation|travaux|maintenance|entretien|"
                                                  r"fourniture|r[ée]alisation|march[ée])\b", nom)):
        return nom_acheteur(corriger(nom, TABLE_ACCENTS))
    d = ao.get("donnees")
    try:
        d = json.loads(d) if isinstance(d, str) else (d or {})
    except ValueError:
        d = {}
    # la ville de l'organisation désignée comme acheteur, pas celle du tribunal ou de la plateforme (revue n° 12)
    villes = [v for v in [_cp_acheteur_eforms(d, "cbc:CityName")] if v] or \
        [v.strip() for c, v in _feuilles(d) if c.endswith("organisme/ville")]
    return f"Acheteur public de {casse(villes[0].title())}" if villes else "Acheteur public"


# 26-111095, lycées d'Auvergne-Rhône-Alpes : le maximum écrit (1,8 M€ sur 6 ans pour le plus petit lot, 300 000 € par
# an tout juste) « ne concerne que la partie à bons de commande » ; l'exploitation au forfait s'y ajoute.
GROS_LUS = {"26-111095"}
# Plafond par an du lot de ce métier, écrit dans le seul texte d'un avis à plusieurs lots (contrôle n° 46) : 32 avis sur
# 1 351 ont un plafond écrit que nos règles ne lisaient pas, 2 seulement au-delà du seuil avec plusieurs lots.
PLAFONDS_LUS = {("26-121623", "peinture"): 325_000,     # Alpes-Maritimes, lot 2 : 1 300 000 € sur 4 ans
                ("26-114585", "electricite"): 350_000, ("26-114585", "menuiserie"): 350_000}    # Paris 1, lots 1 et 7


# Montants écrits en toutes lettres dans l'avis, lot par lot, que la lecture automatique ne sait pas rattacher au bon lot.
# Regard extérieur du 24/12 (plombier, Rhône) : « je ne sais pas si le marché est à ma taille ». Lus à la main le
# 24/12/2026. (avis, métier) : (texte affiché, nombres à retrouver dans l'avis, gros marché ou non). Si un nombre n'est plus
# dans l'avis, rien ne s'affiche et la mise à jour le signale.
MONTANTS_ECRITS = {
    # avis à candidature revenus le 01/01/2027, lus en entier
    ("26-113292", "electricite"): ("Travaux au forfait, plus des commandes : au plus 2 000 000 € par an de commandes", (2000000,), True),
    ("26-114319", "electricite"): ("De 750 000 à 3 000 000 € par an et par lot", (750000, 3000000), True),
    ("26-118375", "cvc"): ("Un forfait, plus des commandes : au plus 200 000 € de commandes, toute la durée", (200000,), None),
    # SDE 22, un lot par département, case « estimation » de chaque lot lue le 31/12/2026
    ("26-121776", "electricite"): ("Estimé : Finistère 2 600 000 €, Côtes-d'Armor 5 100 000 €, Ille-et-Vilaine 2 500 000 €, Loire-Atlantique 4 400 000 €, Maine-et-Loire 10 000 000 €",
                                   (2600000, 5100000, 2500000, 4400000, 10000000), None),
    # Université Paris 1, maximum annuel écrit pour chaque lot (contrôle n° 89) : lots 1, 2, 4, 6 et 7
    ("26-114585", "electricite"): ("Au plus 350 000 € par an", (350000,), None), ("26-114585", "cvc"): ("Au plus 300 000 € par an", (300000,), None),
    ("26-114585", "peinture"): ("Au plus 250 000 € par an", (250000,), None), ("26-114585", "couverture"): ("Au plus 200 000 € par an", (200000,), None),
    ("26-114585", "menuiserie"): ("Au plus 350 000 € par an", (350000,), None),
    ("26-125823", "electricite"): ("Au plus 30 000 € par an", (30000,), None),        # Épagny Metz-Tessy, feux tricolores, 12 mois renouvelable 3 fois
    # avis entrés par la lecture des lots, lus le 30/12/2026
    ("26-115641", "electricite"): ("Au plus 200 000 € par an", (200000,), None), ("26-115641", "couverture"): ("Au plus 200 000 € par an", (200000,), None),
    ("26-115641", "cvc"): ("Au plus 180 000 € par an", (180000,), None), ("26-115641", "peinture"): ("Au plus 180 000 € par an", (180000,), None),
    ("26-115641", "menuiserie"): ("Au plus 300 000 € par an", (300000,), None),
    ("26-121736", "electricite"): ("Un forfait, plus des commandes : au plus 200 000 € de commandes (électricité), 110 000 € (photovoltaïque)", (200000, 110000), None),
    ("26-121736", "couverture"): ("Un forfait, plus des commandes : au plus 975 000 € de commandes", (975000,), None),
    ("26-121736", "peinture"): ("Un forfait, plus des commandes : au plus 60 000 € de commandes", (60000,), None),
    ("26-121736", "cvc"): ("Un forfait, plus des commandes : au plus 65 000 € de commandes", (65000,), None),
    ("26-121293", "electricite"): ("Un forfait, plus des commandes : au plus 60 000 € de commandes (lot 6)", (60000,), None),
    ("26-121293", "cvc"): ("Un forfait, plus des commandes : au plus 38 000 € de commandes", (38000,), None),
    ("26-121293", "peinture"): ("Un forfait, plus des commandes : au plus 19 000 € de commandes", (19000,), None),
    ("26-124893", "electricite"): ("Un forfait, plus des commandes : au plus 50 000 € de commandes", (50000,), None),
    ("26-120177", "cvc"): ("Au plus 100 000 € par an", (100000,), None), ("26-120177", "menuiserie"): ("Au plus 100 000 € par an et par lot", (100000,), None),
    ("26-120580", "couverture"): ("Au plus 330 000 € par an ; la ville en prévoit 150 000 €", (330000, 150000), None),
    ("26-120580", "peinture"): ("Au plus 70 000 € par an ; la ville en prévoit 30 000 €", (70000, 30000), None),
    ("26-120580", "menuiserie"): ("Au plus 70 000 € par an ; la ville en prévoit 50 000 €", (70000, 50000), None),
    # avis entrés le 30/12, lus en entier
    ("26-125317", "electricite"): ("Un forfait, plus des dépannages sur commande : au plus 160 000 € par an", (150000, 10000), None),   # ville 150 000, CCAS 10 000
    ("26-125417", "cvc"): ("Un forfait, plus des commandes : au plus 150 000 € de commandes, toute la durée", (150000,), None),
    ("26-125454", "couverture"): ("Au plus 100 000 € par période, 4 périodes au plus", (100000,), None),
    ("26-125359", "cvc"): ("Au plus de 1 600 000 à 2 400 000 € selon le lot ; l'avis ne dit pas si le forfait est compris", (1600000, 2400000), None),
    # contrôle n° 75 : la case « estimation » de l'avis porte le maximum ; l'estimation est la somme des quatre périodes écrites
    ("26-115924", "couverture"): ("Au plus 1 855 000 € sur 4 ans, estimé 1 655 000 €", (1855000, 360000, 390000, 435000, 470000), None),
    ("26-115924", "electricite"): ("Au plus 1 855 000 € sur 4 ans, estimé 1 655 000 €", (1855000, 360000, 390000, 435000, 470000), None),
    ("26-115924", "cvc"): ("Au plus 1 615 000 € sur 4 ans, estimé 1 445 000 €", (1615000, 315000, 345000, 370000, 415000), None),
    ("26-114012", "electricite"): ("Au plus 400 000 € par an pour ce lot, soit 1 600 000 € sur 4 ans", (400000, 1600000), None),
    # le maximum ne couvre que les commandes, un prix forfaitaire s'y ajoute (« prix mixtes »)
    ("26-115337", "menuiserie"): ("Un forfait, plus des commandes : au plus 40 000 € de commandes, toute la durée", (40000,), None),
    # contrôle n° 76 : minimum et maximum dans la note de chaque lot ; estimation et maximum du même marché
    ("26-120337", "electricite"): ("Au plus : 75 000 € (lot 2), 60 000 € (lot 3), 30 000 € (lot 4)", (75000, 60000, 30000), None),
    ("26-116335", "electricite"): ("Estimé 255 000 €, au plus 600 000 €", (255000, 600000), None),
    # contrôle n° 61 : maximum d'accord-cadre propre à chaque lot (champ FrameworkMaximumAmount), que la fiche taisait
    ("26-113654", "electricite"): ("Au plus 800 000 € pour le lot 2, toute la durée", (800000,), None),
    ("26-123242", "electricite"): ("Au plus, toute la durée : 7 600 000 € (lots 1 et 2), 800 000 € (lot 3)", (7600000, 800000), True),
    ("26-111095", "cvc"): ("Travaux sur commande (P5) : au plus de 1 800 000 à 4 800 000 € selon le lot, l'exploitation s'y ajoute",
                            (1800000, 4800000), True),
    ("26-112899", "couverture"): ("Au plus, par an : 150 000 € (lot 2), 100 000 € (lot 7)", (150000, 100000), False),
    ("26-112899", "peinture"): ("Au plus 150 000 € par an (lot 3)", (150000,), False),
    ("26-112899", "cvc"): ("Au plus 80 000 € par an (lot 4)", (80000,), False),
    ("26-112899", "electricite"): ("Au plus 80 000 € par an (lot 5)", (80000,), False),
    ("26-112899", "menuiserie"): ("Au plus 50 000 € par an (lot 6)", (50000,), False),
    ("26-113549", "cvc"): ("Au plus 300 000 €", (300000,), None),
    ("26-115558", "electricite"): ("Au plus, lot 1 : 200 000 € (Le Mans Métropole) et 1 100 000 € (ville du Mans)",
                                   (200000, 1100000), None),
    ("26-115558", "cvc"): ("Au plus, lot 2 : 200 000 € (Le Mans Métropole) et 1 400 000 € (ville du Mans)",
                           (200000, 1400000), None),
    ("26-115640", "electricite"): ("Estimés par an : 800 000 € (lot 1), 1 600 000 € (lot 2)", (800000, 1600000), True),
    ("26-116654", "electricite"): ("Estimation totale : de 111 200 à 210 400 € selon le secteur (10 lots)", (111200, 210400), False),
    # Lattes, contrôle n° 57 : « les montants comprennent les prestations similaires et les reconductions »
    ("26-116812", "cvc"): ("Estimé : 600 000 € pour chacun de ces lots, sur 4 ans au plus, soit environ 150 000 € par an", (600000,), None),
    ("26-116812", "electricite"): ("Estimé : 1 000 000 € pour ce lot, sur 4 ans au plus, soit environ 250 000 € par an", (1000000,), None),
    ("26-116812", "menuiserie"): ("Estimé : 1 200 000 € pour ce lot, sur 4 ans au plus, soit environ 300 000 € par an", (1200000,), None),
    ("26-116812", "peinture"): ("Estimé : 1 600 000 € pour ce lot, sur 4 ans au plus, soit environ 400 000 € par an", (1600000,), None),
    ("26-116812", "couverture"): ("Estimé : 2 000 000 € pour ce lot, sur 4 ans au plus, soit environ 500 000 € par an", (2000000,), None),
    ("26-117120", "electricite"): ("Au plus 150 000 € la première période, puis 75 000 € par période", (150000, 75000), None),
    ("26-117144", "electricite"): ("Bons de commande : au plus 168 000 € par lot, toute la durée", (168000,), None),
    ("26-117323", "electricite"): ("Au plus, par an : 350 000 € (lot 1), 150 000 € (lot 2)", (350000, 150000), None),
    ("26-117440", "electricite"): ("90 200 €, puis 139 625 € et 117 175 € (tranches optionnelles)", (90200, 139625, 117175), None),
    ("26-117980", "electricite"): ("Au plus 2 000 000 € (lot 1, entretien), 2 525 000 € (lot 2, travaux neufs)",
                                   (2000000, 2525000), True),
    ("26-118842", "electricite"): ("Lot 1 : 120 000 € estimés, plus 40 000 € au plus sur commande", (120000, 40000), None),
    ("26-119124", "electricite"): ("Estimé pour toute la durée : 120 000 € (lot 1), 72 000 € (lot 2)", (120000, 72000), False),
    ("26-119575", "cvc"): ("Au plus 200 000 €, toute la durée", (200000,), None),
    ("26-120818", "couverture"): ("Au plus, par an : de 1 125 000 à 1 565 000 € selon le lot", (1125000, 1565000), True),
    ("26-121437", "electricite"): ("Sur commande, au plus par an : 150 000 € ou 250 000 € selon le lot", (150000, 250000), None),
    ("26-121623", "electricite"): ("Estimé par an : 200 000 €", (200000,), False),
    ("26-121623", "peinture"): ("Estimé par an : 225 000 €", (225000,), False),
    ("26-121623", "couverture"): ("Estimé par an : 50 000 €", (50000,), False),
    ("26-122232", "cvc"): ("Au plus 400 000 € par an et par lot", (400000,), None),    # contrôle n° 54 : le champ dit « estimation »
    ("26-123004", "couverture"): ("Estimés : 338 658 € (lot 3), 615 807 € (lot 4)", (338658, 615807), None),
    ("26-123004", "peinture"): ("Estimé : 67 595 €", (67595,), None),
    ("26-123004", "cvc"): ("Estimé : 1 318 037 €", (1318037,), None),
    ("26-123004", "electricite"): ("Estimé : 151 631 €", (151631,), None),
    ("26-123185", "menuiserie"): ("Au plus 2 000 000 € pour la première période", (2000000,), None),
    ("26-124245", "couverture"): ("Au plus 10 000 000 € sur 3 ans (lot 2, toitures)", (10000000,), True),
    ("26-124985", "cvc"): ("Estimé : 388 000 €", (388000,), None),
    # contrôle n° 56 : le champ « estimation » porte le maximum écrit dans le texte (21 avis dont l'estimation côtoie un maximum, lus)
    ("26-104878", "electricite"): ("Au plus 4 000 000 € par an", (4000000,), None),
    ("26-107481", "electricite"): ("Au plus 500 000 € par période, 2 000 000 € en tout", (500000, 2000000), None),
    ("26-114304", "electricite"): ("Au plus 1 000 000 €, toute la durée", (1000000,), None),
    ("26-118515", "electricite"): ("Estimé par an : 1 319 400 €", (1319400,), None),
    ("26-123474", "electricite"): ("Commandes : au plus 500 000 €, le forfait d'entretien s'y ajoute", (500000,), None),
    ("26-103651", "cvc"): ("Commandes : au plus 175 000 €, l'exploitation s'y ajoute", (175000,), None),
    ("26-104171", "cvc"): ("Au plus 200 000 € les 2 premières années, puis 100 000 € par an", (200000, 100000), None),
    ("26-105252", "cvc"): ("Au plus 690 000 €, toute la durée", (690000,), None),
    ("26-118881", "cvc"): ("Au plus 3 000 000 € par an", (3000000,), None),
    ("26-123842", "cvc"): ("Estimé : 60 000 €, l'avis ne dit pas si c'est par an. Au plus 300 000 € en 4 ans", (60000, 300000), None),
    ("26-112770", "couverture"): ("Au plus 700 000 € par période, 1 400 000 € en tout", (700000, 1400000), None),
    ("26-106485", "peinture"): ("Au plus 160 000 € par an", (160000,), None),
    ("26-124098", "electricite"): ("Au plus, par an : 400 000 € (lots 1 et 3), 1 000 000 € (lot 2)", (400000, 1000000), None),
}
# Lus le 24/12/2026 : le montant ne concerne qu'une partie du marché, un autre lot, ou n'est pas celui du marché.
# 26-122127 (Gironde) : la colonne donne le chiffre d'affaires exigé des candidats, affiché à tort comme montant le 24/12
# au soir (contrôle n° 54).
# 26-122523 (Gardanne, 26/12) : 16,6 M€ pour 1 an renouvelable 3 fois, l'avis ne dit pas si c'est par an ou en tout.
# 26-118873 (Annecy) : minimum et maximum « hors prestations à prix forfaitaires »
MONTANTS_SANS_OBJET = {"26-125526", "26-120610", "26-120086", "26-112972", "26-114432", "26-118873", "26-122127", "26-122523", "26-122627", "26-122945", "26-123715"}
SOMME_ECRITE = re.compile(r"\d[\d .,\u202f\xa0]{3,} ?(?:€|euros?\b|EUR\b)", re.I)


def texte_avis(ao: dict) -> str:
    d = ao.get("donnees")
    t = html.unescape(html.unescape(d if isinstance(d, str) else json.dumps(d or {}, ensure_ascii=False)))
    return re.sub(r"\s+", " ", re.sub(r'\\[nrt]|["{}\[\]]', " ", t))


def montant_ecrit(ao: dict, metier: str, texte: str) -> tuple | None:
    """(texte, gros ou non) de la table, si tous ses nombres sont encore dans l'avis."""
    lu = MONTANTS_ECRITS.get((ao.get("idweb"), metier))
    if not lu:
        return None
    colle = re.sub(r"(?<=\d)[ .,\u202f\xa0](?=\d{3}(?!\d))", "", texte)
    if not all(re.search(rf"(?<!\d){n}(?!\d)", colle) for n in lu[1]):
        print(f"  montant écrit à relire : {ao['idweb']} ({metier}), un nombre de la table n'est plus dans l'avis")
        return None
    return re.sub(r"(?<=\d) (?=\d{3}\b)", "\u202f", lu[0]).replace(" €", "\xa0€"), lu[2]


def sommes_non_lues(texte: str) -> list:
    """Phrases de l'avis qui portent un montant de marché, sans les pénalités, garanties et chiffres d'affaires."""
    vues = [texte[max(0, m.start() - 110):m.end() + 25] for m in SOMME_ECRITE.finditer(texte)]
    return [v for v in vues if re.search(r"(?i)maxim|estim|montant|valeur", v) and not re.search(
        r"(?i)p[ée]nalit|caution|chiffre d|assurance|prime|indemnit|avance|tribunal|garantie", v)]


# le maximum ne couvre que les commandes, un forfait s'y ajoute (26-111095 : « ne concerne que la partie à bons de commande »)
EN_PARTIE = re.compile(r"(?i)parties?\W{1,4}(?:accord-cadre|à (?:bons? de )?commande|à prix|unitaire|forfaitaire|globale)|hors prestations|"
                       r"prix mixte|forfait\w*[^.;|]{0,80}bons? de commande|bons? de commande[^.;|]{0,80}forfait")


# toute somme, dans le texte ou dans une case de l'avis, même une pénalité : dans le doute, la fiche ne dit pas « l'avis n'en donne pas »
UN_MONTANT = re.compile(r"(?i)\d[\d\s\xa0\u202f.,]*\s*(?:€|k€|m€|euros?\b|eur\b)|(?:€|\beur\b)[^|\d]{0,12}\d{4}|(?:valeur|amount|montant)[^|]{0,40}\d{4}")


def plafond_lots(ao: dict, plafonds: list) -> tuple | None:
    """(plus petit, plus grand) maximum d'accord-cadre des lots affichés, ou de tous les lots si la fiche n'en nomme aucun.
    Pantin (26-124877, 26/12/2026) : 12 000 000 € par lot au plus, et une fiche sans montant."""
    if not plafonds or ao.get("idweb") in MONTANTS_SANS_OBJET or ao.get("_en_partie"):
        return None
    nommes = [l for l in ao.get("lots_elec") or [] if not l.startswith("Marché entier")]
    vus = []
    for l in nommes:
        m = estime_metier({"_estime": (1, 1, False), "lots_elec": [l]}, plafonds)
        if not m or m[2]:           # un lot affiché sans plafond lisible : on se tait
            return None
        vus.append(m[0])
    if not nommes:
        if len(plafonds) < (ao.get("_combien") or 1):      # des lots sans plafond : « par lot » serait faux
            return None
        vus = [round(m) for _, m in plafonds]
    if min(vus) < 1000 or set(vus) & SEUILS_EUROPEENS:
        return None
    return min(vus), max(vus)


def gros_avis(ao: dict) -> bool:
    """Même seuil que les contrats à renouveler (`gros`), appliqué au montant estimé par an du plus petit lot."""
    if ao.get("idweb") in GROS_LUS:
        return True
    if (ao.get("_ecrit") or (None, None))[1] is not None:       # montant du lot lu dans l'avis : il prime sur la moyenne
        return ao["_ecrit"][1]
    par_an = (ao.get("_estime") or (None, None, False))[1]
    return bool(par_an and par_an > GROS_MARCHE)


def plafonds_ecrits(texte: str) -> list:
    """Montants maximum hors taxes écrits en toutes lettres « pour toute sa durée » ou « sur la durée totale »."""
    duree = r"(?:toute (?:sa|la) dur[ée]e|(?:la|sa) dur[ée]e (?:totale?|globale?|maximale)|l.ensemble de la dur[ée]e)"
    somme = r"(\d{1,3}(?:[ \u202f\xa0.]\d{3})+|\d{4,9})(?:[.,]\d\d)?\s*(?:€|euros?(?:\(s\))?)"
    out = []
    for m in re.finditer(rf"(?i)maximum(?! annuel)[^;:\d]{{0,60}}?:?\s*{somme}[^;\d]{{0,60}}?{duree}|"
                         rf"maximum (?:sur|pour) {duree}[^;\d]{{0,60}}?{somme}", texte):
        out.append(float(re.sub(r"\D", "", m.group(1) or m.group(2))))
    return [x for x in out if x >= 1000]


def plafonds_annuels(texte: str) -> list:
    """Montants maximum par an écrits en toutes lettres : « montant maximum annuel est de 520 000 € » (26-121140),
    « Montants Maximums sur 1 an €TTC 500 000 € HT » (26-121327)."""
    somme = r"(\d{1,3}(?:[ \u202f\xa0.]\d{3})+|\d{4,9})(?:[.,]\d\d)?\s*(?:€|euros?(?:\(s\))?)"
    vus = re.findall(rf"(?i)maxim\w* (?:annuel|sur 1 an)\b[^;\d]{{0,60}}?{somme}", texte)
    return [x for x in (float(re.sub(r"\D", "", v)) for v in vus) if x >= 1000]


SEUILS_EUROPEENS = {5_186_000, 5_225_000, 5_350_000, 5_382_000, 5_404_000, 5_538_000, 5_548_000}


def estime_avis(ao: dict) -> tuple:
    """(montant estimé du plus petit lot, par an) lu dans l'avis, ou (None, None). Contrôle n° 15 : un
    accord-cadre de peinture à 5 M€ en un seul lot était présenté comme à portée d'un artisan ; la règle des
    « gros marchés » (plus de 300 000 € par an et par entreprise) ne valait que pour les contrats à renouveler.
    Le plus petit lot compte : un avis alloti garde des lots à la portée d'un artisan."""
    d = ao.get("donnees")
    try:
        d = json.loads(d) if isinstance(d, str) else (d or {})
    except ValueError:
        return None, None, False
    par_lot, global_, mois, lots = [], [], [], 0
    # contrôle n° 33 : Université de Lille, 35 M€ en 4 lots sur 8 ans, sans « EstimatedOverallContractAmount » :
    # seul le plafond de l'accord-cadre est donné. Il ne sert que s'il n'y a aucune estimation.
    plafond_lot, plafond, recond, hautes = [], [], [], []
    for chemin, v in _feuilles(d):
        try:
            x = float(str(v).replace(",", ".").replace(" ", ""))
        except ValueError:
            x = None
        if chemin.endswith("ProcurementProjectLot/cac:ProcurementProject/cac:RequestedTenderTotal/cbc:EstimatedOverallContractAmount/#text") \
                or chemin.endswith("lots/lot/estimationValeur/valeur"):
            par_lot.append(x)
        elif chemin.endswith("RequestedTenderTotal/cbc:EstimatedOverallContractAmount/#text") \
                or chemin.endswith("natureMarche/valeurEstimee/valeur") or chemin.endswith("valeurEstimee/fourchette/valeurBasse"):
            global_.append(x)
        elif chemin.endswith("valeurEstimee/fourchette/valeurHaute"):
            hautes.append(x)
        elif chemin.endswith("efbc:FrameworkMaximumAmount/#text"):
            (plafond_lot if "ProcurementProjectLot" in chemin else plafond).append(x)
        elif chemin.endswith("ContractExtension/cbc:MaximumNumberNumeric"):
            recond.append(x)
        elif chemin.endswith("PlannedPeriod/cbc:DurationMeasure/#text") or chemin.endswith("natureMarche/dureeMois") \
                or chemin.endswith("duree/nbMois"):
            mois.append(x)
        elif chemin.endswith("PlannedPeriod/cbc:DurationMeasure/@unitCode") and mois and mois[-1]:
            mois[-1] *= {"YEAR": 12, "DAY": 1 / 30.4, "WEEK": 7 / 30.4}.get(str(v).upper(), 1)
        # un lot = un identifiant eForms, ou une description de lot (FNSimple, MAPA)
        if re.search(r"ProcurementProjectLot/cbc:ID/#text$|lots/lot/description$", chemin):
            lots += 1
    # contrôle n° 23 : « Montant estimé : 1 € » (SGAMI Sud-Ouest), l'acheteur met 1 pour ne rien dire.
    # Sous 1 000 €, un montant d'avis de travaux n'est pas une estimation : on n'affiche rien.
    par_lot = [x for x in par_lot if x and x >= 1000]
    global_ = [x for x in global_ if x and x >= 1000]
    sur_plafond = not par_lot and not global_
    # Contrôle n° 44 (Charente, 3 M€ sur 4 ans en « valeurHaute » seule) : la fourchette sans minimum donne un plafond.
    # 5 404 000 € n'en est pas un : c'est le seuil européen des marchés de travaux, recopié par trois acheteurs.
    plafond += [x for x in hautes if x and x not in SEUILS_EUROPEENS]
    if sur_plafond:
        par_lot = [x for x in plafond_lot if x and x >= 1000]
        global_ = [x for x in plafond if x and x >= 1000]
    if par_lot:
        montant = min(par_lot)
    elif global_:
        montant = max(global_) / max(lots, 1)
    else:
        # Contrôle n° 38 (SYTRAL, 20 kV du métro) : le plafond n'est écrit que dans le texte. Lu seulement s'il est donné
        # pour toute la durée et si l'avis n'a qu'un lot. Il sert au rangement ; il n'est pas affiché comme estimation.
        texte = html.unescape(html.unescape(json.dumps(d, ensure_ascii=False)))
        plafonds = plafonds_ecrits(texte) if lots <= 1 else []
        par_an = plafonds_annuels(texte) if lots <= 1 and not plafonds else []
        if par_an:      # le plus petit : un avis sans lots décrits peut en citer plusieurs dans son texte
            return round(min(par_an)), min(par_an), True
        if not plafonds:
            return None, None, False
        ans = max(max([m for m in mois if m] or [48]) / 12 * (1 + max([r for r in recond if r] or [0])), 1)
        # Reconductions écrites dans le texte seul (26-107925 : 1 an, renouvelable 3 fois) : 4 ans, la durée maximale
        # habituelle d'un accord-cadre. Sinon 1 M€ sur 4 ans passerait pour 1 M€ par an.
        if not any(recond) and re.search(r"(?i)reconduct|renouvel(?:able|é)", texte):
            ans = max(ans, 4)
        return round(max(plafonds)), max(plafonds) / ans, True
    # durée absente : un accord-cadre ou un contrat d'entretien dure le plus souvent 4 ans (le maximum légal
    # d'un accord-cadre) ; un chantier, moins d'un an
    recurrent = re.search(r"(?i)accord.cadre|maintenance|exploitation|entretien", html.unescape(ao.get("objet") or ""))
    # Un chantier unique se juge sur son montant total : 3,3 M€ de CVC sur 4 ans n'est pas à la portée d'un
    # artisan seul (contrôle n° 18, Béziers). La division par an ne vaut que pour un contrat qui revient.
    ans = max((max([m for m in mois if m] or [48]) / 12), 1) if recurrent else 1
    if sur_plafond:
        # Un plafond d'accord-cadre vaut pour toute sa durée, reconductions comprises (CROUS Lorraine : 1 M€,
        # 1 an reconductible 3 fois). Pas de division par « MaximumOperatorQuantity » : souvent une valeur de
        # forme (Université de Lille tombait à 63 € par an).
        ans = max(max([m for m in mois if m] or [48]) / 12 * (1 + max([r for r in recond if r] or [0])), 1)
        dit = re.sub(r"(?i)(?:\bnon|\bsans|\bpas|\baucune|\bni)\s+(?:\w+\s+){0,2}(?:reconduct|renouvel)\w*|reconduct\w*\s*:\s*non", " ",
                     html.unescape(html.unescape(json.dumps(d, ensure_ascii=False))))
        if any(hautes) and not any(recond) and re.search(r"(?i)reconduct|renouvel(?:able|é)", dit):
            ans = max(ans, 4)       # Champigny (26-118149) : 1,6 M€, 12 mois reconductibles, nombre non donné
        # le plafond sert au rangement ; il n'est pas écrit comme une estimation
        # contrôle n° 56 : il l'était, 7 avis à lot unique disaient « Montant estimé » (26-123020) ; `maximum_avis` l'écrit
        return round(montant), montant / ans, True
    return round(montant), montant / ans, lots > 1


def total_avis(ao: dict) -> tuple | None:
    """(estimation du chantier entier, part de chaque lot donnée ou non), quand l'avis a plusieurs lots et une seule somme pour tous. Regards extérieurs du 26/12
    (Mauguio) : « aucun montant, je ne sais pas si c'est à ma taille », alors que l'avis dit 547 200 € pour 12 lots."""
    d = ao.get("donnees")
    try:
        d = json.loads(d) if isinstance(d, str) else (d or {})
    except ValueError:
        return None
    vus, par_lot = set(), False
    for c, v in _feuilles(d):
        if c.endswith("lots/lot/estimationValeur/valeur") or ("ProcurementProjectLot" in c and c.endswith("cbc:EstimatedOverallContractAmount/#text")):
            par_lot = True
        elif c.endswith("natureMarche/valeurEstimee/valeur") or (c.endswith("RequestedTenderTotal/cbc:EstimatedOverallContractAmount/#text")
                                                               and "ProcurementProjectLot" not in c):
            try:
                vus.add(float(str(v).replace(",", ".").replace(" ", "")))
            except ValueError:
                return None
    vus = {x for x in vus if x >= 1000 and x not in SEUILS_EUROPEENS}
    if not vus:
        bornes = {c.rsplit("/", 1)[-1]: v for c, v in _feuilles(d) if re.search(r"valeurEstimee/fourchette/valeur(Basse|Haute)$", c)}
        try:
            b, h = (float(str(bornes.get(k) or 0).replace(",", ".").replace(" ", "")) for k in ("valeurBasse", "valeurHaute"))
        except ValueError:
            b, h = 0, 0
        if b == h:
            vus = {h} if h >= 1000 and h not in SEUILS_EUROPEENS else set()     # Paris-Belleville (26-122198) : 1 600 000 aux deux bornes
        elif b <= 1 and h >= 20_000 and all(abs(h - x) > 1_000 for x in SEUILS_EUROPEENS) \
                and nb_lots(ao) > 1 and ao.get("idweb") not in MONTANTS_SANS_OBJET:
            return (0, round(h)), par_lot                                       # Fontenay (26-121454) : « 1 à 50 000 € »
    if not vus and nb_lots(ao) > 1 and ao.get("idweb") not in MONTANTS_SANS_OBJET and (f := fourchette_avis(ao)):
        return f, par_lot           # Libourne (26-121989) : 800 000 à 1 500 000 € pour tous les lots, que la fiche taisait
    if len(vus) != 1 or nb_lots(ao) < 2 or ao.get("idweb") in MONTANTS_SANS_OBJET:
        return None
    return round(vus.pop()), par_lot


def maximum_avis(ao: dict) -> tuple | None:
    """(libellé, montant) quand l'avis, à lot unique, ne donne qu'un plafond. Regard extérieur du 23/12 (menuisier) :
    « aucun montant, je ne sais pas si c'est à ma taille ». 13 avis sur 467 lus le 23/12, 12 affichés."""
    montant, _, flou = estime_avis(ao)
    if not montant or not flou:         # une estimation est déjà écrite sur la fiche, ou rien n'est donné
        return None
    d = ao.get("donnees")
    d = json.loads(d) if isinstance(d, str) else (d or {})
    chemins = [c for c, v in _feuilles(d) if v]
    if sum(bool(re.search(r"ProcurementProjectLot/cbc:ID/#text$|lots/lot/description$", c)) for c in chemins) > 1:
        return None
    if any(c.endswith("valeurEstimee/fourchette/valeurHaute") for c in chemins):
        return "Montant estimé, au plus", montant
    texte = html.unescape(html.unescape(json.dumps(d, ensure_ascii=False)))
    if re.search(r"(?i)partie\W{1,4}(?:accord-cadre|à bons de commande|unitaire)", texte):   # SYTRAL 26-123715 : le reste s'y ajoute
        return None
    if any(c.endswith("efbc:FrameworkMaximumAmount/#text") for c in chemins):    # reconductions comprises (champ BT-709)
        return "Maximum, toute la durée", montant
    return ("Maximum, toute la durée" if plafonds_ecrits(texte) else "Maximum par an"), montant


# boîte de service, pas une personne : un e-mail nominatif reste dans l'avis officiel
# (« marchand », « servant », « cellier », « séchet » sont des noms : « march », « serv », « cell », « sec » seuls ne suffisent pas)
BOITE_DE_SERVICE = re.compile(r"(?:^|[._+-])(?:mairie|accueil|secretaria|secretaire|service|technique|travaux|batiment|patrimoine|"
                              r"juridique|courrier|dst|dgs|direction|comptabilite|logistique|unite|cellule|contact|"
                              r"(?:serv|cell|sec)(?![a-z]))|marches?(?![a-z])|achats?(?![a-z])|commande[-_.]?pub|publics?(?![a-z])|consultation")
PAS_L_ACHETEUR = re.compile(r"(?i)@(?:.*\.)?(?:aws-france|marches-publics\.info|achatpublic|maximilien|e-marchespublics|klekoon|"
                            r"dematis|juradm|megalis|ternum-bfc|mpe)\b|greffe|tribunal|accueil-[a-z-]+@justice\.fr|ne-pas-repondre|no-?reply")


# Boîtes de service aux sigles que la règle ne connaît pas (regard extérieur du 26/12, Montreuil : « l'avis donne aussi un
# e-mail, que la fiche ne reprend pas »). Lues une par une le 26/12/2026, dans la case de l'acheteur ; copiées des avis.
MELS_DE_SERVICE = set("""
    appel.offres@dr12.cnrs.fr appel.offres@pariseine.fr bati.gestion@orne.fr commade.pub@cc-paysfouesnantais.fr
    dcppa.sg.drieat-if@developpement-durable.gouv.fr dr14-sfac.immo@cnrs.fr ght.contrat@gh-saintesangely.fr moyens-generaux@pl.chambagri.fr
    sam-occitanie@ird.fr sam.bba.rgna@gendarmerie.interieur.gouv.fr smixte.brouage@charente-maritime.fr
    achatsdr13@dr13.cnrs.fr administration@ehpad-aubeterre.fr assainissement@siadujarnisy.fr
    bal-smp@mairiedraveil.fr bdm@chu-clermontferrand.fr be@ville-quiberon.fr bpcommande@symadrem.fr cavp@cavp.fr
    ccms@cc-massifdusancy.fr ccpg@cc-parthenay-gatine.fr ce.srapa@region-academique-occitanie.fr colleges@sem47.fr
    commandebatimentaire@nouvelle-aquitaine.fr compub@mairie-thionville.fr compub@ville-menton.fr
    cop@valdegaronne.fr cp@pithiveraisgatinais.fr da.dms-cm4p@chu-lyon.fr dacp@bordeaux-metropole.fr
    dafsam@ille-et-vilaine.fr dajap@villejuif.fr dali.cmp@ch-annecygenevois.fr dao@nicecotedazur.org
    dcp-etm@univ-lille.fr dcp@chelles.fr dcp@meaux.fr demandedce@paysdelaloire.fr demat@sdis06.fr
    devpsafcp@valdemarne.fr dfa-bm4@paris.fr dl@valdemarne.fr dms-cm4p@chu-lyon.fr dtp@chu-besancon.fr
    economat@epd-clairvivre.org finances@rilhac-rancon.fr guichet-dmp@marseille.fr immobilier@crous-nantes.fr
    info@saint-nabord.fr info@sccu-colmar.fr info@syane.fr infos@canetenroussillon.fr
    instances@brousurchantereine.fr mapa@guadeloupe.cci.fr marchescg@valdoise.fr marchesiaap@siaap.fr mp@ccrvv.fr
    mp@ville-draguignan.fr sacop@montreuil.fr saj@trifyl.fr sam@ght-guadeloupe.fr sap_pbsg@finistere.fr
    scp@saintjoseph.re scp@viry-chatillon.fr sde03@sde03.fr secdatel@ch-valence.fr sgaf@meuse.fr siem@siem51.fr
    sivom@mouthe.fr sjm@ght-novo.fr smp@mairie-tampon.fr spc@caenlamer.fr spl@po-amenagement.fr urbanisme@scaer.bzh
    ville@maisons-alfort.fr
    cjcght49@chu-angers.fr commande.drac.idf@culture.gouv.fr dcp@u-picardie.fr dha@ght47.fr mp.dap-trl@meteo.fr
    pfra@bretagne.gouv.fr sgami-nord-dagf-bmp-immo@interieur.gouv.fr syndicat.mixte@smirec.fr
    startaura@start-aura.org
""".split())
# numéro mal tapé dans l'avis : 03 29 21 67 31, alors que deux autres avis du Pas-de-Calais donnent 03 21 21 67 31
TELS_FAUX = {"26-116805"}


# Numéros de tribunaux, que des acheteurs recopient dans leur propre case (25/12/2026 : AP-HP 26-117068, CPAM de Meurthe-et-
# Moselle 26-102098). Relevés dans 1 537 avis : donnés pour un tribunal par au moins deux acheteurs, plus Nancy, lu à la main.
# Lignes directes d'un agent (contrôle n° 66, 05 46 01 38 65) : le numéro n'est écrit, dans tous les avis de l'acheteur, qu'à côté du nom de
# la même personne. 381 numéros affichés relevés le 29/12/2026 par outils/tels_personnes.py, 84 signalés, lus un par un : restent
# affichés les standards cités à côté du maire, du président ou du directeur, et les mairies à ligne unique. Contrôle n° 67 : huit de plus,
# dont le numéro diffère du standard que donne l'annuaire de l'administration (Simandres, Péone, Aixe-sur-Vienne...).
TELS_PERSONNES = set("""
0327999675
    0130736356 0139213109 0139702269 0140058065 0140979805 0142343719 0144065692 0145213007 0145663421 0153146952 0161031932
    0164147324 0189684330 0223352196 0223352584 0231571254 0232962291 0238339268 0240167815 0247527048 0297620750 0298930489
    0299023007 0388197942 0426318896 0426734118 0463669263 0466657762 0466685633 0466875041 0467330392 0472004442 0474065975
    0478023096 0473396490 0492794191 0493022390 0493036011 0494189620 0495565112 0555707708
    0483772011 0490499811 0493764401 0492531175 0492541804 0546013865 0557851566 0558721511 0561658837 0562517678 0563928960 0596553592
""".split())
TELS_TRIBUNAUX = set("""
    0130173400 0139205400 0144325151 0144594400 0149202000 0160566630 0223212820 0223212828 0231707272 0232081270
    0235583500 0238775900 0240994600 0255101002 0262924360 0269611856 0299635684 0322336170 0326668687 0359542342
    0380739100 0381826000 0383174343 0383908500 0388212323 0466273700 0467548100 0472607012 0473146100 0476429000
    0478141010 0487635000 0489978600 0491134813 0494427930 0495328866 0549607919 0555339155 0556993800 0559849440
    0562735757 0590384900 0590814538 0596716667
""".split())


# Contacts écrits ailleurs que dans la case de l'acheteur (contrôle n° 65, 28/12/2026) : « l'avis n'en donne pas » était faux.
# Lus un par un : la boîte ou le numéro d'un service, sinon une personne, que la fiche ne recopie pas.
CONTACTS_LUS = {"26-116060": ("04 70 58 85 80", ""),        # secrétariat du SIVOM (contrôle n° 82)
                "26-112848": ("03 21 10 36 36", ""), "26-115978": ("", "contact@ehpadvivre.fr"), "26-118225": ("", "assemblees@unilys.fr"),
                **{i: ("", "") for i in ("26-112899 26-113817 26-113985 26-115780 26-115846 26-116805 26-117591 26-118169 26-119343").split()}}
# Sommes de l'avis qui ne sont pas le montant du marché, lues une par une : fournitures de moins de 150 €, indemnité de 40 €,
# chiffre d'affaires exigé, loyer d'un appartement
MONTANTS_AUTRES = {"26-112362", "26-112972", "26-121824", "26-122127", "26-122945", "26-124675"}


def contact_avis(ao: dict) -> tuple | None:
    """(téléphone, e-mail) de l'acheteur écrits dans l'avis. Regard extérieur du 23/12 (plombier) : « demandez à
    l'acheteur, mais où ? » Au format eForms, l'avis donne aussi le tribunal et l'éditeur de la plateforme : seul
    l'organisme désigné comme acheteur est lu. Ni nom de personne, ni e-mail nominatif, ni portable."""
    d = ao.get("donnees")
    try:
        d = json.loads(d) if isinstance(d, str) else (d or {})
    except ValueError:
        return None

    def cherche(o, cle):
        for k, v in (o.items() if isinstance(o, dict) else ()):
            if k == cle:
                yield from (v if isinstance(v, list) else [v])
            else:
                yield from cherche(v, cle)
        for v in (o if isinstance(o, list) else ()):
            yield from cherche(v, cle)

    def lire(o, *cles):
        for k in cles:
            o = o[0] if isinstance(o, list) and o else o
            o = o.get(k) if isinstance(o, dict) else None
        return _texte(o)

    tels, mels = [], []
    if "FNSimple" in d:
        for c in cherche(d, "communication"):
            tels.append(lire(c, "telContact"))
            # Les Résidences (26-120124) : le numéro est écrit dans la case du nom, seul
            tels += [n for n in [lire(c, "nomContact")] if n and re.fullmatch(r"[\d\s.+()-]+", n)]
            mels += [lire(c, "adresseMailContact"), lire(c, "nomContact")]      # la boîte est souvent mise dans le nom
    elif "MAPA" in d:
        for c in cherche(d, "organisme"):
            tels.append(lire(c, "coord", "tel"))
            mels.append(lire(c, "coord", "mel"))
    else:
        # L'identifiant est tantôt {"#text": "ORG-0001"}, tantôt « ORG-0001 » seul, des deux côtés (26-112464, regard
        # extérieur du 25/12 : 36 avis sur 518 n'avaient aucun contact alors que l'acheteur en donne un).
        def numero(o, *cles):
            return lire(o, *cles, "cac:PartyIdentification", "cbc:ID", "#text") or lire(o, *cles, "cac:PartyIdentification", "cbc:ID")
        acheteurs = [numero(p, "cac:Party") for p in cherche(d, "cac:ContractingParty")]
        for o in cherche(d, "efac:Company"):
            if acheteurs and acheteurs[0] and numero(o) == acheteurs[0]:
                tels.append(lire(o, "cac:Contact", "cbc:Telephone"))
                mels.append(lire(o, "cac:Contact", "cbc:ElectronicMail"))
    tel = mel = ""
    for t in tels:
        n = re.sub(r"\D", "", re.sub(r"\(0\)", "", t or ""))
        n = n[2:] if n.startswith("3333") and len(n) == 13 else n          # « +33 33148706000 »
        n = "0" + n[2:].lstrip("0") if n.startswith("33") and len(n) >= 11 else n
        if not tel and re.fullmatch(r"0[1-59]\d{8}", n) and len(set(n[1:])) > 2 and n not in TELS_TRIBUNAUX | TELS_PERSONNES:
            tel = " ".join(re.findall("..", n))
    for m in mels:
        m = (m or "").strip().lower()
        if not mel and re.fullmatch(r"[a-z0-9._+-]+@[a-z0-9.-]+\.[a-z]{2,}", m) and not PAS_L_ACHETEUR.search(m) \
                and (m in MELS_DE_SERVICE or BOITE_DE_SERVICE.search(m.split("@")[0])):
            mel = m
    if ao.get("idweb") in TELS_FAUX:
        tel = ""
    if tel or mel:
        return tel, mel
    # regard extérieur (27/12, menuiserie, Gironde) : « l'un ou l'autre ? » ; la fiche dit maintenant lequel des deux
    propre = any("@" in (m or "") and not PAS_L_ACHETEUR.search(m.lower()) for m in mels) \
        or any(re.search(r"(?:^0|33)[67]\d{8}$", re.sub(r"\D", "", t or "")) for t in tels) \
        or any("0" + re.sub(r"\D", "", t or "")[-9:] in TELS_PERSONNES for t in tels)        # un portable, une ligne directe
    return ("", "") if propre else None


# Contrat renouvelable ou à tranches : le champ « durée » donne tantôt la première période, tantôt le total.
DUREE_VARIABLE = re.compile(r"(?<!pas )(?<!non )(?<!sans )(?<!sans qu.aucune )recondu[ci]|renouvelables? (?:\d|une|deux|trois|tacite|par|pour|annuel|expres)|"
                            r"renouvellements? possible|periodes confondues|duree maximale|duree maximum|tranches? (?:optionnelle|conditionnelle)")
DELAI_ECRIT = re.compile(r"(?:delai|duree)((?:(?!delai|duree)[^.;]){0,90}?)\b(\d{1,3})(?:[.,]\d+)?\s*(?:\([^)]{1,20}\)\s*)?(mois|semaines|jours|ans?)\b")
DELAI_EXECUTION = re.compile(r"delai (?:global |total )?d'execution(?:(?!delai|\d)[^.;|]){0,110}?(?:\best (?:fixe a|de)|\bfixe a|:)\s*:?\s*"
                             r"(\d{1,3}(?:,\d)?) (semaines|mois)\b(?:(?!delai)[^;|]){0,90}")
# Regard extérieur du 27/12 (Arcachon, 26-119656) : « Durée : 22 semaines » dans le texte, rien sur la fiche. 105 avis sans durée lus.
DUREE_DITE = re.compile(r"(?:\bduree(?: globale| previsionnelle)?(?: du| des)?(?: present| travaux| chantier| marche)*(?: est)?(?: estimee)?(?: de| a)? ?:? |"
                        r"travaux seront executes dans un delai de |ensemble des travaux est de |delai d'execution : )"
                        r"(\d{1,3}) (semaines|mois)\b(?! et )([^;|]{0,40})")
PAS_LE_DELAI = re.compile(r"garantie|parfait achevement|\bgpa\b|\+|superieur|minimum|maximum|par lot|\blots? n?.?\d|periode de preparation de \d")
PAS_LES_TRAVAUX = re.compile(r"validite|recours|offre|garantie|preparation|attestation|paiement|refere|tribunal|contest|publi|moins de|avant|conge")
EN_MOIS = {"MONTH": 1, "WEEK": 7 / 30.4, "DAY": 1 / 30.4, "YEAR": 12, "mois": 1, "semaines": 7 / 30.4, "jours": 1 / 30.4, "an": 12, "ans": 12}


TRANCHE = re.compile(r"(?<!sans )(?<!ni )(?<!aucune )(?<!pas de )\btranches? (?:optionnel|conditionnel)")
# un recours, un paiement, un motif d'attente ou la préparation « non incluse » ne sont pas la durée du marché (28/12, 26-118274, 26-119856)
PAS_LA_DUREE = re.compile(r"non incluse? dans|refere|recours|notification (?:de |du )?(?:rejet|cette decision)|\bsignature du contrat|\bpay(?:e|er|ees|es)\b|paiement|"
                          r"virement|le juge|contestant la validite|delai reglementaire")


def duree_avis(ao: dict) -> str | None:
    """« 7 mois » : la durée écrite dans le champ prévu. Regard extérieur du 23/12 (peintre, Gironde) : 5 fiches sur 6
    sans montant, rien pour juger la taille. Rien si les lots diffèrent, si le contrat se renouvelle ou si le
    texte de l'avis donne un autre délai (26-123982 : 30 mois dans le champ, 18 dans le texte)."""
    d = ao.get("donnees")
    try:
        d = json.loads(d) if isinstance(d, str) else (d or {})
    except ValueError:
        return None
    feuilles = list(_feuilles(d))
    base = "ProcurementProjectLot/cac:ProcurementProject/cac:PlannedPeriod/cbc:DurationMeasure/"
    nombres = [v for c, v in feuilles if c.endswith(base + "#text")]
    unites = [v for c, v in feuilles if c.endswith(base + "@unitCode")]
    try:
        durees = {float(n) * EN_MOIS[u] for n, u in zip(nombres, unites)} if len(nombres) == len(unites) else set()
        durees |= {float(v) for c, v in feuilles if c.endswith(("/natureMarche/dureeMois", "/duree/nbMois"))}
        # Fiches presque vides du 26/12 : la case dit « 60 jours » en texte (26-124449) ou deux dates (26-117695, CAF du Rhône)
        # Lues seulement si la case en mois est vide : un écart de quelques jours effacerait une durée déjà affichée.
        if not durees:
            for c, v in feuilles:
                if c.endswith("/duree/txtLibre") and (m := re.fullmatch(r"\s*(\d{1,3})\s*(jour|semaine|mois|an)s?\s*\.?\s*", v, re.I)):
                    durees.add(int(m[1]) * EN_MOIS["mois" if m[2].lower() == "mois" else m[2].lower() + "s"])
        if not durees:
            debut, fin = ([v[:10] for c, v in feuilles if c.endswith("/duree/" + k) and re.match(r"\d{4}-\d\d-\d\d", v)]
                          for k in ("dateACompterDu", "dateJusquau"))
            if len(debut) == len(fin) == 1:
                j = (date.fromisoformat(fin[0]) - date.fromisoformat(debut[0])).days + 1
                durees.add(round(j / 30.44) if abs(j / 30.44 - round(j / 30.44)) < 0.1 else j / 30.44)
        # Challans (26-121455, contrôle n° 61) : « délai global d'exécution (…) fixé à : 25 semaines », case vide
        if not durees:
            ecrit = sans_accent(re.sub(r"\s+", " ", " | ".join(v for _, v in feuilles))).lower().replace("’", "'")
            durees = {float(m[1].replace(",", ".")) * EN_MOIS[m[2]] for m in DELAI_EXECUTION.finditer(ecrit)
                      if not PAS_LE_DELAI.search(m[0])}
            durees = durees or {float(m[1]) * EN_MOIS[m[2]] for m in DUREE_DITE.finditer(ecrit)
                                if not PAS_LE_DELAI.search(m[3]) and not PAS_LES_TRAVAUX.search(re.split(r" \| |\. ?", ecrit[max(0, m.start() - 80):m.start()])[-1])}
    except (ValueError, KeyError):
        return None
    # eForms compte les reconductions dans un champ à part (26-116688 : 12 mois et 3 reconductions)
    reconduit = any(c.endswith("ContractExtension/cbc:MaximumNumberNumeric") and v.strip() not in ("", "0") for c, v in feuilles)
    if len(durees) != 1 or reconduit:
        return None
    mois = durees.pop()
    texte = sans_accent(" | ".join(v for _, v in feuilles)).lower()
    # Contrôles n° 54 et 63 (Crogny, 26-123849) : une tranche en option faisait taire les 33 mois écrits pour chaque lot
    option = bool(TRANCHE.search(texte))
    # 26-119056 : 15 mois dans la case, « tranche ferme (…) 10 semaines » dans le texte : contredit, rien n'est affiché
    if any(abs(int(m[1]) * EN_MOIS[m[2]] - mois) > 1 for m in re.finditer(r"tranche ferme[^|/]{0,60}?\b(\d{1,3}) (mois|semaines|jours)\b", texte)):
        return None
    texte = re.sub(r"\btranches? (?:optionnel|conditionnel)", "travaux en option", texte)
    if not 1 <= mois <= 240 or DUREE_VARIABLE.search(texte):
        return None
    for m in DELAI_ECRIT.finditer(texte):
        entre, n, unite = m.groups()
        # Regard extérieur du 26/12 (peinture, Saint-Denis, 26-113399) : « dans un délai de 2 mois » est un recours, un paiement
        # ou un marché similaire. 24 avis affichés en perdaient leur durée. Gardé si la phrase parle d'exécuter les travaux.
        avant = texte[max(0, m.start() - 80):m.start()]
        if re.search(r"(?:\bdans (?:un|le) |\bdispose d.un |preparation d.une )$", avant) and not re.search(r"travaux|execut|realis|livr", avant) \
                or "suspension de signature" in entre or PAS_LA_DUREE.search(re.split(r" \| |\. ", texte[max(0, m.start() - 160):m.start()])[-1] + m[0]):
            continue
        if not PAS_LES_TRAVAUX.search(entre) and abs(int(n) * EN_MOIS[unite] - mois) > 1:
            return None
    return _duree_dite(mois) + (EN_OPTION if option else "")


EN_OPTION = "<small>Certains travaux sont en option</small>"
# Contrôle n° 69 (Monte Cristo) : l'option ne porte que sur ces lots, écrits dans l'avis. 13 avis ont une option,
# le contrôle en a relevé 5 rattachées à des lots, relues le 29/12/2026 ; 26-124661 garde la mention, l'option y dépasse ces lots.
OPTION_LOTS_LUS = {"26-118225": {2}, "26-123849": {15}, "26-117655": {1}, "26-116805": {1, 3, 5}}


# Contrôle n° 71 : « variante exigée pour le lot 3 », « les lots 01, 02 et 03 comportent des PSE obligatoires » n'étaient dits nulle part.
# L'offre sans ce prix peut être écartée. 39 avis lus le 29/12/2026, dont 9 qui disent le contraire (« pas de variantes obligatoires »).
_OPTION = r"(?:\bvariantes?\b|\bpse\b|prestations? supplementaires?)"
_EXIGE = r"(?:exigee?s?|obligatoires?|obligatoirement|imposee?s?)"
OPTION_EXIGEE = re.compile(rf"{_OPTION}(?:(?!{_OPTION})[^.|]){{0,90}}?\b{_EXIGE}|chiffrage[^.|]{{0,60}}{_OPTION}[^.|]{{0,30}}obligatoire|reponse a (?:la|ces) pse est obligatoire|"
                           # contrôle n° 80 : l'obligation est écrite avant l'option, ou l'option s'appelle « tranche » (6 avis, 14 fiches sans mention)
                           rf"(?:obligation de (?:faire une proposition|chiffrer|repondre)|(?:doi(?:t|vent)|devront|devra) (?:imperativement|obligatoirement) "
                           rf"(?:chiffrer|remettre|repondre|proposer))[^.|]{{0,90}}?{_OPTION}|\bpse\. le candidat est oblige d'y repondre|"
                           r"tranches? optionnelles? a reponse obligatoire")
OPTION_NIEE = re.compile(r"\b(?:pas|aucune?|sans|ni|non)\b|\bne (?:sont|comporte|comprend|prevoit)|\bn'est\b|autorisee?s?\b|facultatives et|visite")
_LOTS_CITES = re.compile(r"\blots?\s*(?:n\s*°?s?\s*)?((?:\d{1,2}[a-z]?\b(?:\s*(?:,|;|-|/|et|&|ainsi que|au?(?!\s*\d+\s*(?:jour|mois|an|h\b|%)))?\s*(?:lots?\s*)?(?:n\s*°\s*)?(?=\d))?)+)")


# Lots relus dans l'avis quand la phrase ne les donne pas d'un seul tenant (29/12/2026)
OPTIONS_LUES = {"26-122929": {5}, "26-124565": set(range(1, 100)), "26-116371": {2},        # contrôle n° 82, phrases lues
                "26-120568": {1, 3, 5, 7}, "26-121455": {1, 2}, "26-123603": {5, 6}, "26-124265": {17}, "26-122627": {1}, "26-112336": set(range(1, 10)),
                # contrôle n° 80, avis lus en entier : obligation pour tout le marché (120007, 118480, 121451, 113985) ou pour les lots écrits
                **dict.fromkeys(("26-120007", "26-118480", "26-121451", "26-113985"), set(range(1, 100))),
                "26-123500": {2}, "26-113598": {1, 3, 4}, "26-122945": {5, 6, 10, 14}, "26-123638": {1, 7}}


def options_exigees(ao: dict) -> set | None:
    """Numéros des lots où une option doit être chiffrée ; ensemble vide si l'avis l'exige sans dire où ; None sinon."""
    if ao.get("idweb") in OPTIONS_LUES:
        return OPTIONS_LUES[ao["idweb"]]
    d = ao.get("donnees")
    try:
        d = json.loads(d) if isinstance(d, str) else (d or {})
    except ValueError:
        return None
    feuilles = list(_feuilles(d))
    texte = " ".join(sans_accent(html.unescape(" | ".join(v for _, v in feuilles))).lower().replace("’", "'").split())
    # « art. 6.5.2 », « 1.5 » : ces points ne finissent pas la phrase
    texte = re.sub(r"(?<=\d)\.(?=\d)|\bart\.", " ", texte)
    # la case officielle des variantes peut dire « required » sans un mot dans le texte
    lots, trouve = set(), any(c.endswith("VariantConstraintCode/#text") and v == "required" for c, v in feuilles)
    for m in OPTION_EXIGEE.finditer(texte):
        debut = max(texte.rfind(". ", 0, m.start()), texte.rfind("| ", 0, m.start()), 0)
        fin = min(x for x in (texte.find(". ", m.end()), texte.find(" |", m.end()), m.end() + 160) if x >= 0)
        # « aucune variante libre n'est autorisée mais 3 variantes imposées » : le refus porte sur les variantes libres
        avant = re.sub(r"(?:n'est|ne sont) (?:pas )?autorisee?s?", "", texte[max(debut, m.start() - 45):m.start()])
        if OPTION_NIEE.search(avant[-25:] + m[0]):
            continue
        trouve = True
        # « variante exigée pour le lot 3 et prestations supplémentaires pour le lot 7 » : le lot 7 est une autre phrase.
        # Le lot est nommé après l'option, sinon c'est le dernier nommé avant elle.
        apres = re.split(_OPTION, texte[m.end():fin])[0]
        cites = _LOTS_CITES.findall(m[0] + apres) or _LOTS_CITES.findall(texte[debut:m.start()])[-1:]
        if not cites:       # « 1 : Étanchéité. Lot 1 : prestation… » : le lot est nommé juste avant
            avant = re.findall(r"\blot (?:n ?° ?)?0*(\d{1,2})\b|\| 0*(\d{1,2}) : ", texte[max(0, m.start() - 130):m.start()])
            cites = [avant[-1][0] or avant[-1][1]] if avant else []
        for c in cites:     # « lots 1 à 5 » : toute la plage
            lots |= {int(n) for n in re.findall(r"\d+", c)}
            for a, b in re.findall(r"(\d+)\s*au?\s*(?:lots?\s*)?(?:n\s*°\s*)?(\d+)", c):
                lots |= set(range(int(a), int(b) + 1))
    return lots if trouve else None


def option_txt(ao: dict) -> str:
    lots = ao.get("_options")
    if lots is None:
        return ""
    # le numéro est lu sur l'étiquette affichée : l'intitulé brut ne le porte pas toujours
    miens = [re.search(r"(?i)\blot\s*(?:n\s*°\s*)?0*(\d{1,2})(?!\d)", t) for t, _ in etiquettes_utiles(ao)]
    # regard extérieur du 31/12 : « Option à chiffrer obligatoirement : une option obligatoire, ça me fait relire deux fois »
    suite = "donnez aussi leur prix, sinon votre offre peut être écartée</span>"
    if (ao.get("_combien") or 1) == 1:
        return f'<span class="tag fort">Options demandées : {suite}'
    if len(lots) >= ao["_combien"]:
        return f'<span class="tag fort">Options demandées pour chaque lot : {suite}'
    if not lots:
        return ('<span class="tag">Options demandées, avec leur prix, pour certains lots que l\'avis ne nomme pas clairement : '
                "vérifiez pour le vôtre</span>")
    vises = sorted({int(m[1]) for m in miens if m} & lots)
    if not vises and miens and all(miens):
        return ""
    noms = lambda l: ("lots " if len(l) > 1 else "lot ") + " et ".join(", ".join(map(str, l)).rsplit(", ", 1))
    if vises:
        return f'<span class="tag fort">Options demandées pour le{"s" if len(vises) > 1 else ""} {noms(vises)} : {suite}'
    return (f'<span class="tag">Options demandées, avec leur prix, pour le{"s" if len(lots) > 1 else ""} {noms(sorted(lots))} : '
            "le numéro de votre lot est à lire dans le dossier</span>")


def _duree_dite(mois: float) -> str:
    rond = round(mois)
    if mois % 1 == 0.5:                 # 26-122127 : « 11 mois et 2 semaines »
        return f"{int(mois)} mois et demi"
    if mois >= 24 and mois % 12 == 0:
        return f"{rond // 12} ans"
    return f"{rond} mois" if abs(mois - rond) < 0.05 else f"environ {rond} mois"


_NOMBRE = r"(\d{1,2}|une?|deux|trois|quatre|douze|vingt[ -]quatre|trente[ -]six)"
_EN_CHIFFRE = {"un": 1, "une": 1, "deux": 2, "trois": 3, "quatre": 4, "douze": 12, "vingt quatre": 24, "trente six": 36}
_PREMIERE = re.compile(rf"(?:pour une (?:duree|periode)|(?:duree|periode) initiale|hors reconduction\)|\bpour)(?: initiale| ferme| previsionnelle)*"
                       rf"\s*(?:est |fixee a |: )?(?:de |d.\s?)?\(?{_NOMBRE}\)?(?:\s*\(?s?\)?\s*\(?{_NOMBRE}\)?)?\s*(mois|an)s?\b")
_FOIS = re.compile(rf"(?:reconduct|recondui|renouvel)[^.|]{{0,60}}?\b{_NOMBRE}\)?(?:\s*\({_NOMBRE}\))?\s*fois|"
                   rf"(?:reconduit|renouvele)e? pour {_NOMBRE} (?:autres )?periodes annuelles|"      # 26-109755
                   rf"comprend {_NOMBRE}\)?(?:\s*\({_NOMBRE}\))? reconductions|"
                   rf"nombre[^.|]{{0,40}}reconduction[^.|]{{0,30}}?(?:fixee? a|:)\s*{_NOMBRE}")


# Contrôle n° 68 : « Durée 12 mois, reconductible 3 fois » (Metz), « d'un an reconductible 1 fois » (Vedène) n'étaient pas lus
_PERIODE_RECONDUCTIBLE = re.compile(rf"(?<!\d){_NOMBRE}\)?\s*(mois|an)s?\)?,? (?:reconductible|renouvelable)")
_EN_TOUT = re.compile(rf"duree maximale,? toutes periodes confondues,? est (?:de|fixee a) {_NOMBRE}\)? (mois|an)s?\b")
_SE_RENOUVELLE = re.compile(r"(?<!pas )(?<!non )(?<!sans )(?:reconductible|susceptible d'etre (?:reconduit|renouvele)|renouvelable)")


# Durées écrites en toutes lettres que les règles ne lisent pas, relues dans l'avis le 29/12/2026
DUREES_LUES = {
    # avis à candidature revenus le 01/01/2027 ; 26-115521 : « ne comprend pas de tranches optionnelles », la fiche disait le contraire
    "26-113292": "12 ans, de 2028 à 2039", "26-115521": "2 ans de travaux, puis 1 an de garantie",
    # la case dit 18/08/2028, le rectificatif décrit une seconde phase l'été suivant
    "26-113162": "travaux en deux phases, étés 2028 et 2029",
    # 31/12/2026 : lecture des 140 avis affichés sans durée ; les autres n'en écrivent pas, ou se contredisent
    # (26-111695, 26-118956 et 26-119851 : période ferme et total impossibles à démêler)
    "26-114628": "du 31/03/2027 au 10/10/2028", "26-114990": "15 mois, dont 2 de préparation", "26-115635": "24 mois prévus, travaux en option compris",
    "26-117144": "du 01/03/2027 au 28/02/2029, renouvelable", "26-117334": "1 an, renouvelable",
    "26-117986": "10 mois au plus, dont 2 de préparation", "26-118651": "12 mois de travaux, dont 2 de préparation",
    ("26-119145", "electricite"): "10 semaines pour le lot 3, dont 2 de préparation", "26-119608": "1 an, renouvelable",
    "26-120894": "7 mois, préparation comprise", ("26-121155", "electricite"): "7 mois pour le lot 2",
    "26-123742": "17 mois : 2 de préparation, 3 de travaux, 12 de garantie", ("26-124847", "electricite"): "61 mois pour le lot 2, travaux en option compris",
    # Contrôle n° 89 : une durée par lot (Ramonchamp), délai de travaux et durée jusqu'à la fin de la garantie (Saint-Leu)
    ("26-116499", "couverture"): "5 mois pour le lot 5", ("26-116499", "menuiserie"): "3 mois pour le lot 6",
    ("26-116499", "peinture"): "5 mois pour le lot 7",
    "26-122657": "7 mois, dont 2 de préparation", "26-118379": "30 mois, garantie comprise, dont 10 mois de travaux",
    # Durée écrite pour chaque lot, que la fiche taisait ; cases et phrases lues le 30/12/2026
    "26-114743": "13 mois, préparation comprise", "26-122959": "22 mois, préparation comprise", "26-123560": "33 mois, préparation comprise",
    "26-120177": "jusqu'au 21/02/2028, renouvelable une fois 1 an",
    "26-124181": "6 mois pour le lot 3", "26-123740": "2 ans pour le lot d'éclairage", "26-120782": "51 mois pour le lot 2, préparation comprise",
    "26-119180": "jusqu'au 31/12/2033 pour le lot 2", "26-125039": "jusqu'au 31/12/2030 au plus tard, renouvellements compris",
    "26-124832": "4 ans pour vos lots",
    "26-124655": "2 ans, garantie de 12 mois comprise",       # contrôle n° 84
    ("26-124905", "electricite"): "265 jours pour le lot 11", ("26-124905", "cvc"): "265 jours pour le lot 12",
    ("26-124905", "peinture"): "14 jours pour le lot 10", ("26-124905", "couverture"): "3 mois pour le lot 2, 40 jours pour le lot 3",
    ("26-124905", "menuiserie"): "1 mois pour le lot 5, 3 mois pour le lot 7",
    "26-122263": "5 mois", "26-125344": "20 mois",       # contrôle n° 83
    "26-123714": "4 mois pour les lots 4 et 5, 5 mois pour le lot 3",
    # contrôle n° 82 : durée écrite dans une phrase, absente de la fiche ; phrases lues le 30/12/2026
    "26-125541": "3 mois, préparation comprise",
    "26-125021": "14 mois",
    "26-113952": "18 mois et demi, préparation comprise",
    "26-121736": "29 mois de travaux, préparation comprise",
    "26-121293": "18 mois de travaux",
    "26-121833": "11 mois environ, préparation comprise",
    "26-120297": "6 mois environ, préparation comprise",
    "26-113821": "19 mois pour vos lots, préparation comprise",       # lots 2 à 12 ; le lot 1 (3,5 mois) n'est pas de nos métiers
    "26-123500": "25 semaines pour le lot 2, préparation comprise",
    "26-102749": "8 ans pour les lots 1 et 3, 7,7 ans pour les lots 2 et 4",
    "26-122023": "16 semaines au maximum, préparation comprise",       # contrôle n° 81 : écrite dans une phrase
    # contrôle n° 80 : la case et le texte ne disent pas la même chose, la fiche se taisait ; textes lus le 30/12/2026
    "26-111512": "19 mois et 3 semaines, préparation comprise",
    "26-116880": "24 mois, dont 11 mois de travaux environ, préparation comprise",
    "26-119056": "10 semaines, plus 10 et 6 semaines pour les deux tranches en option",
    "26-119085": "60, 65 ou 71 mois selon le lot",
    "26-119478": "28 mois de travaux, préparation comprise",
    "26-119824": "16 mois de travaux, préparation comprise",
    "26-121036": "8 ans au plus, en plusieurs phases de travaux",
    "26-121451": "5 mois, préparation comprise",
    "26-122719": "36 mois de travaux, 17 mois pour certains lots, hors préparation",
    "26-123619": "7 à 11 mois selon le lot",
    "26-123715": "48 mois pour le marché, 84 mois pour les travaux sur commande",
    "26-123982": "18 mois, préparation comprise, avec un arrêt entre juin et octobre 2027",
    "26-125417": "jusqu'au 31/12/2027, renouvelable 3 fois 1 an, 44 mois au plus",
    "26-116335": "jusqu'au 31/12/2027, renouvelable 2 fois 1 an, 31/12/2029 au plus tard",
    "26-113549": "jusqu'au 07/01/2028, renouvelable une fois 12 mois",
    "26-123855": "jusqu'au 31/12/2028, renouvelable 2 fois 12 mois, 4 ans au plus",
    "26-115640": "jusqu'au 31/12/2027, renouvelable 3 fois 1 an",
    "26-114886": "46 mois au plus, renouvellements compris",       # 3 reconductions de 12 mois, du 1er janvier au 31 décembre
}


def _an_mois(mois: float) -> str:
    n = round(mois)
    return f"{n // 12} an{'s' if n > 12 else ''}" if n % 12 == 0 else f"{n} mois"


def duree_renouvelable(ao: dict) -> str | None:
    """« 1 an, renouvelable 3 fois », ou la date de fin écrite. Contrôles n° 54 et 60 : 7 fiches sur 10 taisaient une durée
    ou un montant que l'avis donne. Le champ « durée » porte tantôt la première période, tantôt le total : la première période
    se lit dans le texte, ou dans le champ s'il ne dépasse pas un an. Rien si deux passages se contredisent."""
    d = ao.get("donnees")
    try:
        d = json.loads(d) if isinstance(d, str) else (d or {})
    except ValueError:
        return None
    feuilles = list(_feuilles(d))
    texte = " ".join(sans_accent(html.unescape(" | ".join(v for _, v in feuilles))).lower().replace("-", " ").split())
    chiffre = lambda t: int(t) if t.isdigit() else _EN_CHIFFRE.get(t, 0)
    premieres = set()
    for m in _PREMIERE.finditer(texte):
        avant = texte[max(0, m.start() - 70):m.start()]
        if re.search(r"recondui|reconduct|renouvel|fois[^.|]*$|prolong", avant.split(".")[-1].split("|")[-1]):
            continue            # la durée d'une reconduction, pas la première période
        # « 8 000 000 € HT pour 4 ans » est un total, pas une première période
        if m.group(0).startswith("pour ") and "pour une" not in m.group(0) and re.search(r"(?:ht|ttc|euros?|€|\(s\))\s*$", avant):
            continue
        premieres.add(chiffre(m.group(1)) * (12 if m.group(3) == "an" else 1))
    premieres |= {chiffre(m[1]) * (12 if m[2] == "an" else 1) for m in _PERIODE_RECONDUCTIBLE.finditer(texte)}
    fois = {chiffre(next(g for g in m.groups() if g)) for m in _FOIS.finditer(texte)}
    base = "cac:PlannedPeriod/cbc:"
    try:
        nombres = [float(v) for c, v in feuilles if c.endswith(base + "DurationMeasure/#text")]
        unites = [EN_MOIS[v] for c, v in feuilles if c.endswith(base + "DurationMeasure/@unitCode")]
        champs = {n * u for n, u in zip(nombres, unites)} | {float(v) for c, v in feuilles if c.endswith(("/natureMarche/dureeMois", "/duree/nbMois"))}
        fois |= {int(v) for c, v in feuilles if c.endswith("ContractExtension/cbc:MaximumNumberNumeric") and v.strip() not in ("", "0")}
        debuts, fins = ({date.fromisoformat(v[:10]) for c, v in feuilles if re.search(rf"{base}{x}Date(?:/#text)?$", c)} for x in ("Start", "End"))
    except (ValueError, KeyError):
        return None
    if len(champs) > 1 or len(fois) > 1 or len(premieres) > 1 or len(fins) > 1:
        return None
    if re.search(r"de la notification (?:jusqu.)?au \d", texte):       # 26-115640 : première période jusqu'au 31/12/2027, 12 mois dans le champ
        return None
    n, champ, premiere = next(iter(fois), 0), next(iter(champs), 0), next(iter(premieres), 0)
    if fins and not champ and len(debuts) == 1:
        fin, mois = fins.pop(), 0
        mois = (fin - debuts.pop()).days / 30.4
        if not n:
            return None if mois < 1 or DUREE_VARIABLE.search(texte) else f"jusqu'au {fin:%d/%m/%Y}"
        if 1 <= mois <= 13:
            return f"jusqu'au {fin:%d/%m/%Y}, renouvelable {n} fois"
        return f"jusqu'au {fin:%d/%m/%Y} au plus tard, renouvellements compris" if round(mois / 12) == 1 + n else None
    if not n and 1 <= champ <= 12 and premiere in (0, champ) and _SE_RENOUVELLE.search(texte.replace("’", "'")):
        # Contrôle n° 68 (Champigny, 26-118149) : 1 600 000 € au plus, et rien pour dire sur combien de temps
        en_tout = {chiffre(m[1]) * (12 if m[2] == "an" else 1) for m in _EN_TOUT.finditer(texte)}
        if len(en_tout) == 1 and max(en_tout) > champ:
            return f"{_an_mois(champ)}, renouvelable, {_an_mois(max(en_tout))} au plus"
        return f"{_an_mois(champ)}, renouvelable (nombre de fois non écrit)"
    # 29/12/2026 : 48 mois dans la case et des reconductions. Un accord-cadre ne dépasse pas quatre ans (article L2125-1 du code
    # de la commande publique) : la case porte donc le total (26-115915 : « 2 reconductions tacites de 12 mois chacune »).
    listes = [v for c, v in feuilles if c.endswith("ContractingSystemTypeCode/@listName")]
    codes = [v for c, v in feuilles if c.endswith("ContractingSystemTypeCode/#text")]
    cadres = [v.startswith("fa-") for l, v in zip(listes, codes) if l == "framework-agreement"]
    if n and not premiere and champ == 48 and len(listes) == len(codes) and cadres and all(cadres):
        return "4 ans au plus, renouvellements compris"
    if not 1 <= n <= 4:
        return None
    if not premiere and 1 <= champ <= 12:
        premiere = champ
    if not premiere or champ and premiere > champ + 1 or premiere * (1 + n) > 121:
        return None
    # Valence (26-120183) : 2 ans puis 1 an. « 2 ans, renouvelable 1 fois » se lirait 4 ans : le total ou rien de trompeur
    if n == 1 and premiere + 1 < champ < 2 * premiere - 1:       # regard extérieur (29/12, Meyzieu) : « 2 ans renouvelés une fois, ça fait 4 »
        return f"{_an_mois(premiere)}, puis {_an_mois(champ - premiere)} de plus au maximum"
    if champ > premiere + 1 and (premiere != 12 or round(champ) != 12 * (1 + n)):
        return f"{_an_mois(premiere)}, renouvelable {n} fois, {_an_mois(champ)} au plus"
    if premiere != 12:
        return f"{_an_mois(premiere)}, puis {n} renouvellement{'s' if n > 1 else ''} possible{'s' if n > 1 else ''}"
    return f"1 an, renouvelable {n} fois"


def numeros_par_rang(d: dict) -> dict:
    """Format simple : le rang d'un lot n'est son numéro que si un lot suivant, écrit avec son numéro, tombe au même
    rang. Regard extérieur du 23/12 (couvreur, Cholet 26-118601) : le 14e lot s'intitule « 14a », donc les 13 lots
    d'avant, sans numéro, sont les lots 1 à 13. Après ce lot, le rang ne prouve plus rien (« 14b » est le 15e)."""
    lots = ((d["FNSimple"].get("initial") or {}).get("lots") or {}).get("lot") or []
    noms = [str(l.get("description") or "").strip() for l in (lots if isinstance(lots, list) else [lots]) if isinstance(l, dict)]
    ecrits = []
    for nom in map(html.unescape, noms):
        m = (re.match(r"(?i)^\s*(?:lot\s*)?(?:n\s*°\s*)?0*(\d{1,2})\s*[a-z]?\s*[:\-–.]", nom)
             or re.search(r"(?i)\blot\s*(?:n\s*°\s*)?0*(\d{1,2})(?!\d)", nom))
        ecrits.append(int(m.group(1)) if m else None)
    sur = 0
    for rang, n in enumerate(ecrits, 1):
        if n is not None and n != rang:
            break
        sur = rang if n == rang else sur
    if sur < 3 or len(set(noms[:sur])) < sur or not all(noms[:sur]):
        return {}
    return {nom: str(rang) for rang, (nom, n) in enumerate(zip(noms[:sur], ecrits), 1) if n is None}


def numeros_lots(ao: dict) -> dict:
    """{nom du lot: numéro} au format européen, où le numéro de l'acheteur a son propre champ. Regard extérieur du
    23/12 (menuisier, Besançon) : « visite pour les lots 1, 5 et 6 », et l'étiquette du lot n'avait pas de numéro.
    Rien si deux lots partagent un numéro ou un nom, ou si un titre porte un autre numéro (26-122976 : rang 4,
    « Lot n°8 »). Le format simple n'a que le rang : comparé aux titres numérotés, il est faux 201 fois sur 1 756."""
    d = ao.get("donnees")
    try:
        d = json.loads(d) if isinstance(d, str) else (d or {})
    except ValueError:
        return {}
    if "FNSimple" in d:
        return numeros_par_rang(d)
    lots = ((d.get("EFORMS") or {}).get("ContractNotice") or {}).get("cac:ProcurementProjectLot") or []
    numeros: dict = {}
    for lot in lots if isinstance(lots, list) else [lots]:
        projet = lot.get("cac:ProcurementProject") or {}
        ident, nom = (str(v.get("#text", "") if isinstance(v, dict) else v or "").strip()
                      for v in (projet.get("cbc:ID"), projet.get("cbc:Name")))
        m = re.match(r"(?i)^(?:lot\s*)?(?:n\s*°\s*)?0*(\d{1,2})$", ident)
        ecrit = (re.match(r"(?i)^\s*(?:lot\s*)?n?°?\s*0*(\d{1,3})\s*[:\-–.]", html.unescape(nom))
                 or re.search(r"(?i)\blot\s*(?:n\s*°\s*)?0*(\d{1,3})\b", html.unescape(nom)))
        if not m or not nom or nom in numeros or m.group(1) in numeros.values() or (ecrit and ecrit.group(1) != m.group(1)):
            return {}
        numeros[nom] = m.group(1)
    # Aime-la-Plagne (26-119478) : « turbine &amp; éclairage » dans l'avis, « turbine & éclairage » sur la fiche, numéro perdu
    return {**numeros, **{html.unescape(nom): n for nom, n in numeros.items()}} if len(numeros) > 1 else {}


# Un lot nommé « Fluides » ne dit pas le travail (regard extérieur du 25/12, plombière de Toulon : « rien ne dit ce qu'il y a
# dedans »). Son code officiel de prestation le dit ; libellés de la nomenclature européenne (CPV), abrégés.
_FLUIDES = {"45331000": "chauffage, ventilation, climatisation", "45330000": "plomberie",
            "45315000": "chauffage et autres équipements électriques", "45332000": "plomberie, pose de tuyaux",
            "45331100": "chauffage central", "45331200": "ventilation, climatisation"}


def fluides_avis(ao: dict) -> str:
    """Ce que recouvre le seul lot « Fluides » de l'avis, d'après son code ; vide si deux lots portent ce nom."""
    d = ao.get("donnees")
    try:
        feuilles = _feuilles(json.loads(d) if isinstance(d, str) else d or {})
    except ValueError:
        return ""
    trouves, ouvert = [], False
    for chemin, v in feuilles:
        v = html.unescape(html.unescape(str(v)))
        if chemin.endswith("/lot/description"):
            ouvert = bool(re.match(r"""(?i)\W*(?:lot\s*)?(?:\d+\s*[:–-]\s*)?(?:travaux\s*)?["«\s]*fluides?\W*(?:$|\. )""", v))
        elif ouvert and chemin.endswith("/lot/codeCPV/objetPrincipal/classPrincipale"):
            trouves.append(_FLUIDES.get(v[:8], ""))
            ouvert = False
    return trouves[0] if len(trouves) == 1 else ""


def etiquette_lot(lot: str, ao: dict) -> str:
    """L'étiquette lisible, précédée du numéro du champ prévu quand le titre n'en a aucun."""
    t, num = lot_lisible(lot, ao.get("_metier")), (ao.get("_numeros") or {}).get(lot)
    t = re.sub(r"^\s*[-–•]\s*(?=lot\b)", "", t, flags=re.I)                 # contrôle n° 57 : « - Lot 02 : menuiseries PVC »
    t = re.sub(r"(?<=\w) Ce lot comporte .*$", "", t, flags=re.S)      # contrôle n° 53 : une phrase collée au nom du lot
    t = re.sub(r"^(lot\s*\w+\s*:)\s*:\s*", r"\1 ", t, flags=re.I)             # 26-117684 : « Lot 16 : : CVC »
    t = re.sub(r"\b(\w{5,}) \1\b", r"\1", t, flags=re.I)                    # 26-117914 : « Électricité électricité »
    # 27/12 (menuisier, Gironde) : « menuiserie Extérieures », « plâtrerie Menuiserie intérieure »
    t = re.sub(r"(?<=[a-zà-ÿ] )(?:Ext[ée]rieur|Int[ée]rieur|Menuiserie|Peinture|Plomberie|[ÉE]lectricité|Couverture|Chauffage|Zinguerie|Ventilation|"
               r"Sanitaire|Climatisation|Aluminium|Bois|Serrurerie|Ferronnerie|Bardage|[ÉE]tanchéité)(?=e?s?\b)", lambda m: m.group(0).lower(), t)
    t = re.sub(r"(?<=\w) Et (?=\w)", " et ", t)
    t = re.sub(r"^(\d{1,2}[A-Z])\s*[,:–-]\s*(?=[a-zà-ÿ]{3})", r"Lot \1 : ", t)       # « 5A, menuiseries extérieures » (INRAE, 26-122535)
    t = re.sub(r"\bde (?=étanchéité|électricité)", "d'", t)
    if ao.get("_fluides") and re.search(r"""(?i)\bfluides?["»\s]*$""", t):
        t = f"{t} ({ao['_fluides']})"
    # « Lot 3 : Macro-LOT C : Charpente » (26-124675, regard extérieur du 25/12) : la lettre est celle du dossier de l'acheteur
    t = re.sub(r"^(?:lot\s*\d+\s*:\s*)?macro[\s-]*lot\s*(?:n\s*°\s*)?([A-Z]|\d+)\s*[:–-]\s*(?=\w{3})", r"Lot \1 : ", t, flags=re.I)
    if re.match(r"Lot [A-Z] : ", t):
        return t
    if not num or re.search(r"(?i)^\s*\d|\blot\s*(?:n\s*°\s*)?\d", t):
        return t
    return f"Lot {num} : {t}"


AUTRES_LOTS = "et d'autres lots dans l'avis"


def prix_du_lot(ao: dict, lot: str) -> str:
    """« 317 000 € estimés » à côté du lot, quand les lots du métier ont des montants différents. Contrôle n° 60 (Béziers,
    26-111512) : l'avis donne un prix à chaque lot et la fiche n'en disait rien ; 53 fiches sur 1 163."""
    est, m = ao.get("_estime") or (None, None, False), (ao.get("_par_lot") or {}).get(lot)
    if not est[2] or not m or m[2] or m[0] < 1000 or ao.get("_ecrit") or ao.get("_annuel") == "flou":
        return ""
    fin = "maximum par an" if ao.get("_annuel") == "an" else " ".join(["estimés", ao.get("_periode") or ""]).strip()
    return f"{euro(m[0])} {fin}"


def etiquettes_utiles(ao: dict) -> list:
    """[(étiquette, montant du lot ou « »)] : les trois premières étiquettes de lot, sans celles qui répètent le titre (regard extérieur du 24/12, CHU de Lyon :
    19 fiches). « Construction d'un bâtiment EFS … Lot 13 : courants forts » garde la partie qui commence à « Lot 13 »."""
    def nu(t):
        return re.sub(r"[^a-z0-9]+", " ", sans_accent(html.unescape(t)).lower()).strip()
    # le titre affiché, pas l'objet entier : Triel 26-119111, lot 3 aluminium écrit nulle part (contrôle n° 57)
    titre, gardees, repetees = nu(titre_clair(objet_lisible(ao["objet"], TABLE_ACCENTS))[0]), [], False
    for l in ao["lots_elec"][:3]:
        if l.startswith("Marché entier"):
            continue
        t = etiquette_lot(l, ao)
        t = re.sub(r"^.{25,}?[\s,–-]+(?=lot\s*(?:n\s*°\s*)?(?:\d+|unique)\s*[:–-]\s*\w{4})", "", t, flags=re.I | re.S)
        t = t[:1].upper() + t[1:]
        if len(nu(t)) > 25 and (nu(t) in titre or nu(titre_clair(t)[0]) in titre):
            repetees = True
            continue
        # CNRS (26-120048) : « des équipement CVC » et « des équipements CVC », deux étiquettes pour un seul lot
        prix = prix_du_lot(ao, l)       # deux prix : deux lots, même si les noms se ressemblent
        if any(re.sub(r"s\b", "", nu(t)) == re.sub(r"s\b", "", nu(x)) and prix == y for x, y in gardees):
            continue
        gardees.append((t, prix))
    gardees.sort(key=lambda t: int(m.group(1)) if (m := re.match(r"Lot (\d+)", t[0])) else 999)
    # Contrôle n° 55 (Vouvray) : le lot 2 seul faisait croire que le lot 1, celui du titre, n'était pas proposé
    if repetees and gardees:
        gardees.append((AUTRES_LOTS, ""))
    return gardees


def lots_du_dep(lots: list, dep: str) -> list:
    """Les lots qui nomment le département de la page, quand tous finissent par des codes : « Toitures … (78–92) ». Le 27/12/2026
    (lycées franciliens, 26-120818) la page des Yvelines montrait les lots 1 à 3 et taisait le 4, le sien."""
    codes = [re.search(r"\(((?:\d{2}|2A|2B)(?:\s*[-–/,]\s*(?:\d{2}|2A|2B))*)\)\s*$", l) for l in lots]
    siens = [l for l, m in zip(lots, codes) if m and dep in re.findall(r"\d{2}|2A|2B", m.group(1))]
    return siens if siens and all(codes) else lots


# Regard extérieur du 31/12/2026 (menuiserie, Maine-et-Loire) : « une image à recopier et des identifiants, je me suis arrêtée là. Rien ne m'avait
# prévenue. » Page ouverte le même jour : le retrait sans compte existe, tout en bas. Dit une fois par page (263 dossiers y mènent).
AIDE_AWS = ('<p class="note">Sur marches-publics.info, il faut recopier une image. Pas de compte ? Touchez « retirer le DCE en mode anonyme », '
            "tout en bas : le DCE, c'est le dossier. Mais sans compte, vous n'êtes pas prévenu s'il change.</p>")
REPETEES = (" Elle sert à retrouver le dossier sur la plateforme de téléchargement, dont l'adresse est dans l'avis.",
            " Pour une question sur le dossier, écrivez plutôt sur la plateforme où il se télécharge : l'acheteur y répond en général.", AIDE_AWS)      # le rang 0 est lu ailleurs : ajouter à la fin


def annonce_deja_vue(contrats: list) -> bool:
    """Une fiche de la page signale un appel d'offres du même acheteur : « aucune annonce trouvée » serait faux en haut."""
    return any(c.get("appel_ouvert") for c in contrats)


def une_seule_fois(corps: str) -> str:
    """Les deux phrases sur la plateforme restent sur la première fiche de la page seulement (regard extérieur du 24/12 :
    « répétée à chaque fiche » ; mesuré : 1 797 fois sur 396 pages, jusqu'à 21 fois sur une page)."""
    # deux regards extérieurs (29 et 31/12) : « d'autres contrats sur cette page ? » alors que l'acheteur n'en a qu'un
    morceaux = re.split(rf"({re.escape(AUTRES_CONTRATS)})", corps)
    for i in range(1, len(morceaux), 2):
        tels = re.findall(r'href="(tel:\d+)"', "".join(morceaux[:i]))
        # Nord, 31/12/2026 : l'agence d'un groupe répond pour deux bailleurs, qui ont chacun un autre contrat sous un autre numéro
        qui = [m[1].split(" · ")[0] for x in re.split('<li class="c[ "]', corps)[1:] if tels and f'href="{tels[-1]}"' in x and (m := re.search(r'class="qui">([^<]*)', x))]
        if not tels or len(re.findall(rf'href="{tels[-1]}"', corps)) < 2 or len(set(qui)) == len(qui) > 1:
            morceaux[i] = ""
    corps = "".join(morceaux)
    for phrase in REPETEES:
        tete, sep, suite = corps.partition(phrase)
        corps = tete + sep + suite.replace(phrase, "")
    # regard extérieur (29/12, Rhône) : « Vaulx-en-Velin y revient six fois, avec les mêmes phrases ». Mesuré : 607 et 913 fois.
    for longue, courte in (("Accord-cadre : l'acheteur commande les travaux au fur et à mesure. Le montant n'est pas garanti</span>",
                            "Accord-cadre : travaux commandés au fur et à mesure</span>"),
                           (", pour voir si l'appel d'offres est paru.</p>", ".</p>")):
        tete, sep, suite = corps.partition(longue)
        corps = tete + sep + suite.replace(longue, courte)
    # « CVC » revient jusqu'à 7 fois sur une page de chauffage : expliqué sur la première fiche seulement
    dit = f"CVC = {SIGLES_DITS['CVC']}"
    tete, sep, suite = corps.partition(dit)
    suite = suite.replace(f'<p class="note">Sigle : {dit}.</p>', "")
    suite = re.sub(rf'<p class="note">Sigles : ([^<]*?)(?:{re.escape(dit)} ; | ; {re.escape(dit)})([^<]*)\.</p>',
                   lambda m: f'<p class="note">{"Sigles" if " ; " in m[1] + m[2] else "Sigle"} : {m[1]}{m[2]}.</p>', suite)
    return tete + sep + suite


# Plateformes dont les liens ont été ouverts le 27/12/2026 : 33 essais, 33 fois la consultation de l'avis. PLACE
# (marches-publics.gouv.fr), en maintenance ce jour-là : 15 essais sur 15 le 28/12. Les autres (achatpublic.com, qui refuse la
# lecture, marches-securises.fr) sont nommées sans lien.
PLATEFORMES = re.compile(r"(?:^|\.)(?:marches-publics\.gouv\.fr|marches-publics\.info|aws-achat\.info|e-marchespublics\.com|marches\.maximilien\.fr|marchespublics596280\.fr|"
                         r"marches\.megalis\.bretagne\.bzh|demat-ampa\.fr|marches\.ternum-bfc\.fr|webmarche\.solaere\.recia\.fr|klekoon\.com|"
                         r"marchespublics\.paysdelaloire\.fr|mpe\.mairie-marseille\.fr|marchespublics\.nantesmetropole\.fr|eguadeloupe\.com|"
                         r"profilacheteur\.meuse\.fr|plateforme\.alsacemarchespublics\.eu|xmarches\.fr|achatpublic\.com)$")      # ouverts le 31/12/2026 : xmarches.fr, 13 bons liens sur 13 ; achatpublic.com, 42 sur 42
# Contrôle n° 78 : 42 avis sans adresse affichée, lus un par un le 30/12/2026 ; 40 en donnent une, sur ces plateformes
PLATEFORMES_SANS_LIEN = re.compile(r"(?:^|\.)(?:marches-securises\.fr|safetender\.com|megalis\.bretagne\.bzh|bretagne-marchespublics\.com|"
                                   r"marchesonline\.com|centreofficielles\.com|centraledesmarches\.com|alsacemarchespublics\.eu|maximilien\.fr|"
                                   r"eadministration\.lafibre64\.fr|ariarepro\.fr|amf28\.org|coyelaforet\.com|marches-publics\.regionreunion\.com)$|^marchespublics[.-]")
# adresse mal écrite dans la case (« marches-public.gouv.fr », « gouv..fr »), juste dans le texte de l'avis
DOSSIERS_LUS = {     # pages ouvertes le 31/12/2026, sauf adresse vide
                # Région Auvergne-Rhône-Alpes : l'adresse n'est que dans la case « EndpointID » (contrôle n° 92)
                "26-111095": ("https://www.achatpublic.com/sdm/ent2/gen/ficheCsl.action?PCSLID=CSL_2026_QktnGQFEzm", "achatpublic.com"),
                # Pantin : l'avis cite aussi une consultation close le 21/12 ; celle-ci est ouverte jusqu'au 26/01/2027
                "26-124877": ("https://www.achatpublic.com/sdm/ent2/gen/ficheCsl.action?PCSLID=CSL_2026_ray4oBu7_F", "achatpublic.com"),
                "26-119329": ("https://marchespublics.ampmetropole.fr/entreprise/consultation/510482?orgAcronyme=t5y", "marchespublics.ampmetropole.fr"),
                "26-113821": ("https://marchespublics.ampmetropole.fr/entreprise/consultation/510879?orgAcronyme=t5y", "marchespublics.ampmetropole.fr"),
                "26-120977": ("https://api.publication.marchesonline.com/externe/apc-consultation-access?consultation_id=4105440", "marchesonline.com"),
                "26-118325": ("https://www.klekoon.com/detail-consultation/93902/1", "klekoon.com"),
                "26-118344": ("https://www.marches-publics.info/mpiaws/index.cfm?fuseaction=dematent.login&type=Dce&Idm=1914062", "marches-publics.info"),
                # Caussade : l'adresse de l'avis, marchespublics82.com, est devenue un blog ; page ouverte le 31/12/2026, même référence, même date
                "26-116627": ("https://www.marches-publics.info/mpiaws/index.cfm?fuseaction=dematent.login&type=Dce&Idm=1909451", "marches-publics.info"),
                "26-119011": ("", "klekoon.com"), "26-121324": ("", "marches-publics.gouv.fr"),      # même CHU de Lyon
                "26-124605": ("", "marches-publics.gouv.fr"),      # la case donne chu-lyon.fr, le texte « notre profil acheteur : Place »
                }
# L'avis de Saint-Denis ne donne que le site de la ville ; dossier trouvé le 31/12/2026 sur une plateforme, sous un autre numéro (contrôle n° 91)
DOSSIERS_AUTRE_NUMERO = {"26-123742": ("marches.maximilien.fr", "2600064")}
# L'avis ne donne que l'accueil de la plateforme : lien vers la recherche de sa référence. {avis: [site, référence]}, écrit après avoir
# vérifié que la recherche rend une seule consultation, du même titre (outils/dossiers_recherche.py, 31/12/2026).
DOSSIERS_CHERCHES = json.loads((Path(__file__).parent / "dossiers_recherche.json").read_text())
CASES_DOSSIER = ("/urlDocConsul", "cac:CallForTendersDocumentReference/cac:Attachment/cac:ExternalReference/cbc:URI", "/urlProfilAch",
                 "/urlProfilAcheteur", "cbc:BuyerProfileURI")


def adresse_dossier(ao: dict) -> tuple | None:
    """(lien direct ou "", nom de la plateforme). Regard extérieur du 27/12 (menuiserie, Gironde) : « l'adresse est dans
    l'avis, pourquoi ne pas me la donner ? » 390 avis sur 556 donnent l'adresse exacte de leur consultation."""
    d = ao.get("donnees")
    try:
        d = json.loads(d) if isinstance(d, str) else (d or {})
    except ValueError:
        return None
    if ao.get("idweb") in DOSSIERS_LUS:
        return DOSSIERS_LUS[ao["idweb"]]
    # « www.marches-securises.fr » sans « https:// » (7 avis)
    feuilles = [(c, re.sub(r"(?i)^www\.", "https://www.", html.unescape(v.strip()))) for c, v in _feuilles(d)
                if v and re.match(r"\s*(?:https?://|www\.)", v, re.I)]
    # achatpublic.com : deux écritures du même dossier dans un avis (« ent_detail.do », « ficheCsl.action ») ne font qu'un lien
    feuilles = [(c, "https://www.achatpublic.com/sdm/ent2/gen/ficheCsl.action?PCSLID=" + m[1])
                if (m := re.match(r"https?://(?:[\w-]+\.)*achatpublic\.com/.*[?&]PCSLID=([\w-]+)", v)) else (c, v) for c, v in feuilles]
    liens, noms = [], []
    for case in CASES_DOSSIER:
        for u in (v for c, v in feuilles if c.endswith(case)):
            try:
                p = urllib.parse.urlsplit(u)
            except ValueError:
                continue
            hote = (p.hostname or "").removeprefix("www.").removeprefix("api.publication.").removeprefix("demat.")
            hote = re.sub(r"^.+\.(?=(?:e-marchespublics|achatpublic)\.com$|marches-securises\.fr$|(?:aws-achat|marches-publics)\.info$)", "", hote)   # tient sur un téléphone
            if PLATEFORMES.search(hote) and re.search(r"\d{4,}", p.path + "?" + p.query) and not re.search(r"\s", u):
                liens.append((u, hote))
            if PLATEFORMES.search(hote) or PLATEFORMES_SANS_LIEN.search(hote):
                noms.append(hote)
    if len({u for u, _ in liens}) == 1:
        return liens[0]
    if not liens:
        # l'adresse n'est que dans une autre case ou dans une phrase de l'avis (marches-publics.gouv.fr, 8 avis ouverts le 31/12/2026)
        numeros = set(re.findall(r"(?i)marches-publics\.(?:finances\.rie\.)?gouv\.fr/\S{0,60}?AllCons&id=(\d{5,})&orgAcronyme=(\w+)",
                                 html.unescape(html.unescape(json.dumps(d, ensure_ascii=False)))))
        if len(numeros) == 1:
            numero, sigle = numeros.pop()
            return (f"https://www.marches-publics.gouv.fr/?page=Entreprise.EntrepriseAdvancedSearch&AllCons&id={numero}&orgAcronyme={sigle}",
                    "marches-publics.gouv.fr")
        if ao.get("idweb") in DOSSIERS_CHERCHES:
            site, ref = DOSSIERS_CHERCHES[ao["idweb"]]
            return (f"https://{site}/?page=Entreprise.EntrepriseAdvancedSearch&AllCons&keyWord={urllib.parse.quote(ref)}", site.removeprefix("www."))
    return ("", noms[0]) if noms else None


_STANDARDS = None


def standard_avis(ao: dict) -> dict | None:
    """Standard de l'acheteur d'après l'annuaire de l'administration, pour les avis sans contact affichable. standards_avis.json ne contient
    que des paires SIRET -> fiche relues nom contre nom (outils/standards_avis.py, 29/12/2026 : 148 avis sans contact, 66 avec un standard)."""
    global _STANDARDS
    from noms_acheteurs import siret_avis
    if _STANDARDS is None:
        _STANDARDS = json.loads((Path(__file__).parent / "standards_avis.json").read_text())
    d = ao.get("donnees")
    try:
        d = json.loads(d) if isinstance(d, str) else (d or {})
    except ValueError:
        return None
    return _STANDARDS.get(siret_avis(d, _feuilles) or "")


def ligne_contact(ao: dict) -> str:
    tel, mel = ao.get("_contact") or ("", "")
    liens = [f'<a href="tel:{tel.replace(" ", "")}">{esc(tel)}</a>'] if tel else []
    liens += [f'<a href="mailto:{esc(mel)}">{esc(mel)}</a>'] if mel else []
    if not liens:
        # regard extérieur (27/12, couvreur, Saint-Brevin) : « demandez à l'acheteur », sans dire comment le joindre. 117 avis,
        # dont la moitié donnent l'adresse d'une personne : on ne la recopie pas, mais on ne dit pas qu'il n'y a rien.
        if st := ao.get("_standard"):
            tel, le = st["telephone"], st["mis_a_jour"]
            return (f'<p class="source contact-avis">Standard de l\'acheteur : <a href="tel:{tel.replace(" ", "")}">{esc(tel)}</a> ; demandez le '
                    f'service des marchés publics. Source : <a href="{esc(st["url"])}" target="_blank" rel="noopener">annuaire officiel ↗</a>, '
                    f"fiche mise à jour le {le}. "
                    + ("L'avis donne le contact d'une personne, que nous ne recopions pas." if ao.get("_contact") else
                       "L'avis ne donne pas de contact.") + f"{REPETEES[1]}</p>")
        return ('<p class="source">' + ("Contact : l'avis donne celui d'une personne, que nous ne recopions pas. " if ao.get("_contact")
                                        else "Contact de l'acheteur : l'avis n'en donne pas. ") +
                "Ouvrez l'avis officiel, ou posez votre question sur la plateforme où se télécharge le dossier.</p>")
    return (f'<p class="source contact-avis">Contact écrit dans l\'avis : {" ou ".join(liens)}.'
            # regard extérieur (26/12, peintre, Angers) : « alors, j'appelle ou pas ? »
            f"{REPETEES[1]}</p>")


ESTIME_DU_LOT = r"(RequestedTenderTotal/cbc:EstimatedOverallContractAmount/#text|estimationValeur/valeur)$"
PLAFOND_DU_LOT = r"efbc:FrameworkMaximumAmount/#text$"


def montants_lots(ao: dict, champ: str = ESTIME_DU_LOT) -> list:
    """[(nom du lot, montant)] lus lot par lot (eForms : ProcurementProjectLot ; FNSimple : lots/lot)."""
    d = ao.get("donnees")
    try:
        d = json.loads(d) if isinstance(d, str) else (d or {})
    except ValueError:
        return []
    out = []

    def lots(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if k in ("cac:ProcurementProjectLot", "lot"):
                    yield from (v if isinstance(v, list) else [v])
                else:
                    yield from lots(v)
        elif isinstance(o, list):
            for v in o:
                yield from lots(v)

    for lot in lots(d):
        if not isinstance(lot, dict):
            continue
        noms, montant = [], None
        for chemin, v in _feuilles(lot):
            if re.search(r"(cac:ProcurementProject/cbc:Name(/#text)?|/description|/intitule)$", chemin):
                noms.append(v)
                # le nom en tête de la description, seulement s'il diffère : plafond_lots compte les entrées, lues dans cbc:Name
                if chemin.endswith("/description") and nom_de_lot(v) != v:
                    noms.append(nom_de_lot(v))
            if re.search(champ, chemin):
                try:
                    montant = float(v.replace(",", ".").replace(" ", ""))
                except ValueError:
                    pass
        if montant and montant >= 1000:      # « 1 € » (SGAMI Sud-Ouest) : même seuil que l'estimation du marché, contrôle n° 23
            out.extend((n, montant) for n in noms)
    return out


def estime_metier(ao: dict, montants: list) -> tuple | None:
    """Montant du lot affiché pour ce métier, s'il se lit (contrôle n° 18 : Béziers, lot CVC à 3,3 M€ rangé
    en marché normal parce que le plus petit lot de l'avis était petit)."""
    est = ao.get("_estime") or (None, None, False)
    if not montants or not est[0] or not est[1]:
        return None
    ans = est[0] / est[1]
    nu = lambda t: " ".join(re.findall(r"[a-z0-9]+", sans_accent(html.unescape(t)).lower()))
    # contrôle n° 41 (Miramas, 725 000 € de CVC rangés en marché normal) : la source écrit « 9 : CVC. CVC » ou « 9 : CVC.
    # Description » ; le même numéro suivi du même nom désigne le même lot
    suite = lambda l, n: re.match(r"0*\d{1,2}\s*:", l) and nu(n).startswith(nu(l) + " ")
    # nom de lot entier (« Lot 4 : couverture » = « couverture »), pas un morceau d'un autre lot
    vus = [m for l in ao.get("lots_elec") or [] for n, m in montants
           if nu(n) and (nu(n) == nu(l) or suite(l, n) or re.sub(r"^lot \d+ ", "", nu(l)) == nu(n))]
    if not vus:
        return None
    m = min(vus)
    return round(m), m / ans, len(set(vus)) > 1     # plusieurs lots du métier : pas de montant affiché


def montant_annuel(ao: dict) -> str | None:
    """« an » si l'avis dit que ses montants de lots sont des maximums annuels (contrôle n° 40, 26-120896 : 260 000 €
    par an présentés comme le total). « flou » si les lots ont un maximum annuel sans dire si le montant chiffré est
    celui-là (26-122523) : on n'affiche alors rien."""
    d = ao.get("donnees")
    t = d if isinstance(d, str) else json.dumps(d or {}, ensure_ascii=False)
    t = " ".join(sans_accent(html.unescape(html.unescape(t))).lower().split())
    if re.search(r"montants? (?:mentionnes?|indiques?|estimes?)[^.]{0,60}correspond[^.]{0,30}maxim\w+ annuel", t):
        return "an"
    # contrôle n° 93 (Corse-du-Sud, 26-116655) : « maximum annuel HT par lot de 500.000 euros », et 500000 dans la case « estimation »
    if (m := re.search(r"maxim\w+ annuel (?:ht )?par lot de (\d[\d .]*\d)", t)) and f'"{re.sub(r"[ .]", "", m[1])}"' in t:
        return "an"
    if re.search(r"pour chaque lot,? un montant maxim\w+ annuel", t):
        return "flou"
    return None


def _tronc_lots(objet: str) -> str:
    """Objet sans le numéro de lot ni ce qui suit : « Conduite des installations … LOT 01 » → clé commune."""
    o = plat(objet)
    o = re.sub(r"\blots?\s*(n\s*°?\s*)?\d+[a-z]?\b.*$", "", o)
    return o.strip(" -:,(")


def _no_lot(objet: str) -> int | None:
    m = re.search(r"(?i)\blots?\s*(?:n\s*°?\s*)?(\d+)", objet)
    return int(m.group(1)) if m else None


def fiches_fin(liste: list) -> str:
    """Fiches de contrats ; 3 lots ou plus d'un même marché (même acheteur, même signature, même objet hors numéro
    de lot) sont rangés sous une fiche repliée (regard extérieur, 22/12 : 9 fiches SDIS 34 presque identiques).
    Rien n'est fusionné : chaque lot garde sa fiche, ses chiffres et sa référence ; les compteurs ne changent pas."""
    groupes, ordre = {}, []
    for c in liste:
        k = ((c.get("acheteur_siret") or c["acheteur"])[:9], c["notifie_le"], _tronc_lots(c["objet"]))
        # Regard extérieur du 29/12 (Orne) : lots signés le 27 et le 28 mars, deux cartes jumelles. Un mois d'écart au plus, et
        # jamais deux fois le même numéro de lot sous une carte.
        n = _no_lot(c["objet"])
        if n and k not in groupes:
            k = next((g for g in ordre if g[0] == k[0] and g[2] == k[2]
                      and abs((date.fromisoformat(g[1]) - date.fromisoformat(k[1])).days) <= 31
                      and all(_no_lot(x["objet"]) not in (None, n) for x in groupes[g])), k)
        if k not in groupes:
            groupes[k] = []
            ordre.append(k)
        groupes[k].append(c)
    out = []
    for k in ordre:
        g = groupes[k]
        if len(g) < 3 or not k[2]:
            out += [card_fin(c) for c in g]
            continue
        num = [re.search(r"(?i)\blots?\s*(?:n\s*°?\s*)?(\d+)", c["objet"]) for c in g]
        if all(num):   # LOT 01, 02, 10, 11, 3 → 1, 2, 3, 10, 11
            g = [c for _, c in sorted(zip((int(m.group(1)) for m in num), g), key=lambda x: x[0])]
        # sans numéro de lot dans l'objet (Orne Habitat, 3 contrats au même objet), on ne parle pas de lots
        quoi = "lots de ce même marché" if all(num) else "contrats signés le même jour pour ce même objet"
        voir = "lots" if all(num) else "contrats"
        mins, maxs = min(c["montant"] for c in g), max(c["montant"] for c in g)
        montants = euro(mins) if mins == maxs else f"de {euro(mins)} à {euro(maxs)}"
        # regard extérieur du 29/12 (chauffagiste, Rhône) : la case « moins de 50 000 € » laissait une carte à 1 221 566 € sans dire pourquoi
        n_petits = sum(petit(c) for c in g)
        taille = ("" if not n_petits else f" Tous à moins de {euro(PETIT_MARCHE)} par an." if n_petits == len(g) else
                  f" {n_petits} des {len(g)} {'sont' if n_petits > 1 else 'est'} à moins de {euro(PETIT_MARCHE)} par an.")
        titre = re.sub(r"(?i)[\s(:,-]*\blots?\s*(n\s*°?\s*)?\d+[a-z]?\b.*$", "",
                       g[0].get("objet_lisible") or propre(g[0]["objet"])).strip(" -:,(")
        # Regard extérieur du 23/12 : « répondez avant le 05/01 » ne se voyait qu'une fois les lots dépliés
        dates = [c["appel_ouvert"] for c in g if (c.get("appel_ouvert") or {}).get("sur")]
        quand = avant_le(min((a for a in dates if a.get("date_limite")), key=lambda a: a["date_limite"], default={}), g[0]["dep"])
        ouvert = (f'<p><span class="tag fort">Déjà remis en concurrence{"" if len(dates) == len(g) else f" pour {len(dates)} des {len(g)} {voir}"} : '
                  f'répondez{quand}</span></p>'
                  if dates else "")
        # un seul téléphone pour tous les lots : sur la carte, sans la déplier (regard extérieur du 29/12, Orne : « répété 8 fois »)
        commun = len({cle_contact(c) for c in g}) == 1 and cle_contact(g[0])
        contact = bloc_contact({**g[0], "objet_lisible": titre, "reference": ""}, "groupe") if commun else ""
        if contact:         # la phrase à dire parle de tous les contrats de la carte, pas du premier
            jours = sorted({c["notifie_le"][:10] for c in g})
            fr = [f"{date.fromisoformat(j):%d/%m/%Y}" for j in (jours[0], jours[-1])]
            contact = (contact.replace(f"un contrat signé le {datetime.fromisoformat(g[0]['notifie_le']):%d/%m/%Y}",
                                       f"{len(g)} contrats signés " + (f"le {fr[0]}" if len(jours) == 1 else f"entre le {fr[0]} et le {fr[1]}"))
                       .replace("Quand se termine-t-il ? Comptez-vous le relancer", "Quand se terminent-ils ? Comptez-vous les relancer")
                       .replace("le message prêt, plus bas", f"le message prêt, dans la fiche du {'lot' if all(num) else 'contrat'} qui vous intéresse"))
        out.append(f'<li class="c lots" data-m="{int(min(par_annee(c) for c in g))}"><p class="quoi">{esc(typo(titre_clair(titre)[0]))}</p>'
                   f'<p class="qui">{esc(g[0].get("acheteur_lisible") or nom_acheteur(g[0]["acheteur"]))}</p>'
                   f'<p>{len(g)} {quoi}, {montants} chacun, toute la durée.{taille}</p>{ouvert}{contact}'
                   f'<details><summary><span class="ouvrir">Voir les {len(g)} {voir}</span></summary>'
                   f'<ul class="fiches">{"".join(card_fin(c, "lot" if commun else "fiche") for c in g)}</ul></details></li>')
    return "".join(out)


# 26-118480 : l'avis dit Bourg-Saint-Andéol, le titre « EHPAD de Viviers » ; 26-121988 : « CARHAUIX », Carhaix est déjà
# dans le nom de l'acheteur
# 26-122574 : « plusieurs bâtiments » du Département de l'Ain, la ville donnée est celle du siège (01003)
VILLES_ECARTEES = {"26-118480", "26-121988", "26-122574"}


# La source ne donne que l'adresse de l'acheteur, alors que les travaux couvrent un département (regard extérieur du 28/12, Nord :
# « on irait à Lille ou dans tout le Nord ? »). Les 4 avis de ce genre sur 30 lieux relus, d'après leurs lots ou leur objet.
LIEUX_DITS = {
    # Regard extérieur du 31/12 (couvreur) : « où est le chantier ? » L'avis ne donne que le code postal, l'acheteur est à Veyre-Monton (63960)
    "26-115320": "Le Cendre, Orcet ou La Roche-Blanche (63670)",      # les trois communes de ce code postal (geo.api.gouv.fr)
    "26-114585": "Bâtiments de l'université à Paris et en Île-de-France",      # contrôle n° 89 : la case ne donne que le siège
    "26-121818": "Quimper, Concarneau et autres sites des hôpitaux de Cornouaille",
    "26-116689": "Plérin (22), site de l'Urssaf",
    "26-116654": "Tout le département, un secteur par lot",
    "26-117887": "Plusieurs sites du Morbihan, secteurs Ouest et Est",
    "26-123185": "Plusieurs sites du Morbihan",
    "26-123235": "652 route de l'Église, 27270 Broglie",      # « Plusieurs lieux » dans la case générale, l'adresse dans chaque lot (contrôle n° 85)
    "26-119569": "34 boulevard de Mulhouse, 59100 Roubaix",
    "26-115780": "Neuvy-en-Sullias (45510)",        # le siège est à Orléans (contrôle n° 76)
    "26-118291": "Différents sites dans tout le département",
}


def _cle_ville(x: str) -> str:
    x = re.sub(r"[^a-z0-9]+", " ", sans_accent(html.unescape(x)).lower()).strip()
    return re.sub(r"\bsaint\b", "st", re.sub(r"\bsainte\b", "ste", x))


def ref_utile(ref: str | None) -> bool:
    """Un code à chiffres, ou un code sans chiffre mais tapé comme tel (« HBR/LD », « REST_SCOL_TRAV », « RELC-MATISSE ») :
    il retrouve la consultation sur la plateforme. Un nom d'acheteur ou un titre, non. 12 avis de plus le 30/12/2026."""
    if not ref or len(ref) > 40 or re.search(r"(?i)x{3}|\.\.\.|…|voir |https?:|www\.", ref):
        return False
    return bool(re.search(r"\d|\w_\w|\w ?/ ?\w|^[A-Z]{3,}-[A-Z]", ref) or re.search(r"\b[A-Z]{2,}-\w+-[A-Z]{3,}", ref))


def reperes_avis(ao: dict) -> tuple[str | None, str | None]:
    """(référence de l'acheteur, lieu des travaux) lus dans l'avis, None quand la source n'est pas nette.
    Regard extérieur du 23/12 (électricien) : le lien du dossier ouvrait l'accueil d'un site de 990 consultations,
    sans dire quoi y chercher ; et la fiche ne donnait pas la commune du chantier.
    Le lieu n'est gardé que s'il porte un code postal du département de l'avis, ou s'il nomme une seule commune avec
    son code postal : « Plusieurs lieux », « FRJ13 - Hérault » ou un nom de bâtiment seul n'aident pas."""
    try:
        d = json.loads(ao["donnees"]) if isinstance(ao.get("donnees"), str) else (ao.get("donnees") or {})
    except ValueError:
        return None, None
    ref, lieux = None, set()
    for chemin, v in _feuilles(d):
        v = " ".join(html.unescape(v).split())
        if re.search(r"communication/identifiantInterne$|/idMarche$|ContractNotice/cac:ProcurementProject/cbc:ID(/#text)?$", chemin):
            ref = ref or v
        elif chemin.endswith("natureMarche/lieuExecution"):
            lieux.add(re.sub(r"^(FR[A-Z0-9]{1,3}\s*-\s*[^,]+,\s*|\(\d[\dAB]\d?\)\s*[^,]+,\s*)", "", v))
    if "EFORMS" in d:
        for bloc in _blocs(d, "cac:RealizedLocation"):
            for adr in _blocs(bloc, "cac:Address"):
                ville, cp = adr.get("cbc:CityName"), adr.get("cbc:PostalZone")
                lieux.add(f"{ville} ({cp})" if ville and cp else "")
    # regard extérieur du 23/12 (menuisier) : « Marché 2027XXXX », « 2026PB_TRVX_CIS_ROU...(voir DCE) » ne retrouvent rien
    if not ref_utile(ref) or re.fullmatch(r"\d{14}", ref or ""):       # contrôle n° 93 (26-124378) : le SIRET de l'acheteur
        ref = None
    if ao.get("idweb") in LIEUX_DITS:
        return ref, LIEUX_DITS[ao["idweb"]]
    # Contrôle n° 44 (Pontarlier, acheteur à Besançon) : la commune est donnée sans code postal. Elle s'affiche si elle
    # est la seule de l'avis et si ni l'acheteur ni l'objet ne la disent. 21 avis sur 470, lus un par un.
    if "EFORMS" in d and not (len(lieux) == 1 and "" not in lieux) and ao.get("idweb") not in VILLES_ECARTEES:
        villes = {}
        for bloc in _blocs(d, "cac:RealizedLocation"):
            for adr in _blocs(bloc, "cac:Address"):
                v = " ".join(str(adr.get("cbc:CityName") or "").split())
                if v:
                    villes.setdefault(_cle_ville(v), v)
        # un lot sans commune : celle des autres lots ne vaut pas pour tout le marché. Le niveau du marché, lui, ne
        # donne souvent que le pays.
        marche = d["EFORMS"].get("ContractNotice") or {}
        lots_ = marche.get("cac:ProcurementProjectLot") or []
        sans_ville = any(not adr.get("cbc:CityName") for lot in (lots_ if isinstance(lots_, list) else [lots_])
                         for bloc in _blocs(lot, "cac:RealizedLocation") for adr in _blocs(bloc, "cac:Address"))
        if len(villes) == 1 and not sans_ville:
            k, v = villes.popitem()
            connu = _cle_ville(f"{ao.get('nomacheteur') or ''} {acheteur_avis(ao)} {ao.get('objet') or ''}")
            if k and f" {k} " not in f" {connu} " and re.fullmatch(r"[A-Za-zÀ-ÿœŒ' ’-]{2,40}", v) \
                    and not re.search(r"(?i)secteur|m[ée]tropole|sites?\b|divers|d[ée]partement|r[ée]gion", v):
                return ref, _lieu_lisible(v)
    lieu = lieux.pop() if len(lieux) == 1 else ""
    cps = re.findall(r"(?<!\d)(\d{2})\s?(\d{3})(?!\d)", lieu)
    deps = {str(x).zfill(2) for x in ao.get("code_departement") or []}      # la source écrit « 5 », pas « 05 »
    bon = cps and all({a, a + b[0], *(("2A", "2B") if a == "20" else ())} & deps for a, b in cps)
    bon = bon and len(lieu) <= 110 and re.search(r"[A-Za-zÀ-ÿ]{3}", lieu)      # « 63670 » seul n'aide pas
    if not bon and "EFORMS" not in d and ao.get("idweb") not in VILLES_ECARTEES:
        ville = commune_du_chantier(d, deps)
        connu = _cle_commune(f"{ao.get('nomacheteur') or ''} {acheteur_avis(ao)} {ao.get('objet') or ''}")
        # déjà dans le titre : affichée quand même si le siège est ailleurs (« siège : Levallois-Perret », travaux à Issy)
        ici = ville_acheteur(ao)
        titre = f" {_cle_commune(ao.get('objet') or '')} "
        if ville and (i := titre.find(f" {_cle_commune(ville)} ")) >= 0:      # « Saint-Julien » : le titre dit « -en-Genevois »
            ville = _commune_en_tete(titre[i:]) or ville
        if ville and (f" {_cle_commune(ville)} " not in f" {connu} " or (ici and ici != ville)):
            return ref, ville
    return ref, (_lieu_lisible(lieu) if bon else None)


def _lieu_lisible(lieu: str) -> str:
    """Un lieu bien écrit par la source reste tel quel (`propre` changeait « Saint-Même » en « Saint-même ») ;
    seul un lieu tout en majuscules ou tout en minuscules est repris."""
    lieu = re.sub(r"\(\s+", "(", lieu)
    lettres = [c for c in lieu if c.isalpha()]
    if 0.1 < sum(c.isupper() for c in lettres) / len(lettres) <= 0.6 or (lieu[0].isupper() and not lieu.isupper()):
        return lieu
    t = propre(lieu, 200) if lieu.isupper() else lieu
    petits = {"en", "de", "du", "des", "la", "le", "les", "sur", "sous", "et", "lès", "les", "l", "d", "au", "aux"}
    t = re.sub(r"(?<=-)[a-zà-ÿ]+", lambda m: m.group(0) if m.group(0) in petits else m.group(0).capitalize(), t)
    return t[0].upper() + t[1:]


def _blocs(o, cle):
    """Tous les objets rangés sous `cle`, à n'importe quelle profondeur."""
    if isinstance(o, list):
        for v in o:
            yield from _blocs(v, cle)
    elif isinstance(o, dict):
        for k, v in o.items():
            if k == cle:
                yield from (x for x in (v if isinstance(v, list) else [v]) if isinstance(x, dict))
            else:
                yield from _blocs(v, cle)


VISITE_SERREE = 14      # jours avant la date limite


def _texte_visite(t: str) -> str:
    """Texte prêt pour y lire des dates de visite. Contrôle n° 64 : « le 16.12.2026 » n'était pas lu (Chamonix, 26-117986), et
    « au lieu de le 07/01/2026, lire le 07/01/2027 » donnait l'ancienne date (Albi, 26-121598)."""
    t = re.sub(r"(?<![\d.])(\d{1,2})\.(\d{1,2})\.(20\d\d)(?![\d.])", lambda m: f"{int(m[1]):02d}/{int(m[2]):02d}/{m[3]}", t or "")
    return re.sub(r"(?is)\bau lieu de\b(?:(?!\bau lieu de\b).)*?,\s*lire\b", " ", t)


_MOIS_SIMPLES = "janvier fevrier mars avril mai juin juillet aout septembre octobre novembre decembre".split()
_H = r"(\d{1,2}) ?(?:h(?:eures?)?|:) ?(\d\d)?(?!\d)"


# L'heure est dite une fois pour toutes les dates de visite (contrôle n° 92)
HEURES_VISITE_LUES = {# Pleyel : « en confirmant leur présence […] via le portail Maximilien au plus tard 5 jours avant »
                      "26-122495": " à 09h00, à condition de confirmer sur la plateforme au moins 5 jours avant",
                      "26-122535": " à 10h30",      # « le mardi 12 janvier 2027 à 10h30 et le mardi 19 janvier 2027 à 10h30 »
                      "26-125526": " à 14h00",      # « Heure : 14h00 pour les deux visites »
                      "26-123219": " à 10h00"}      # « 4 visites : 04/01/2027, 11/01/2027, 18/01/2027, 25/01/2027. Rendez-vous à 10h00 »


def heure_visite(texte: str, fin) -> str:
    """« à 14h00 », « de 10h00 à 12h00 », « heures dans l'avis » ou rien, pour la dernière date de visite. Regard extérieur du
    27/12 (électricien, Simandres) : « pas d'heure, alors que la plateforme donne 14h : je peux venir le matin pour rien »."""
    t = re.sub(r"\s+", " ", sans_accent(_texte_visite(texte))).lower()
    # « 5/01/2027 à 10h00 » (26-118482) et « vendredi 08/01 de 13h30 à 15h00 » (26-117390) n'étaient pas lus (contrôle n° 92)
    jour = (rf"(?<![\d/])(?:0?{fin.day}/0?{fin.month}(?:/(?:{fin:%Y}|{fin:%y}))?(?![\d/])|0?{fin.day}(?:er)? {_MOIS_SIMPLES[fin.month - 1]}(?: {fin:%Y})?)")
    lues, vagues = set(), False
    for m in re.finditer(jour, t):
        if re.search(r"(?:au plus tard|avant|jusqu.au|limite[^.|]{0,20}|inscri[^.|]{0,40}) (?:le |au )?(?:\w+ )?$", t[max(0, m.start() - 60):m.start()]):
            continue            # une limite d'inscription, pas un rendez-vous
        suite = t[m.end():m.end() + 90]
        h = re.match(rf"[ ,:]{{0,3}}(?:(?:a partir|a compter) de {_H}|(?:de|entre) {_H} (?:a|et) {_H}|(?:a )?{_H})", suite)
        if not h:
            continue
        g = [x or "00" if i % 2 else x for i, x in enumerate(h.groups())]
        def dit(i): return f"{int(g[i]):02d}h{g[i + 1]}"
        lues.add(f"à partir de {dit(0)}" if g[0] else f"de {dit(2)} à {dit(4)}" if g[2] else f"à {dit(6)}")
        vagues |= bool(re.match(r"[ ,]*(?:/|-(?! ?\d{1,3},? (?:bis |ter )?(?:rue|avenue|place|bd|boulevard|route|chemin|allee))|ou\b|et (?:a |de )?\d|et/ou|puis|pour le|a (?!l|la)\w* ?\d)", suite[h.end():]))
    if not lues:
        return ""
    return f" {lues.pop()}" if len(lues) == 1 and not vagues else " (heures dans l'avis)"


_SOUPLE = r"(?P<mot>facultative|(?:fortement |vivement )?(?:conseill[ée]e|recommand[ée]e))(?: mais (?:non|pas) obligatoire)?"
_VISITE_AUTRES = (re.compile(rf"(?i){_SOUPLE}\s+pour\s+(?P<qui>les autres lots|les? lots?\s*(?:n\s*°\s*)?\d[\d\s,à et-]*)"),
                  re.compile(rf"(?i)(?:pour )?(?P<qui>les autres lots|\bautres lots)\s*[,:]\s*(?:(?:la )?visite (?:sur site |du site )?(?:est )?)?{_SOUPLE}"),
                  # 26-124661 : « n'est pas obligatoire pour les autres lots mais une visite facultative peut être effectuée »
                  re.compile(rf"(?i)pas obligatoire pour (?P<qui>les autres lots),? mais une visite {_SOUPLE}"))


def visite_des_autres(texte: str, lots) -> str:
    """« , facultative pour les lots 2 à 11 » : ce que l'avis dit de la visite pour les lots où elle n'est pas obligatoire.
    Contrôle n° 63 et regard extérieur du 28/12 (Aix-en-Pévèle, 26-116035) : un peintre se croyait exclu par la visite du lot 1."""
    if not isinstance(lots, list) or isinstance(lots, TousSauf):
        return ""
    for motif in _VISITE_AUTRES:
        m = motif.search(texte or "")
        if not m:
            continue
        mot = "facultative" if m["mot"].lower() == "facultative" else "conseillée"
        nums = re.findall(r"\d{1,2}", m["qui"])
        if nums and re.match(r"(?i)[/:.]\d|h(?:\d|\b)|heures|janv|f[ée]vr|mars|avr|mai\b|juin|juil|ao[uû]t|sept|oct|nov|d[ée]c", texte[m.end():]):
            return ""                               # « le lot 2, 09/12/26 à 9h » : le dernier nombre est une date
        if {int(n) for n in nums} & set(lots):      # l'avis se contredit
            return ""
        qui = re.sub(r"\b0+(?=\d)", "", re.sub(r"(?i)n\s*°\s*", "", m["qui"])).strip(" ,-") if nums else "les autres lots"
        return f", {mot} pour {re.sub(r'(?:,| et| à)$', '', qui)}"
    return ""


def visite_du_lot(autres: str, miens: set) -> str:
    """« facultative », « conseillée » ou rien : ce que `visite_des_autres` dit pour tous les lots de la fiche."""
    m = re.match(r", (facultative|conseillée) pour (.+)$", autres)
    if not m:
        return ""
    return m[1] if m[2] == "les autres lots" or miens <= _numeros_lots(sans_accent(m[2]).lower()) else ""


def visite_rectifiee(ao: dict) -> tuple | None:
    """(mot, dernière date, heure) de la visite non obligatoire qu'un rectificatif ajoute ou déplace. Contrôle n° 64 (Moissac,
    26-120024) : « nouvelle visite le 05/01/2027 », et la fiche n'en disait rien. None si le rectificatif l'impose ou ne date rien."""
    rects = [r for r in RECTIFICATIFS if r.get("parle_visite") and ao["idweb"] in (r.get("annonce_lie") or [])]
    if not rects:
        return None
    dernier = max(rects, key=lambda r: (r.get("dateparution") or "", r["idweb"]))
    lue = visite_avis(dernier, oblige_ailleurs=True)
    mot = "possible, pas obligatoire" if "facultati" in sans_accent(dernier.get("correction") or "").lower() else (ao.get("_visite_libre") or ("",))[0]
    if any(visite_avis(r) for r in rects) or not lue or not lue[1] or not mot:
        return None
    return mot, lue[1], heure_visite(texte_avis(dernier), lue[1])


def visite_txt(ao: dict) -> str:
    """Étiquette de la visite obligatoire. Une date passée se dit, sans retirer la fiche : l'acheteur seul peut dire
    s'il reste un créneau."""
    v = ao.get("_visite")
    if not v:
        # un rectificatif qui parle de la visite a pu la rendre obligatoire : on n'affirme rien, sauf s'il donne une date
        if any(r.get("parle_visite") and ao["idweb"] in (r.get("annonce_lie") or []) for r in RECTIFICATIFS):
            lue = visite_rectifiee(ao)
            if not lue:
                return ""
            mot, fin, heure = lue
            return (f'<span class="tag">Visite du site {mot} : la dernière date, donnée par l\'avis rectifié, le {fin:%d/%m/%Y}, est passée</span>'
                    if fin < date.today() else
                    f'<span class="tag">Visite du site {mot} : dernière date le {fin:%d/%m/%Y}{heure}, d\'après l\'avis rectifié</span>')
        if not ao.get("_visite_libre"):
            if ao.get("_visite_dite"):      # sept avis donnent un jour de visite sans dire si elle est obligatoire (26-117020)
                fin = ao["_visite_dite"]
                return ('<span class="tag">Visite du site annoncée, l\'avis ne dit pas si elle est obligatoire : '
                        + (f"la dernière date écrite, le {fin:%d/%m/%Y}, est passée. Demandez à l'acheteur avant de répondre</span>"
                           if fin < date.today() else f"dernière date le {fin:%d/%m/%Y}{ao.get('_heure_visite') or ''}"
                           + (", à condition de prévenir l'acheteur avant" if ao.get("_inscription") else "") + "</span>"))
            return ""
        mot, fin = ao["_visite_libre"]
        quand = (("prenez rendez-vous ou inscrivez-vous avant d'y aller, voir l'avis ou le dossier" if ao.get("_inscription") else
                          "pour la faire, voir l'avis ou le dossier") if not fin else
                 f"la dernière date écrite dans l'avis, le {fin:%d/%m/%Y}, est passée" if fin < date.today() else
                 f"dernière date écrite dans l'avis, le {fin:%d/%m/%Y}{ao.get('_heure_visite') or ''}"
                 # contrôle n° 75 (Blainville, 26-115978) : rendez-vous à demander par écrit 48 h avant
                 + (", à condition de prévenir l'acheteur avant" if ao.get("_inscription") else ""))
        return f'<span class="tag">Visite du site {mot} : {quand}</span>'
    lots, fin = v
    if lots == "doute":
        quand = ("" if not fin else f". La dernière date écrite, le {fin:%d/%m/%Y}, est passée" if fin < date.today() else
                 f". Dernière date écrite : le {fin:%d/%m/%Y}{ao.get('_heure_visite') or ''}")
        return ('<span class="tag">L\'avis coche « visite obligatoire », puis la dit conseillée ou facultative : '
                f"demandez à l'acheteur avant de répondre{quand}</span>")
    rects = [r for r in RECTIFICATIFS if r.get("parle_visite") and ao["idweb"] in (r.get("annonce_lie") or [])]
    if rects:                                       # les dates du dernier rectificatif, sinon « voir l'avis »
        dernier = max(rects, key=lambda r: (r.get("dateparution") or "", r["idweb"]))
        lue = visite_avis(dernier, oblige_ailleurs=True)
        fin = lue and lue[1]
        heure = heure_visite(texte_avis(dernier), fin) if fin else ""       # 26-125123 : seconde visite, 10 h à 11 h
    debut = "Visite du site obligatoire" + (" pour certains lots" if lots else "")
    if isinstance(lots, list):
        # contrôle n° 40 (26-116035) : visite obligatoire pour le seul gros œuvre, alerte « passée » sur la fiche peinture
        quels = (f"le lot {lots[0]}" if len(lots) == 1 else
                 f"les lots {', '.join(str(n) for n in lots[:-1])} et {lots[-1]}")
        noms = [l for l in ao.get("lots_elec") or [] if not l.startswith("Marché entier")]
        miens = [re.search(r"(?i)\blot\s*(?:n\s*°\s*)?0*(\d{1,2})(?!\d)", etiquette_lot(l, ao)) for l in noms]
        if noms and all(miens) and not rects and not {int(m.group(1)) for m in miens} & set(lots):
            autres = visite_du_lot(ao.get("_visite_autres") or "", {int(m.group(1)) for m in miens})
            if autres:      # contrôle n° 66 (Chermignac, 26-116231) : visite facultative à venir, tue sur la fiche du couvreur
                quand = (("prenez rendez-vous ou inscrivez-vous avant d'y aller, voir l'avis ou le dossier" if ao.get("_inscription") else
                          "pour la faire, voir l'avis ou le dossier") if not fin else
                         f"la dernière date écrite dans l'avis, le {fin:%d/%m/%Y}, est passée" if fin < date.today() else
                         f"dernière date écrite dans l'avis, le {fin:%d/%m/%Y}{ao.get('_heure_visite') or ''}"
                         + (", à condition de prévenir l'acheteur avant" if ao.get("_inscription") else ""))
                return f'<span class="tag">Visite du site {autres} pour {"votre lot" if len(noms) == 1 else "ces lots"} : {quand}</span>'
            return ""       # regard extérieur du 23/12 : « pas pour moi, autant ne rien mettre »
        debut = f"Visite du site obligatoire pour {quels}" + ("" if rects else ao.get("_visite_autres") or "")
        if isinstance(lots, TousSauf):
            debut = f"Visite du site obligatoire, sauf pour le lot {lots.dispense}"
        if not (noms and all(miens)) and fin and fin < date.today():      # numéro du lot inconnu : pas d'alerte ferme
            return (f'<span class="tag">{debut} : la dernière date écrite dans l\'avis, le {fin:%d/%m/%Y}, est passée. '
                    + (f"Si vous visez {quels}" if len(lots) == 1 else "Si votre lot est l'un de ceux où elle est obligatoire")
                    + ", demandez à l'acheteur avant de répondre</span>")
    # même regard : « quel numéro de lot est le mien ? » quand l'étiquette du lot n'en porte pas
    sans_numero = (isinstance(lots, list) and isinstance(lots[0], int) and bool(ao.get("lots_elec"))
                   and not all(re.search(r"(?i)\blot\s*(?:n\s*°\s*)?\d", etiquette_lot(l, ao)) for l in ao["lots_elec"]))
    if not fin and not rects and ao.get("_visite_an"):
        # contrôle n° 64 : « le 6 janvier 2026 » dans un avis de décembre 2026 (Bordeaux, 26-119034)
        an = ao["_visite_an"]
        # Contrôle n° 72 (Deshaies, 26-123771) : « du 5 au 7 janvier 2026 », sur prise de contact, réduit au dernier jour
        debut_visite = ao.get("_visite_an_debut")
        ecrit = f"« du {debut_visite} au {an.day} {MOIS[an.month - 1]} {an.year} »" if debut_visite else f"le {an:%d/%m/%Y}{ao.get('_visite_an_heure') or ''}"
        qui = ("Prenez contact avant : le contact pour la visite est dans l'avis" if ao.get("_ou_visiter") == "contact"
               else "Vérifiez la date auprès de l'acheteur")
        return f'<span class="tag fort">{debut} : l\'avis écrit {ecrit}, sans doute une erreur pour {an.year + 1}. {qui}</span>'
    if not fin and not rects and ao["idweb"] in VISITES_JOURS:
        return f'<span class="tag fort">{debut} : {VISITES_JOURS[ao["idweb"]]}</span>'
    if not fin:
        # regard extérieur du 26/12 (Mauguio, réponse le 4 janvier, visite sans date) : « rien ne me dit que c'est serré »
        lim = ao.get("datelimitereponse")
        proche = bool(lim) and (date.fromisoformat(lim[:10]) - date.today()).days <= VISITE_SERREE
        fort = ' fort' if proche else ''
        serre = ". Date limite proche : vérifiez d'abord qu'une visite est encore possible" if proche else ""
        ou = None if rects else ao.get("_ou_visiter")
        if ou:
            suite = ("le contact pour la visite est dans l'avis" if ou == "contact" else
                     "à demander sur la plateforme de l'acheteur" if ou == "plateforme" else
                     "l'avis ne donne pas de date, prenez rendez-vous auprès de l'acheteur" if ou == "rendezvous" else
                     "l'avis ne donne pas les dates. Cherchez-les dans le dossier à télécharger, au « règlement de la consultation » (les règles pour répondre)"
                     # contrôle n° 85 (Bouilly, 26-125541 : « visite OBLIGATOIRE sur RDV ») : 25 avis lus le 30/12/2026
                     + (". Il faut s'inscrire ou prendre rendez-vous avant de venir" if ao.get("_inscription") else ""))
            lot = ". Le numéro de votre lot est à chercher dans le dossier" if sans_numero else ""
            return f'<span class="tag{fort}">{debut} : {suite}{lot}{serre}</span>'
        ou_dates = "et numéro de votre lot dans le dossier" if sans_numero else "dans l'avis ou le dossier"
        return (f'<span class="tag{fort}">{debut} : dates {ou_dates}'
                + (". Il faut s'inscrire ou prendre rendez-vous avant de venir" if ao.get("_inscription") else "") + f"{serre}</span>")      # Crolles, 26-119095
    if fin < date.today():
        return (f'<span class="tag fort">{debut} : la dernière date écrite dans l\'avis, le {fin:%d/%m/%Y}, est passée. '
                "Demandez à l'acheteur avant de répondre</span>")
    return (f'<span class="tag fort">{debut} : dernière date le {fin:%d/%m/%Y}' + (heure if rects else ao.get("_heure_visite") or "")
            + (", à condition de prévenir l'acheteur avant : inscription ou rendez-vous, voir l'avis" if ao.get("_inscription") else "")
            + (". Le numéro de votre lot est à chercher dans le dossier" if sans_numero else "") + "</span>")


# Visite obligatoire, sauf si l'offre établit « par tout autre moyen » qu'on connaît le site (contrôle n° 92) : 2 avis, lus en entier
VISITES_DISPENSE = {"26-113152", "26-116696"}
_INSCRIPTION = re.compile(r"(?i)à l['’]improviste|\bs['’]\s?(?:inscri|enregistr)|\binscriptions?\b(?! (?:au|sur (?:un|le|l.un des)|à (?:un|l.un des)) (?:registre|r[ôo]le|tableau|ordre|répertoire))|contacter préalablement|\bdemandes? de visite|"
                          r"(?:confirm|indiqu)er (?:leur|votre|sa) (?:présence|venue|participation)|confirmation de (?:leur |votre |sa )?présence|prévenir au moins|"
                          r"(?:prise|prendre|prendront|prennent|fixer|demand\w*)(?: \w+){0,2} (?:de |d['’])?(?:un )?(?:rendez.?vous|rdv)|"
                          r"(?:sur|par) (?:prise de )?(?:rendez.?vous|rdv)|(?:prendre|prendront|prennent) (?:contact|attache)|"
                          # lus le 31/12/2026 : Drancy, Saint-Cyprien, Vénissieux, Angoulême, Toulouse
                          r"confirmation préalable|(?:rendez.?vous|rdv)[^.:;]{0,25}(?:à prendre|(?:être|sera|seront) pris)|"
                          r"contact (?:doit|devra) être pris|visite (?:devra|doit) être programmée avec")


# Regard extérieur du 31/12/2026 (IEP de Rennes, 26-122291) : « Attestation de visite signée à joindre à l'offre », que la fiche
# taisait. Sans elle, l'offre est souvent écartée. Une soixantaine d'avis en parlent.
_PREUVE_VISITE = (r"(?:attestations?|certificats?|bons?|r[ée]c[ée]piss[ée]s?|justificatifs?) (?:de|d.une|des|de la) "
                  r"(?:la )?(?:visite|passage)\b")


# Pleyel, 26-122495 : le rectificatif reporte tout au 27/01/2027, la plateforme aussi (lue le 31/12/2026) ; un lot garde le 20 par oubli
LIMITE_UNIQUE = {"26-122495"}

# L'attestation figure dans la liste des pièces de l'offre, sans verbe à côté. Avis lus le 31/12/2026.
ATTESTATIONS_VISITE_LUES = {"26-119824": "jointe", "26-120928": "jointe", "26-122365": "jointe"}


def attestation_visite_txt(ao: dict, visite: str) -> str:
    """Seulement sous une visite dite obligatoire pour ce lot : ailleurs, l'avis ne demande pas l'attestation à tous."""
    quoi = ao.get("_attestation_visite")
    if not quoi or "Visite du site obligatoire" not in visite or "est passée" in visite or "attestation de visite" in visite:
        return ""
    if any(cle in ATTESTATIONS_LUES and "attestation de visite" in ATTESTATIONS_LUES[cle]
           for cle in ((ao.get("idweb"), ao.get("_metier")), (ao.get("idweb"), None))):
        return ""
    return ('<span class="tag fort">Faites signer l\'attestation de visite sur place : elle est à joindre à votre offre</span>' if quoi == "jointe" else
            '<span class="tag">L\'acheteur remet une attestation de visite : gardez-la pour votre offre</span>')


def attestation_visite(texte: str) -> str:
    """« jointe » si l'avis veut l'attestation de visite dans l'offre, « remise » s'il dit seulement qu'elle est donnée, sinon « »."""
    texte = re.sub(r"\\[nrt]|\s+", " ", texte or "")
    vu = ""
    for m in re.finditer(r"(?i)" + _PREUVE_VISITE, texte):
        avant, apres = texte[max(0, m.start() - 130):m.start()], texte[m.end():m.end() + 230]
        if re.search(r"(?i)(?:aucune?|pas d.une?|pas d.|sans (?:remise|d[ée]livrance) d.une?|dispens\w+[^.]{0,90}) ?$", avant):
            continue
        if re.search(r"(?i)pourr?a? joindre (?:le|la|une?|son|l.) ?$", avant):       # 26-120402 : « pourra joindre »
            continue
        if (re.search(r"(?i)\b(?:join\w+\b[^.]{0,45}?\b(?:offre|plis?|dossier|candidature|r[ée]ponse|pi[èe]ces)|inclu[rs]e?\w*|ins[ée]r\w+|irr[ée]guli\w+|[ée]liminatoire|obligatoire pour pr[ée]senter)\b"
                      r"|(?:remise?|d[ée]pos[ée]e?|fournie?|produite?)s? (?:lors|dans|avec|[àa]) (?:l.|du |le |son |leur )(?:appui de l.)?(?:offre|d[ée]p[ôo]t|dossier|pli|r[ée]ponse)", apres)
                or re.search(r"(?i)(?:sans|joindre (?:une?|leur|son|l.|le)|n.a pas fourni l.|absence d.|non accompagn\w+ (?:de l.|d.une?)) ?$", avant)):
            return "jointe"
        if re.search(r"(?i)remis|d[ée]livr|sign|fourni", avant[-60:] + apres[:90]):
            vu = "remise"
    return vu


def visite_sur_inscription(texte: str) -> bool:
    """L'avis demande de s'inscrire ou de prendre rendez-vous pour la visite. Regard extérieur du 26/12 (peinture,
    Saint-Denis, 26-123742) : « je pourrais rater la visite ». Lu le 26/12/2026 sur 78 avis ; « lieu du rendez-vous » et
    « rendez-vous à l'école » ne sont pas une inscription."""
    # contrôle n° 91 (Cœur Essonne, 26-121736) : « aucune inscription préalable n'est requise » était lu à l'envers
    texte = re.sub(r"(?i)\b(?:aucune?|pas d['’e]) ?(?:prise de |demande de )?(?:inscription|rendez.?vous|rdv)[^.;:)]{0,30}?(?:requise?|nécessaire|demandée?|exigée?|obligatoire)", " ", texte)
    return any(_INSCRIPTION.search(texte[max(0, m.start() - 120):m.end() + 420]) for m in re.finditer(r"(?i)\bvisites?(?:Detail)?\b", texte))


def fourchette_avis(ao: dict) -> tuple | None:
    """(bas, haut) quand l'avis donne une fourchette d'estimation. La fiche n'en montrait que le bas (26-120985 :
    75 000 € pour 75 000 à 95 000 €)."""
    try:
        d = json.loads(ao["donnees"]) if isinstance(ao.get("donnees"), str) else (ao.get("donnees") or {})
        v = {c.rsplit("/", 1)[-1]: float(x) for c, x in _feuilles(d) if re.search(r"valeurEstimee/fourchette/valeur(Basse|Haute)$", c)}
    except ValueError:
        return None
    b, h = v.get("valeurBasse") or 0, v.get("valeurHaute") or 0
    return (round(b), round(h)) if 1000 <= b < h and h not in SEUILS_EUROPEENS else None


def restreinte(ao: dict) -> str | None:
    """« 5 entreprises » quand un avis FNSimple est une procédure adaptée restreinte (`procedureAdapteeR`, contre
    `procedureAdapteeO` pour ouverte) : 6 avis sur 1 351, dont 2 affichés, disaient « Répondre avant le »."""
    try:
        d = json.loads(ao["donnees"]) if isinstance(ao.get("donnees"), str) else (ao.get("donnees") or {})
    except ValueError:
        return None
    def sous(o, *cles):
        for k in cles:
            o = o.get(k) if isinstance(o, dict) else None
        return o

    p = sous(d, "FNSimple", "initial", "procedure")
    if not isinstance(p, dict) or "procedureAdapteeR" not in p:
        return None
    n = re.search(r"\d+", _texte(sous(p, "nbCandidatReduit", "oui", "nbCandidat")))
    return f"{n.group(0)} entreprises" if n and int(n.group(0)) > 1 else "quelques entreprises"


def objet_montant(ao: dict) -> str:
    """Le lot ou tout le marché ? Regards extérieurs du 23/12 (couvreur, Saumur ; peintre, Gironde)."""
    if not ao.get("_par_lot"):
        return "Montant estimé du marché"
    lots = [ao["_par_lot"].get(l) for l in ao["lots_elec"] if not l.startswith("Marché entier")]
    if not lots or None in lots or len({m[0] for m in lots}) > 1:
        return "Montant estimé"             # un des lots affichés n'a pas ce montant : on ne tranche pas
    return "Montant estimé du lot" if len(lots) == 1 else "Montant estimé de chaque lot"


def periode_montant(ao: dict, texte: str) -> str:
    """« toute la durée » ou « 12 mois », seulement quand l'avis l'écrit. Regard extérieur du 25/12 (couvreur, Isère) :
    « 4 000 000 €, par an ou en tout ? » Lus le 26/12/2026 : 8 avis sur 95 qui affichent un montant estimé le disent, et
    celui de Nice (26-115215) vaut pour 12 mois quand les 7 autres couvrent toutes les reconductions."""
    if re.search(r"(?i)estimation[^.;]{0,60}\b(?:[^.;]|(?<=\d)\.(?=\d)){0,60}\(établie sur une durée de 12 mois\)", texte):
        return "pour 12 mois"
    if re.search(r"(?i)valeur estimée correspond à l.estimation du montant annuel", texte):      # contrôle n° 93 (Gers, 26-119578)
        return "par an"
    if re.search(r"(?i)montants? estimatifs? [^.;]{0,60}comprennent la totalité des périodes de reconduction|"
                 r"valeur estimée [^.;]{0,140}pour la durée totale maximale", texte):
        return "pour toute la durée"
    est = (ao.get("_estime") or (None,))[0] or (ao.get("_maximum") or (None, None))[1]
    # le total écrit « pour la durée totale » doit être le montant affiché, pas celui d'un autre lot
    if est and re.search(rf"(?i)(?<!\d){re.escape(f'{round(est):,}'.replace(',', ' '))}(?:[.,]00)? (?:€|euro\(?s?\)?)(?: HT)? "
                         r"(?:sur|pour) la durée (?:totale|globale) du marché", re.sub(r"[\u202f\xa0]", " ", texte)):
        return "pour toute la durée"
    return ""


MONTANT_AFFICHE = r"<dt>(?:Maximum|Montant estimé|Montant écrit)|<b>[^<]*€ (?:estimés|maximum par an)"


def lots_par_dep(ao: dict) -> dict:
    """{département: noms des lots de l'avis qui le nomment}, tous métiers. Contrôle n° 68 (26-111095, lycées d'Auvergne-Rhône-Alpes) :
    douze pages disaient « demandez-lui où sont les travaux » alors que l'avis a un lot par département."""
    d = ao.get("donnees")
    try:
        d = json.loads(d) if isinstance(d, str) else (d or {})
    except ValueError:
        return {}
    noms_lots = [" ".join(html.unescape(v).split()) for c, v in _feuilles(d)
                 if re.search(r"ProcurementProjectLot/cac:ProcurementProject/cbc:Name(/#text)?$|lots/lot/(?:intitule|description)$", c)]
    trouves: dict = {}
    for nom in dict.fromkeys(noms_lots):
        reste, deps = f" {re.sub(r'[^a-z0-9]+', ' ', sans_accent(nom).lower())} ", set()
        for n in sorted(_DEP_PAR_NOM, key=len, reverse=True):       # « haute loire » avant « loire »
            if n in ("lot", "nord"):                                # « Lot 4 », « Isère Nord » : ni le Lot, ni le Nord
                continue
            motif = r"\b" + r" ".join(re.escape(w.rstrip("s")) + "s?" for w in re.sub(r"[^a-z0-9]+", " ", n).split()) + r"\b"
            if re.search(motif, reste):
                deps.add(_DEP_PAR_NOM[n])
                reste = re.sub(motif, " ", reste)
        if " bordeaux " in reste:                # 26-119085 : quatre lots « Bordeaux Métropole Sud », « Bordeaux Centre 1 »…
            deps.add("33")
        for dep in deps:
            trouves.setdefault(dep, []).append(nom)
    return trouves


def limite_lots(ao: dict) -> str:
    """Nombre de lots qu'une entreprise peut demander ou gagner, lu dans la case officielle, s'il est inférieur au nombre de lots.
    Contrôle n° 68 (Toulouse, 26-117589) : un seul lot par entreprise, et la fiche n'en disait rien."""
    d = ao.get("donnees")
    try:
        d = json.loads(d) if isinstance(d, str) else (d or {})
    except ValueError:
        return ""
    feuilles, total = list(_feuilles(d)), nb_lots(ao)
    def plus_petit(case: str) -> int:
        vus = [int(v) for c, v in feuilles if re.search(rf"cbc:{case}(?:/#text)?$", c) and v.strip().isdigit()]
        return min([v for v in vus if v] or [total])
    demandes, gagnes = plus_petit("MaximumLotsSubmittedNumeric"), plus_petit("MaximumLotsAwardedNumeric")
    if demandes < total:
        return "Une entreprise peut répondre pour " + ("un seul lot" if demandes == 1 else f"{demandes} lots au plus") \
            + (f", et en gagner {gagnes}" if gagnes < demandes else "")
    if gagnes < total:
        return "Une entreprise peut gagner " + ("un seul lot" if gagnes == 1 else f"{gagnes} lots au plus")
    return ""


def tous_lots_coches(ao: dict) -> bool:
    """Seule la case « tous les lots » est cochée (contrôle n° 70 : 26-118651, 26-118225). boamp.fr écrit « Possibilité de présenter
    une offre pour : tous lots » : permis ou imposé, l'avis ne tranche pas. eForms : « all », offre exigée pour tous les lots."""
    d = ao.get("donnees")
    try:
        d = json.loads(d) if isinstance(d, str) else (d or {})
    except ValueError:
        return False
    if nb_lots(ao) < 2:
        return False
    cases = [c for c, _ in _feuilles(d)]
    if any(c.endswith("/lots/tousLots") for c in cases):
        return not any(c.endswith(("/lots/unLot", "/lots/plusieursLot")) for c in cases)
    return any(re.search(r"PartPresentationCode(?:/#text)?$", c) and v == "all" for c, v in _feuilles(d))


def venu_d_ailleurs(ao: dict, dep: str) -> bool:
    """Avis étalé sur au moins trois départements, vu depuis un autre que celui de l'acheteur."""
    return len(ao.get("_deps") or []) >= 3 and bool(ao.get("_dep_acheteur")) and ao["_dep_acheteur"] != dep


JOURS_RECENTS = 7


def paru_recent(ao: dict) -> date | None:
    """Date de parution quand l'avis a moins d'une semaine. Deux regards extérieurs (24/12) : « rien ne montre ce qui est
    nouveau ». Un avis correctif n'est pas récent : le marché était déjà ouvert (contrôle n° 54 : 10 avis sur 154)."""
    if ao.get("etat") == "RECTIFICATIF":
        return None
    try:
        paru = date.fromisoformat((ao.get("dateparution") or "")[:10])
    except ValueError:
        return None
    return paru if 0 <= (date.today() - paru).days <= JOURS_RECENTS else None


def date_affichee(ao: dict) -> str:
    """Date de la case « Répondre avant le » ou « Candidater avant le », pour classer comme la fiche se lit. L'ordre reçu
    met en dernier les avis à candidature (Belleville, 25/01 après des fiches du 29/01, relevé le 24/12)."""
    def iso(d):
        return d.astimezone(timezone.utc).isoformat() if isinstance(d, datetime) else str(d)
    lim, futures = ao.get("datelimitereponse"), [x for x in ao.get("_limites") or [] if x > datetime.now(timezone.utc)]
    if not lim:
        return iso(ao.get("_heure_candidatures") or ao.get("_candidatures") or "9999")
    try:
        h = datetime.fromisoformat(lim.replace("Z", "+00:00"))
    except ValueError:
        return lim
    if not h.tzinfo:
        h = h.replace(tzinfo=ZoneInfo("Europe/Paris"))
    return iso(futures[0] if len(futures) > 1 and futures[-1] == h else h)


def visite_passee(ao: dict) -> bool:
    """La visite obligatoire de ce lot est passée : la fiche reste, mais après les autres (regard extérieur du 24/12,
    Brignais en première fiche du Rhône : « on commence par un marché sans doute perdu »)."""
    if ao.get("_restreinte"):       # la visite ne concerne que les entreprises retenues : la fiche n'en parle pas
        return False
    return 'class="tag fort"' in (v := visite_txt(ao)) and "est passée" in v


def rang_metier(ao: dict, metier: str) -> int:
    """0 : la fiche nomme la couverture ; 1 : l'étanchéité seule ; 2 : charpente ou bardage seuls. Deux regards extérieurs
    (24/12, Isère) : le mot « couverture » n'arrivait qu'à la 4e fiche. Mesuré : 43 fiches sur 167 en couverture ne le
    nomment pas, 7 sur 921 dans les quatre autres métiers : l'ordre n'y change pas."""
    if metier != "couverture":
        return 0
    t = sans_accent(" ".join([html.unescape(ao.get("objet") or ""), *(ao.get("lots_elec") or [])])).lower()
    return 0 if re.search(r"couvert|toit|zingu|tuile|ardoise|gouttiere", t) else 1 if "etanch" in t else 2


def dep_acheteur(ao: dict) -> str | None:
    """Département de l'adresse de l'acheteur. Pas `code_departement`, dont l'ordre ne dit rien (CHU de Lyon : 38, 42, 69)."""
    try:
        d = ao.get("donnees")
        d = json.loads(d) if isinstance(d, str) else (d or {})
    except ValueError:
        return None
    cp = _cp_acheteur_eforms(d) or next((v for c, v in _feuilles(d) if re.search(r"organisme/(?:adr/)?cp$", c)), None)
    return _dep_cp(cp) if cp else None


# {nom sans accent ni tiret: nom officiel}, geo.api.gouv.fr le 24/12/2026. Une ville absente de la liste ne s'affiche pas.
_NOMS_COMMUNES = json.loads((Path(__file__).parent / "noms_communes.json").read_text())
_DEPS_COMMUNES = json.loads((Path(__file__).parent / "communes.json").read_text())      # noms portés par une seule commune


def _cle_commune(t: str) -> str:
    t = " ".join(re.sub(r"[^a-z]+", " ", sans_accent(t.replace("œ", "oe").replace("Œ", "OE")).lower()).split())
    return re.sub(r"\bst(e?)\b", r"saint\1", t)


def commune_du_chantier(d: dict, deps: set) -> str | None:
    """Commune des travaux écrite dans les champs « lieu d'exécution » des avis FNSimple et MAPA, lots compris. Regard extérieur
    du 25/12 (électricien de Melun, 26-121346) : « siège : Melun », alors que chaque lot dit Gurcy-le-Châtel. Rien si un
    champ nomme une autre commune, plusieurs lieux, ou un lieu qu'on ne sait pas lire."""
    noms_deps, vus = {_cle_commune(x) for x in DEPS.values()} - {"paris"}, {}
    for chemin, v in _feuilles(d):
        if "lieuExecution" not in chemin or re.search(r"/(?:numvoie|typvoie|nomvoie|voie|cp|numero|type)(?:/|$)", chemin):
            continue
        v = " ".join(html.unescape(v).split()).strip(" .")
        v = re.sub(r"^(?:FR[A-Z0-9]{0,3}\s*-\s*[^,]+(?:,\s*|$)|\(\d[\dAB]\d?\)\s*[^,]+(?:,\s*|$))", "", v)
        cle = _cle_commune(v)
        if not cle or v.isdigit() or cle in noms_deps:
            continue
        # « Plusieurs lieux » à côté de l'adresse de la mairie (26-109124) ; « l'agglomération, dont le siège est à Arles »
        if re.search(r"\b(?:plusieurs|siege|ensemble|territoire|agglomeration|divers|differents?|autres?|perimetre)\b", cle):
            return None
        cp = [(x, n) for x, n in re.findall(r"(?<!\d)(\d{2}\s?\d{3})(?!\d)[\s,-]*([A-Za-zÀ-ÿŒœ'’ -]{2,45})", v)]
        noms = {_commune_en_tete(n) for _, n in cp}
        if not cp:      # « GUIGNES 77 », « Pessac (33) », « Commune de Meyreuil » : rien d'autre que le nom
            nu = re.sub(r"^(?:la )?(?:commune|ville|territoire) (?:de |d |du )", "", cle)
            noms = {_NOMS_COMMUNES.get(nu)}
            if (dep := _DEPS_COMMUNES.get(nu)) and dep not in deps:      # commune d'un autre département : à relire, pas à afficher
                return None
        if any(_dep_cp(re.sub(r"\s", "", x)) not in deps for x, _ in cp) or None in noms or len(noms) != 1:
            return None
        dit = re.findall(r"(?<!\d)(\d{2})(?!\d)", v) if not cp else []
        if any(x not in deps for x in dit):
            return None
        vus[noms.pop()] = True
    return next(iter(vus)) if len(vus) == 1 else None


def _commune_en_tete(t: str) -> str | None:
    """La plus longue commune connue au début du texte : « GURCY-LE-CHÂTEL Date prévisionnelle » donne Gurcy-le-Châtel."""
    mots = _cle_commune(t).split()
    return next((_NOMS_COMMUNES[c] for n in range(len(mots), 0, -1) if (c := " ".join(mots[:n])) in _NOMS_COMMUNES), None)


def ville_acheteur(ao: dict) -> str:
    """Ville du siège de l'acheteur, lue dans l'avis. Regard extérieur du 24/12 (électricien, Bouches-du-Rhône) : « ni ACCM,
    ni où c'est ». Mesuré : 131 fiches sur 519 montraient un lieu. Rien si le champ n'est pas un nom de ville."""
    d = ao.get("donnees")
    try:
        d = json.loads(d) if isinstance(d, str) else (d or {})
    except ValueError:
        return ""
    ville = _cp_acheteur_eforms(d, "cbc:CityName") or next((v for c, v in _feuilles(d) if c.endswith("organisme/ville")), "")
    ville = _cle_commune(re.sub(r"(?i)\bc[ée]dex\b.*|\(.*", " ", html.unescape(str(ville or ""))))
    return _NOMS_COMMUNES.get(ville) or _NOMS_COMMUNES.get(re.sub(r" (e|er|eme|martinique|guadeloupe)$", "", ville)) or ""


def siege(ao: dict, nom: str, lieu: str) -> str:
    """« , siège : Arles » si la ville n'est écrite nulle part ailleurs sur la fiche."""
    ville = ao.get("_ville") or ""
    # « Ville du Mans », « Grand-Bornand (le) » : comparé sans l'article
    cherche = re.sub(r"^(le|la|les|l) ", "", _cle_commune(ville))
    ailleurs = _cle_commune(f"{ao.get('objet') or ''} | {nom} | {lieu or ''}")
    return f", siège : {ville}" if ville and not re.search(rf"\b{cherche}\b", ailleurs) else ""


# Ce que l'avis exige de l'entreprise. Regard extérieur du 25/12 (électricien de Melun) : « je suis seul, est-ce pour moi ? »
# Chiffre d'affaires minimum : lu avis par avis, avec le lot du métier ; un avis nouveau est signalé dans le journal.
CA_LUS = {
    ("26-113292", None): "plus de 4 000 000 € sur l'une des trois dernières années (en groupement, celui du mandataire)",
    # contrôle n° 82 (Pitié-Salpêtrière) : écrit « CA annuel minimum », lot par lot
    ("26-112362", "electricite"): "1 800 000 € par an pour le lot 8, 100 000 € pour le lot 9 (deux lots d'électricité)",
    ("26-112362", "cvc"): "1 800 000 € par an pour le traitement d'air (lot 6), 650 000 € pour la plomberie (lot 7)",
    ("26-112362", "peinture"): "650 000 € par an pour la peinture (lot 5)",
    ("26-112362", "menuiserie"): "1 500 000 € par an pour les menuiseries extérieures (lot 3), 1 200 000 € pour les intérieures (lot 4)",
    # avis entrés par la lecture des lots, passages lus le 30/12/2026
    ("26-125526", "electricite"): "45 000 € par an en moyenne pour l'électricité (lot 4)",
    ("26-125526", "cvc"): "405 000 € par an en moyenne pour le chauffage et la plomberie (lot 3)",
    ("26-118179", "electricite"): "par an, 120 000 € pour le lot 3, 500 000 € pour le lot 4, seul ou en groupement",
    ("26-116184", "couverture"): "au moins le montant des travaux",
    ("26-117290", None): "350 000 € par an en travaux électriques haute tension et courants forts",
    ("26-108806", None): "1 500 000 €",
    ("26-124925", None): "1 500 000 €",       # rectificatif complet du précédent, même exigence
    ("26-121345", None): "plus de 5 000 000 €",
    ("26-118325", None): "1,5 fois le montant des travaux",
    ("26-124675", "couverture"): "6 000 000 € par an pour la charpente bois et la couverture (lot C), 7 500 000 € pour le lot de l'étanchéité (lot B)",
    ("26-124675", "cvc"): "2 200 000 € par an pour la plomberie, le chauffage et la ventilation (lot G)",
    ("26-124675", "electricite"): "1 600 000 € par an pour l'électricité (lot H)",
    ("26-124675", "menuiserie"): "3 600 000 € par an pour les menuiseries intérieures (lot D)",
    ("26-124675", "peinture"): "3 600 000 € par an pour la peinture (lot D)",
    ("26-116187", "cvc"): "l'avis le demande pour vos deux lots, sans dire combien",
    ("26-122127", "cvc"): "470 000 € par an en moyenne pour la plomberie et le chauffage (lot 3), en comptant vos partenaires",
    ("26-122127", "electricite"): "300 000 € par an en moyenne pour l'électricité (lot 4), en comptant vos partenaires",
    ("26-120060", "electricite"): "80 000 € par an en moyenne pour l'électricité (lot 7), en comptant vos partenaires",
    ("26-120060", "cvc"): "par an en moyenne, 100 000 € pour le chauffage et la climatisation (lot 8), 20 000 € pour la plomberie (lot 9), en comptant vos partenaires",
    ("26-120060", "menuiserie"): "par an en moyenne, 24 000 € pour l'agencement et les portes intérieures (lot 4), 115 000 € pour les "
                                 "menuiseries aluminium et la serrurerie (lot 5), en comptant vos partenaires",
    ("26-120060", "peinture"): "45 000 € par an en moyenne pour la peinture (lot 10), en comptant vos partenaires",
}
# lus le 25/12/2026 : le mot « minimum » ou « exigé » y parle d'autre chose, ou d'un lot d'un autre métier
# lu : l'avis l'exige pour d'autres lots seulement (26-116187 : lots 14, plomberie et chauffage, et 16, fluides médicaux)
CA_SANS_OBJET = {("26-116187", m) for m in ("electricite", "couverture", "peinture", "menuiserie")}
CA_ECARTES = {"26-125763", "26-122412", "26-125259", "26-120259", "26-120490", "26-121536", "26-122198", "26-116187", "26-122127", "26-120060", "26-112607"}
# Attestation de formation amiante « sous-section 4 » demandée aux entreprises de ces lots, lue dans l'avis le 29/12/2026 (11 avis ouverts
# la citent, les autres la réservent au désamianteur ou en font un critère de note) : (avis, métier ou None pour tous) -> précision, ou "".
CAPACITE_AMIANTE = "capacité"      # à justifier, sans attestation imposée
ANNONCE_AMIANTE = "annonce"
AMIANTE_LUS = {("26-122495", None): "",
               ("26-115859", None): ANNONCE_AMIANTE,        # Terres de Loire Habitat : annoncé pour tout le marché, aucune attestation citée (contrôle n° 77)
               ("26-115924", None): "", ("26-117390", None): "", ("26-118023", None): ", ou équivalent", ("26-120178", None): "", ("26-123169", None): CAPACITE_AMIANTE,
               ("26-116631", "menuiserie"): "", ("26-116631", "peinture"): "", ("26-116631", "cvc"): "", ("26-123912", "menuiserie"): CAPACITE_AMIANTE}
# lus, sans étiquette : lots non montrés (26-119824, 26-122131, 26-111556 désamiantage), critère de note (26-114585)
AMIANTE_ECARTES = {"26-117024", "26-114990", "26-119824", "26-122131", "26-111556", "26-114585"}
_SOUS_SECTION_4 = re.compile(r"(?i)sous[-\s]*section\s*(?:n°\s*)?4|\bSS ?4\b")
# un point entre deux chiffres (« 1.5 », « 1.500.000 ») ne finit pas la phrase
_PHRASE = r"(?:[^.]|(?<=\d)\.(?=\d))"
_CA_EXIGE = re.compile(rf"(?i)\bCA\s+(?:annuel|moyen|global)?\s*(?:minim|exig)|chiffres?\s+d.affaires?{_PHRASE}{{0,160}}?(?:minim|exig|au moins|sup[ée]rieur)"
                       rf"|(?:minim\w*|exig\w*){_PHRASE}{{0,60}}chiffres?\s+d.affaires?")
_ORGANISMES = (("Qualibat", r"(?i:qualibat)"), ("Qualifelec", r"(?i:qualif[ée]lec)"), ("QualiPAC", r"(?i:qualipac)"),
               ("QualiPV", r"(?i:qualipv)"), ("RGE", r"\bRGE\b"))


def qualifications_avis(a: dict) -> list:
    """Organismes de qualification cités par l'avis. Un code Qualibat en 1 (démolition, désamiantage, échafaudage,
    terrassement) ne concerne aucun de nos métiers ; « classe d'effectif » n'est pas une qualification."""
    t = re.sub(r"(?i)classe d.effectif\s*\(r[ée]f[ée]rentiel qualibat\)", " ", texte_avis(a))
    noms = [n for n, p in _ORGANISMES if re.search(p, t)]
    if "Qualibat" in noms:
        suites = [t[m.end():m.end() + 45] for m in re.finditer(r"(?i)qualibat", t)]
        codes = [re.search(r"\b(\d)\.?\d\.?\d{1,2}\b", x) for x in suites]
        if codes and all(c and c.group(1) == "1" for c in codes):
            noms.remove("Qualibat")
    return noms


# Qualification demandée lot par lot, lue dans l'avis : elle s'affichait sur les fiches de tous les métiers (contrôle n° 86, 61 avis
# relus le 30/12/2026). {avis: {métier: noms}} ; un métier absent n'a rien à fournir, d'après l'avis.
QUALIFS_LUES = {
    "26-115805": {},          # dit en entier dans ATTESTATIONS_LUES
    "26-112149": {"cvc": ["Qualibat"], "electricite": ["Qualifelec"], "peinture": ["Qualibat"]},
    "26-114990": {"cvc": ["Qualifelec"], "electricite": ["Qualifelec"]},         # lot 8, CVC et plomberie : « Qualifelec Mgti », écrit tel quel
    "26-115058": {"cvc": ["Qualibat"], "electricite": ["Qualifelec"], "peinture": ["Qualibat"]},
    "26-115281": {"cvc": ["Qualibat"]},
    "26-115924": {"couverture": ["Qualibat"], "electricite": ["Qualifelec"]},
    "26-117757": {"couverture": ["Qualibat"]},                                    # 3212 : étanchéité, le lot 1
    "26-118459": {},                                                              # lot 6, fluides médicaux : voir ATTESTATIONS_LUES
    "26-119569": {"cvc": ["Qualibat"], "electricite": ["Qualifelec"], "menuiserie": ["Qualibat"], "peinture": ["Qualibat"]},
    "26-119709": {},                                                              # lot 3, gros œuvre
    "26-120060": {"cvc": ["Qualibat", "Qualifelec"], "electricite": ["Qualifelec"], "menuiserie": ["Qualibat"], "peinture": ["Qualibat"]},
    "26-120702": {"menuiserie": ["Qualibat"], "peinture": ["Qualibat"]},
    "26-121293": {"cvc": ["Qualibat"], "electricite": ["Qualifelec"]},
    "26-122365": {"menuiserie": ["Qualibat"]},                                    # lot 3, façade à ossature bois
    "26-122956": {"cvc": ["Qualibat"], "menuiserie": ["Qualibat"], "peinture": ["Qualibat"]},
    "26-122970": {"couverture": ["Qualibat"], "cvc": ["Qualibat"], "electricite": ["Mgti", "Cfmgti", "RGE"], "menuiserie": ["Qualibat"]},
    "26-122988": {"cvc": ["Qualibat"], "electricite": ["Qualifelec"]},
    "26-123000": {"electricite": ["Qualifelec"], "menuiserie": ["Qualibat"]},
    "26-123004": {"couverture": ["Qualibat"], "cvc": ["Qualibat"], "peinture": ["Qualibat"]},
    "26-123141": {"electricite": ["Mgti 2"]},
    "26-123742": {"menuiserie": ["Qualibat"]},
    "26-125526": {"cvc": ["Qualibat"], "electricite": ["Lcpt", "Mgti", "Cflcpt"]},
}


_EQUIVALENT = re.compile(r"equivalen|\bou (?:par |a defaut )?(?:des |de |les |leurs )?references|tout (?:autre )?moyen de preuve")


def qualif_ou_equivalent(texte: str) -> bool:
    """L'avis accepte-t-il autre chose que le certificat ? Regard extérieur du 26/12 (peintre, Angers, 26-119213) : « mon mari
    n'a peut-être pas Qualibat, est-ce éliminatoire ? ». L'avis écrit « ou des références de travaux »."""
    t = sans_accent(texte).lower()
    return any(_EQUIVALENT.search(t[max(0, m.start() - 200):m.end() + 250]) for m in re.finditer(r"qualibat|qualifelec|\brge\b", t))


_MH = r"(?:monuments? historiques?|[ée]difices? (?:class|prot[ée]g|inscrit))"
_MH_DEMANDE = re.compile(rf"(?i)r[ée]f[ée]rences?\b[^|]{{0,140}}?{_MH}|travaux ex[ée]cut[ée]s sur les {_MH}|qualifications?[^.|]{{0,60}}? sur (?:des |les )?{_MH}")


def monuments_demandes(texte: str) -> bool:
    """L'avis demande-t-il une expérience des monuments historiques ? Contrôle n° 63 (Palais de la Bourse de Lille, 26-124655 :
    « niveau minimal exigé : 1 référence sur des Monuments historiques ») : la fiche ne le disait pas, un menuisier préparait son
    offre pour rien. Une phrase qui ne vise qu'un lot ne vaut pas pour les autres : rien n'est dit."""
    m = _MH_DEMANDE.search(texte or "")
    return bool(m and not re.search(r"(?i)pour le lot \d[^|]{0,40}$", texte[max(0, m.start() - 60):m.start()]))


# Attestations citées dans l'avis et tues par la fiche : 26 passages lus le 29/12/2026 sur les avis ouverts. {(avis, métier): phrase}
_ATTESTATION_FLUIDES = "Attestation de capacité pour les fluides frigorigènes demandée"
_QUALIF_ANGOULEME = "Qualifications Qualifelec et APSAD obligatoires pour le lot d'électricité, dit l'avis"
ATTESTATIONS_LUES = {
    ("26-113292", None): "Qualifelec ME4-TN4 et certification IPMVP, ou preuves équivalentes : sans elles, la candidature est rejetée",
    # contrôle n° 93 : minimum de références écrit dans l'avis. 805 avis cherchés, 26 parlent de références, 7 posent un minimum pour un lot affiché
    **{("26-115803", m): "L'avis exige au moins deux références de travaux comparables, avec attestations de bonne exécution : sans elles, le candidat est éliminé"
       for m in ("couverture", "menuiserie", "peinture")},
    ("26-122993", None): "L'avis demande au moins trois références de travaux comparables, de moins de cinq ans",
    ("26-117290", "electricite"): "L'avis demande au moins trois références de travaux comparables, de moins de cinq ans",
    ("26-117315", None): "L'avis attend au moins trois chantiers de rénovation de 1 500 m² ou plus, de moins de cinq ans : "
                         "l'un en hôpital ou clinique, l'un en site occupé, l'un avec un dossier remis en BIM",
    ("26-124847", "electricite"): "Lot 2 : Qualifelec et trois qualifications FNTP demandées. Pour chacune qui vous manque, l'avis demande "
                                  "trois références de moins de cinq ans, en ville dense",
    # contrôle n° 91
    ("26-121736", "electricite"): "Qualification RGE photovoltaïque (SPV3 ou PSPV3) demandée pour le lot 6",
    ("26-115805", "cvc"): "L'avis exige la Qualibat 5232 (pompe à chaleur, groupe froid) ou une preuve équivalente pour le lot 18",
    ("26-116631", "electricite"): "Attestation APSAD (sécurité incendie) à joindre pour le lot 8 : sans elle, votre offre n'est pas régulière",
    ("26-115058", "electricite"): "Certification APSAD (détection) ou équivalence demandée pour le lot 2",
    ("26-116654", "electricite"): "Certification APSAD F7 ou équivalent demandée pour la maintenance de la détection incendie",
    ("26-118025", "cvc"): _ATTESTATION_FLUIDES,
    ("26-113925", "cvc"): _ATTESTATION_FLUIDES + " (catégorie I) : la vôtre ou celle de votre sous-traitant déclaré",
    ("26-122988", "cvc"): _ATTESTATION_FLUIDES + " pour le lot 1 (catégorie I)",
    ("26-120060", "cvc"): _ATTESTATION_FLUIDES + " pour le lot 8 (chauffage, climatisation)",
    ("26-115924", "cvc"): _ATTESTATION_FLUIDES + " pour le lot 7",
    # contrôle n° 78
    ("26-115803", "electricite"): "Qualifications MGTI (courants forts) et CFMGTI2 (courants faibles) : niveau minimal exigé pour le lot 17",
    # contrôle n° 83
    ("26-118763", "electricite"): _QUALIF_ANGOULEME, ("26-118763", "cvc"): _QUALIF_ANGOULEME,
    ("26-117024", "couverture"): "L'avis exige 15 personnes au moins dans l'entreprise et la Qualibat 2312 pour le lot 4, 10 personnes et la Qualibat 3211 pour le lot 5, ou équivalent",
    ("26-117024", "cvc"): "L'avis exige 10 personnes au moins dans l'entreprise et trois Qualibat (5112, 5232, 5312), ou équivalent",
    ("26-117024", "electricite"): "L'avis exige 15 personnes au moins dans l'entreprise et Qualifelec Mgti classe 3 pour le lot 14, 10 personnes et la Qualibat 5912 pour le lot 16, 2 personnes et des références pour le lot 20, ou équivalent",
    ("26-117024", "menuiserie"): "L'avis exige 10 personnes au moins dans l'entreprise, la Qualibat 3521 ou équivalent pour le lot 7, des références pour le lot 9",
    ("26-117024", "peinture"): "L'avis exige 10 personnes au moins dans l'entreprise et des références pour le lot 10",
    ("26-118459", "cvc"): "Qualibat 5122 et certification ISO 13485, ou équivalents, demandées pour le lot des fluides médicaux seulement",      # n° 86
    # contrôle n° 84
    ("26-124655", None): "Au moins un chantier de menuiseries extérieures sur monument historique, en site occupé, dans les cinq dernières années : c'est le minimum exigé",
    ("26-121566", None): "Le contrat comprend des documents « en diffusion restreinte » : le dossier dit quelles précautions prendre",
    ("26-123760", None): "Le contrat comprend des documents « en diffusion restreinte » : le dossier dit quelles précautions prendre",
    ("26-111564", None): "Le contrat peut comprendre des documents « en diffusion restreinte » : le dossier dit quelles précautions prendre",
    ("26-124328", None): "Le marché comprend aussi le désamiantage, les faux plafonds, la peinture, les sols et les cloisons",       # contrôle n° 79
    ("26-108597", None): "Un certificat de qualification, ou équivalent, est à joindre : voir l'article 2.14 du règlement de la consultation",
}
# Les prochains avis du même genre : une visite proposée avec d'autres mots, jamais une exigence. Essayé sur 576 avis le 30/12/2026.
VISITE_AUTREMENT = re.compile(r"(?:souhait|desir|peuvent|pourra|invite)[^.|]{0,80}\bvisit(?:e|er)\b|"
                              r"\bvisites? [^.|]{0,90}(?:sur rendez|a la demande|non obligatoire|n'est pas obligatoire|facultative|pas de caractere obligatoire)")


def visite_autrement(texte: str) -> bool:
    texte = " ".join(sans_accent(texte or "").lower().replace("’", "'").split())
    return bool(VISITE_AUTREMENT.search(texte)) and not re.search(r"(?<!non )(?<!pas )obligat\w+ [^.|]{0,60}visite|visites? [^.|]{0,60}(?<!pas )(?<!non )(?<!caractere )obligatoires?\b", texte)


_VISITE_DEMANDE = "Visite du site conseillée, pas obligatoire : "
# Visites et rendez-vous que la lecture automatique ne voit pas : chaque phrase lue dans l'avis (contrôle n° 78, 30/12/2026)
_SENSIBLE = ("Marché « sensible » : l'État contrôle d'abord les candidats, seuls ceux sans réserve remettent une offre. "
             "La visite du site est alors obligatoire, sur rendez-vous")
RENDEZ_VOUS_LUS = {
    # contrôle n° 93 : obligatoire pour les lots 1, 2, 7, 12 à 14 et 16, « facultative » pour les autres
    **{("26-118722", m): "Visite du site facultative pour vos lots, d'après l'avis" for m in ("couverture", "menuiserie")},
    ("26-118722", "peinture"): "Visite du site facultative pour votre lot, d'après l'avis",
    # contrôle n° 93 : case « visite » cochée, « En phase offre uniquement »
    "26-110350": "La visite du site vient après cette sélection, avec l'offre : le règlement de la consultation dit comment",
    "26-122263": _SENSIBLE, "26-122310": _SENSIBLE,       # contrôle n° 83, les deux avis lus
    # rectificatif 26-121916 : obligatoire pour les lots 1, 2, 3, 11 et 12, alors que l'avis disait le contraire
    ("26-120231", "electricite"): "Visite du site obligatoire pour ce lot, corrigé par l'acheteur : l'attestation de visite est à joindre à l'offre",
    ("26-120231", "cvc"): "Visite du site obligatoire pour ce lot, corrigé par l'acheteur : l'attestation de visite est à joindre à l'offre",
    ("26-120231", "couverture"): "Visite du site obligatoire pour la charpente (lot 3), corrigé par l'acheteur : l'attestation de visite est à joindre à l'offre",
    "26-108597": "L'avis demande de prendre rendez-vous avec la mairie, sans dire si c'est obligatoire : appelez-la vite",
    "26-118169": "Visite du site possible sur rendez-vous avec les services techniques : l'avis ne la dit pas obligatoire",
    "26-122118": "Visite du site possible : prenez d'abord contact avec l'acheteur",
    "26-117120": "Visite du site possible à la demande, sur rendez-vous avec l'acheteur",
    "26-120155": _VISITE_DEMANDE + "vous la faites seul, sans rendez-vous",
    "26-120178": _VISITE_DEMANDE + "elle sert à voir les rues et les accès, pas les logements",
    ("26-122547", "electricite"): "Visite des lieux pas obligatoire pour votre lot, le lot 8 : pour la faire, voir l'avis",
    "26-119616": "Visite du site pas obligatoire : le terrain est nu et en libre accès",
    "26-115627": "Visite du site prévue : le règlement de la consultation dit comment, et si elle est obligatoire",
    "26-123560": "Visite du site possible sur rendez-vous : les dates sont à l'article 4-4 du règlement de la consultation",
    "26-124684": "Visite du site prévue : le règlement de la consultation dit comment, et si elle est obligatoire",
    "26-124973": "Visite du site : l'article 1 du règlement de la consultation dit comment, et si elle est obligatoire",
    "26-120713": "Visite du site : l'article 6.2 du règlement de la consultation dit si elle est obligatoire",
}


# L'avis écrit « ou références équivalentes » : la fiche disait de le demander (contrôle n° 81). Les cinq passages proches lus le 30/12/2026.
REFERENCES_ADMISES = {"26-122023", "26-114611", "26-123894"}


# La mention lue à la main dit déjà quelle expérience des monuments historiques est exigée (contrôle n° 84)
ATTESTATIONS_MH = {("26-124655", None)}


def exigences_txt(ao: dict) -> str:
    out = ""
    if ao.get("_mh") and (ao.get("idweb"), None) not in ATTESTATIONS_MH:
        out += '<span class="tag fort">Expérience des monuments historiques demandée : références de chantiers ou qualification</span>'
    if ca := ao.get("_ca"):
        out += f'<span class="tag fort">Chiffre d\'affaires minimum exigé : {esc(re.sub(r"(?<=[0-9]) (?=[0-9€])", chr(160), ca))}</span>'
    if (amiante := AMIANTE_LUS.get((ao.get("idweb"), ao.get("_metier")), AMIANTE_LUS.get((ao.get("idweb"), None)))) is not None:
        # contrôle n° 76 : deux avis acceptent d'autres preuves que l'attestation
        out += ('<span class="tag fort">Personnel formé à l\'amiante (sous-section 4) : à justifier, voir l\'avis</span>'
                if amiante is CAPACITE_AMIANTE else
                '<span class="tag fort">Travaux annoncés sur des matériaux amiantés (sous-section 4) et du plomb : demandez à l\'acheteur si votre lot est concerné</span>'
                if amiante is ANNONCE_AMIANTE else
                f'<span class="tag fort">Attestation de formation amiante (sous-section 4) demandée{amiante}</span>')
    if rendez_vous := RENDEZ_VOUS_LUS.get(ao.get("idweb")) or RENDEZ_VOUS_LUS.get((ao.get("idweb"), ao.get("_metier"))):
        out += f'<span class="tag fort">{esc(rendez_vous)}</span>'
    elif ao.get("_visite_autrement"):
        out += '<span class="tag">L\'avis parle d\'une visite du site, sans l\'imposer : voir l\'avis pour la faire</span>'
    if attestation := ATTESTATIONS_LUES.get((ao.get("idweb"), ao.get("_metier")), ATTESTATIONS_LUES.get((ao.get("idweb"), None))):
        out += f'<span class="tag fort">{esc(attestation)}</span>'
    # Qualifelec ne concerne que l'électricité (même regard : affiché sur une fiche de peinture)
    noms = [n for n in ao.get("_qualifs") or [] if n != "Qualifelec" or ao.get("_metier") in ("electricite", "cvc")]
    if re.search(r"Quali(?:felec|bat)", attestation or ""):      # l'exigence lue est déjà écrite au-dessus : pas de « vérifiez » en plus
        noms = []
    if noms and ao.get("idweb") in REFERENCES_ADMISES:
        out += (f'<span class="tag">Qualification citée : {esc(", ".join(noms))}. L\'avis accepte aussi des références de chantiers '
                "équivalentes : joignez-les</span>")
    elif noms and ao.get("_equivalent"):
        out += (f'<span class="tag">Qualification citée : {esc(", ".join(noms))} ou équivalent. Si vous ne l\'avez pas, demandez '
                "à l'acheteur si vos références de chantiers suffisent</span>")
    elif noms:
        out += (f'<span class="tag">L\'avis cite une qualification ({esc(", ".join(noms))}) : vérifiez si elle est demandée '
                "pour votre lot</span>")
    return out


# Heure des avis d'outre-mer (contrôle n° 62) : en Guyane (26-124649), « 16h00 » était l'heure de Paris, midi à Cayenne. Un
# artisan arrivait quatre heures trop tard. 30 avis : 7 donnent un fuseau, les autres ne disent rien.
FUSEAUX = {"971": "America/Guadeloupe", "972": "America/Martinique", "973": "America/Cayenne", "974": "Indian/Reunion",
           "975": "America/Miquelon", "976": "Indian/Mayotte", "977": "America/St_Barthelemy", "978": "America/Marigot"}
# le champ et le texte se contredisent : le champ dit le 20, le texte le 21 à midi, heure locale
# 26-116051 : « 12h00, heure de la Guadeloupe (UTC-4) », dans une phrase de l'avis (contrôle n° 70)
# 26-106996 : « heure de la Réunion (GTM+4) » (contrôle n° 86)
HEURES_LUES = {"26-116051": "Heure locale", "26-106996": "Heure locale", "26-108597": "Heure lue sur la plateforme de dépôt, qui ne dit pas si c'est l'heure locale ou celle de Paris", "26-118108": "L'avis écrit aussi le 21/01/2027 à 12h00, heure locale : vérifiez dans le dossier"}

# Contrôle n° 72 : l'avis et la plateforme où l'offre se dépose ne donnent pas la même heure. On montre la plus tôt, et on le dit.
# 26-124685 (Nuits-Saint-Georges) : 17h30 dans l'avis, 12h00 sur marches.ternum-bfc.fr, page lue le 29/12/2026.
# 26-114337 (Nogent-le-Rotrou) : 13h00 dans l'avis, 12h00 sur marches-publics.gouv.fr, page lue le 31/12/2026 (outils/dates_plateforme.py).
HEURES_PLATEFORME = {"26-124685": ("2027-02-05T17:30", 12, 0), "26-114337": ("2027-01-05T13:00", 12, 0)}
# L'avis, ou son rectificatif, ne donne pas d'heure ; la plateforme l'affiche. Pages lues le 31/12/2026. Clé, jour, heure.
HEURES_MANQUANTES = {"26-101615": ("2027-01-11", 12, 0),        # Clichy, marches.maximilien.fr
                     "26-115234": ("2027-01-15", 16, 0),        # Montfavet, e-marchespublics.com
                     "26-108597": ("2027-01-07", 12, 0),        # Saint-Laurent-du-Maroni, e-marchespublics.com
                     "26-115546": ("2027-01-20", 12, 0),        # Finistère, marches.megalis.bretagne.bzh
                     "26-117884": ("2027-01-15", 23, 59)}       # Bazoches-les-Gallerandes, marches-publics.info
# La plateforme affiche une date plus tardive, sans avis de report au BOAMP ni au TED. La plus tôt reste affichée, l'autre est dite.
# Clé, date et heure de la fiche, date de la plateforme, jour de lecture. Nevers : 32 jours au lieu de 4.
REPORTS_PLATEFORME = {"26-115915": ("2027-01-04T12:00", "01/02/2027 à 12h00", "31/12/2026"), "26-113295": ("2027-01-19T12:00", "26/01/2027 à 12h00", "31/12/2026"),
                      "26-118407": ("2027-01-08T12:00", "18/01/2027 à 12h00", "31/12/2026")}      # Capbreton, demat-ampa.fr

# Le lien de l'avis mène à « L'accès à cette consultation n'est pas autorisé » : peut-être retirée, aucun avis ne le dit. {avis: jour de lecture}
DOSSIERS_REFUSES = {"26-111924": "02/01/2027"}       # Castres, 8e RPIMa, marches-publics.gouv.fr


def reporter(a: dict, maintenant: datetime) -> None:
    """La date de l'avis est passée, celle de la plateforme non : l'appel reste, à la date de la plateforme, et la fiche dit d'où elle vient."""
    tard = REPORTS_PLATEFORME.get(a.get("idweb"))
    if tard and (a.get("datelimitereponse") or "").startswith(tard[0]) and _clos(a, maintenant):
        a["datelimitereponse"] = datetime.strptime(tard[1], "%d/%m/%Y à %Hh%M").replace(tzinfo=_fuseau(a)).isoformat()


def decalage_ecrit(texte: str) -> int | None:
    """Heures d'écart avec Greenwich écrites à côté de la date limite (« 12:00:00+04:00 »), si l'avis n'en donne qu'une."""
    lus = set(re.findall(r"(?:EndTime|dateReceptionOffres) : [^,]{0,30}?\d\d:\d\d(?::\d\d)?(?:\.\d+)?([+-]\d\d):?00\b", texte))
    return int(lus.pop()) if len(lus) == 1 else None


def heure_outre_mer(ao: dict, dep: str, h: datetime) -> tuple:
    """(heure à afficher, explication). Quand l'heure écrite est celle de Paris, on affiche la plus tôt des deux lectures."""
    local, mur = ZoneInfo(FUSEAUX[dep]), h.replace(tzinfo=None)
    sur_place = mur.replace(tzinfo=local)
    if ao.get("idweb") in HEURES_LUES:
        return sur_place, HEURES_LUES[ao["idweb"]]
    ecrit = ao.get("_decalage")
    if ecrit is not None and timedelta(hours=ecrit) == sur_place.utcoffset():
        return sur_place, "Heure locale"
    paris = mur.replace(tzinfo=ZoneInfo("Europe/Paris"))
    if ecrit is not None and timedelta(hours=ecrit) == paris.utcoffset():
        converti = paris.astimezone(local)
        if converti.replace(tzinfo=None) < mur:
            return converti, f"Heure locale. L'avis donne {mur:%H}h{mur:%M}, heure de Paris"
        return paris, f"Heure de Paris d'après l'avis, soit {converti:%H}h{converti:%M} sur place : à confirmer dans le dossier"
    return sur_place, "L'avis ne dit pas si c'est l'heure locale ou celle de Paris"


def card_ouvert(ao: dict, dep: str = "") -> str:
    lim = ao.get("datelimitereponse")
    lim_txt = datetime.fromisoformat(lim[:10]).strftime("%d/%m/%Y") if lim else "voir l'avis"
    lim_titre = "Répondre avant le"
    # Regard extérieur du 23/12 : « avant le 15, c'est le 14 ou le 15 ? » L'heure s'affiche toujours. 23h59 est aussi
    # la valeur de secours d'un rectificatif sans heure (fetch.date_rectifiee) : on renvoie alors à l'avis.
    h = None
    if lim and len(lim) >= 16:
        try:
            h = datetime.fromisoformat(lim.replace("Z", "+00:00"))
            if not h.utcoffset():       # heure de l'API jamais relue dans le texte ; sinon c'est déjà l'heure écrite
                h = h.astimezone(ZoneInfo("Europe/Paris"))
        except ValueError:
            pass
    if h:
        lim_txt = f"{h:%d/%m/%Y}" + (f" à {h:%H}h{h:%M}" if f"{h:%H%M}" not in ("2359", "0000") else ", heure à vérifier dans l'avis")
    est = ao.get("_estime") or (None, None, False)
    # avis alloti : le plus petit lot n'est pas forcément celui du métier affiché, on n'écrit pas de montant
    f = ao.get("_fourchette")
    somme = f"{euro(f[0])} à {euro(f[1])}" if f and est[0] == f[0] else euro(est[0]) if est[0] else ""
    montant_txt = (f'<div><dt>{"Maximum par an" if ao.get("_annuel") == "an" else objet_montant(ao)}</dt>'
                   f'<dd>{somme}{" " + ao["_periode"] if ao.get("_periode") and ao.get("_annuel") != "an" else ""}</dd></div>' if est[0] and not est[2] and ao.get("_annuel") != "flou" else "")
    if not montant_txt and ao.get("_maximum") and ao.get("_annuel") != "flou":
        montant_txt = (f'<div><dt>{ao["_maximum"][0]}</dt><dd>{euro(ao["_maximum"][1])}'
                       + (" " + ao["_periode"] if ao.get("_periode") and ao["_maximum"][0].startswith("Montant") else "") + "</dd></div>")
    part_absente = False
    if not montant_txt and ao.get("_selon_lot") and not ao.get("_annuel"):
        b, m = ao["_selon_lot"]
        montant_txt = f"<div><dt>Montant estimé, selon le lot</dt><dd>de {euro(b)} à {euro(m)}</dd></div>"
    if not montant_txt and ao.get("_total") and not ao.get("_annuel") and not any(prix for _, prix in etiquettes_utiles(ao)):
        t = ao["_total"][0]
        total = euro(t) if not isinstance(t, tuple) else f"{euro(t[0])} à {euro(t[1])}" if t[0] else f"au plus {euro(t[1])}"
        montant_txt = f'<div><dt>Tous lots réunis, estimé</dt><dd>{total}</dd></div>'
        # regard extérieur (26/12, couvreur, Hérault) : « et la part du menuisier ? Rien »
        part_absente = not ao["_total"][1] and not ao.get("_ecrit") and not ao.get("_sommes")
    if not montant_txt and ao.get("_plafond_lots") and not ao.get("_annuel") and not any(prix for _, prix in etiquettes_utiles(ao)):
        b, m = ao["_plafond_lots"]      # champ BT-709 : reconductions comprises
        combien = f"de {euro(b)} à {euro(m)} selon le lot" if b != m else euro(m) + (" par lot" if len(ao["lots_elec"]) > 1 or ao["lots_elec"][0].startswith("Marché entier") else " pour ce lot")
        montant_txt = f"<div><dt>Maximum, toute la durée</dt><dd>{combien}</dd></div>"
    if ao.get("_ecrit"):        # lu à la main : il prime (26-122232 : le champ « estimation » porte en fait le plafond)
        montant_txt = f'<div><dt>Montant écrit dans l\'avis</dt><dd>{esc(ao["_ecrit"][0])}</dd></div>'
    # Quatre regards extérieurs partaient sur une fiche muette : l'explication n'arrivait qu'après toutes les fiches (28/12/2026)
    if not montant_txt and not any(prix for _, prix in etiquettes_utiles(ao)):
        # le lecteur suivant : « absent, ou pas clair, c'est lequel des deux ? » 343 avis sur 358 n'ont aucun montant dans tout leur texte
        montant_txt = ("<div><dt>Montant</dt><dd><small>" + ("L'avis n'en donne pas" if ao.get("_muet") else
                       "Pas assez clair dans l'avis pour être affiché") + "</small></dd></div>")
    # Lots à dates différentes (26-118891 : 5 et 15 janvier) : la première encore ouverte, sinon l'artisan la rate.
    futures = [x for x in ao.get("_limites") or [] if x > datetime.now(timezone.utc)]
    if h and len(futures) > 1 and futures[-1] == h:
        lim_txt = f"{futures[0]:%d/%m/%Y} à {futures[0]:%H}h{futures[0]:%M} pour certains lots : voir l'avis"
        h = futures[-1]
    elif h and futures == [h] and len(ao.get("_limites") or []) > 1:      # Pithiviers (26-111668) : 14 lots clos à midi, un à 13 h
        lim_txt += " pour les derniers lots, les autres sont clos : voir l'avis"
    if not lim and ao.get("_candidatures"):     # procédure restreinte : d'abord la candidature, l'offre après sélection
        lim_titre = "Candidater avant le"
        h = ao.get("_heure_candidatures")       # contrôle n° 38 : l'heure est dans l'avis, 7 fiches sur 7 ne la disaient pas
        lim_txt = f"{ao['_candidatures']:%d/%m/%Y}" + (f" à {h:%H}h{h:%M}" if h else ", heure dans l'avis")
    if ao.get("_restreinte"):       # contrôle n° 45 (26-120060) : la date du champ « offres » est celle des candidatures
        lim_titre = "Candidater avant le"
    manque = HEURES_MANQUANTES.get(ao.get("idweb"))
    if manque and h and f"{h:%Y-%m-%d}" == manque[0] and ", heure à vérifier dans l'avis" in lim_txt:
        h = h.replace(hour=manque[1], minute=manque[2])
        lim_txt = lim_txt.replace(", heure à vérifier dans l'avis", f" à {h:%H}h{h:%M}") + ("" if dep in FUSEAUX else "<small>Heure lue sur la plateforme de dépôt</small>")
    if dep in FUSEAUX and h and f"{h:%d/%m/%Y} à {h:%H}h{h:%M}" in lim_txt:      # sinon : heure inconnue, ou premier lot affiché
        avant = f"{h:%d/%m/%Y} à {h:%H}h{h:%M}"
        h, precision = heure_outre_mer(ao, dep, h)
        lim_txt = lim_txt.replace(avant, f"{h:%d/%m/%Y} à {h:%H}h{h:%M}") + f"<small>{precision}</small>"
    tot = HEURES_PLATEFORME.get(ao.get("idweb"))
    if tot and h and f"{h:%Y-%m-%dT%H:%M}" == tot[0]:       # l'avis corrigé entre-temps : la table ne s'applique plus
        dit = f"{h:%H}h{h:%M}"
        h = h.replace(hour=tot[1], minute=tot[2])
        lim_txt = lim_txt.replace(dit, f"{h:%H}h{h:%M}") + f"<small>La plateforme de dépôt donne {h:%H}h{h:%M}, l'avis {dit} : retenez {h:%H}h{h:%M}</small>"
    tard = REPORTS_PLATEFORME.get(ao.get("idweb"))
    if tard and h and f"{h:%Y-%m-%dT%H:%M}" == tard[0]:
        lim_txt += f"<small>La plateforme de dépôt affiche le {tard[1]} : c'est peut-être reporté, vérifiez-y</small>"
    elif tard and h and f"{h:%d/%m/%Y à %Hh%M}" == tard[1]:
        lim_txt += (f"<small>Date lue le {tard[2]} sur la plateforme de dépôt. L'avis disait le {datetime.fromisoformat(tard[0]):%d/%m/%Y} : "
                    "vérifiez sur la plateforme avant de préparer votre offre</small>")
    if ao.get("idweb") in DOSSIERS_REFUSES:
        lim_txt += f"<small>Le {DOSSIERS_REFUSES[ao['idweb']]}, la plateforme refusait l'accès à ce dossier. Demandez à l'acheteur si l'appel tient toujours : son contact est dans l'avis officiel</small>"
    # Le jour même, l'heure compte : un avis qui ferme à midi ne l'est plus l'après-midi (contrôle n° 11).
    ferme = ""
    if h and h.date() <= date.today():
        # « Répondre avant le aujourd'hui 23/12 » ne se dit pas (contrôle n° 38)
        lim_titre = lim_titre.replace(" avant le", " aujourd'hui")
        lim_txt = lim_txt.replace(" à ", " avant ", 1)
        # contrôle n° 29 : le site est généré le matin ; l'après-midi, l'avis de midi est clos. La page le dit.
        ferme = f' data-ferme="{int(h.timestamp() * 1000)}" data-heure="{h:%H}h{h:%M}"'
    ref, lieu = ao.get("_reperes") or (None, None)
    qui = re.sub(r"^Maire (?=de |du |d.)", "Mairie ", ao.get("_acheteur") or acheteur_avis(ao))
    lieu_txt = f"<div><dt>Lieu</dt><dd>{esc(sans_faute(lieu.replace('LIBOUNRE', 'LIBOURNE')))}</dd></div>" if lieu else ""
    # même regard : « 9 mois : tout en bas, on m'apprend que c'est tout le marché, pas la peinture »
    tous_lots = "<small>pour l'ensemble des lots</small>" if (ao.get("_combien") or 1) > 1 and not re.search(r"selon le lot|certains lots|pour les? lots? (?:\d|d')|pour vos lots", ao.get("_duree") or "") else ""
    # l'option en dernier : lues à la suite, « en option » puis « pour l'ensemble des lots » disaient que tous les lots sont en option
    duree = ao.get("_duree") or ""
    option = EN_OPTION if duree.endswith(EN_OPTION) else ""
    if option and (seuls := OPTION_LOTS_LUS.get(ao.get("idweb"))):
        miens = [re.search(r"(?i)\blot\s*(?:n\s*°\s*)?0*(\d{1,2})(?!\d)", etiquette_lot(l, ao)) for l in ao.get("lots_elec") or [] if not l.startswith("Marché entier")]
        if miens and all(miens) and not {int(m[1]) for m in miens} & seuls:
            option = ""
    duree_txt = f"<div><dt>Durée du marché</dt><dd>{duree.replace(EN_OPTION, '')}{tous_lots}{option}</dd></div>" if duree else ""
    lien, hote = ao.get("_dossier") or ("", "")
    ref_txt = (f'<p class="note">Référence de l\'acheteur : <strong>{esc(ref)}</strong>.' if ref else "")
    if hote and not lien:
        ref_txt = (ref_txt or '<p class="note">') + f" Le dossier se télécharge sur {esc(hote)} : " + (
            f"cherchez-y {'cette référence ou ' if ref else ''}le nom de l’acheteur.")
    elif ref and not lien:
        autre = DOSSIERS_AUTRE_NUMERO.get(ao.get("idweb"))
        ref_txt += f" Le dossier se télécharge sur {autre[0]}, sous le numéro {autre[1]}." if autre else REPETEES[0]
    ref_txt += "</p>" if ref_txt else ""
    # l'acheteur a publié une nouvelle version : le lien mène à la consultation, qui porte la dernière
    dossier = f'<a href="{esc(lien)}" target="_blank" rel="noopener nofollow">Dossier sur {esc(hote)} ↗</a>' if lien else ""
    rect = ""
    if ao.get("rectifie_le"):   # un rectificatif existe et ne donne pas de date lisible : on garde la date
        rect = (f'<span class="tag fort">Avis rectifié le {datetime.fromisoformat(ao["rectifie_le"][:10]):%d/%m/%Y} : '
                "vérifiez la date dans l'avis</span>")        # connue et on dit de la vérifier
    if ao.get("_dossier_modifie"):      # contrôle n° 61 (Chirongui) : « nous vous invitons à le télécharger de nouveau »
        le, avis_ = ao["_dossier_modifie"]
        rect += (f'<span class="tag fort">Dossier modifié par l\'acheteur le {datetime.fromisoformat(le[:10]):%d/%m/%Y} : téléchargez la '
                 f'dernière version. <a href="https://www.boamp.fr/pages/avis/?q=idweb%3A{esc(avis_)}" target="_blank" rel="noopener">'
                 "Lire la modification ↗</a></span>")
    if ao.get("_restreinte"):       # la visite ne concerne que les entreprises retenues
        rect += (f'<span class="tag fort">D\'abord une candidature : l\'acheteur retient {ao["_restreinte"]}, '
                 "qui remettront ensuite une offre"
                 # Toulon, lu le 29/12/2026 : « Une visite sera obligatoire dans le cadre de la phase offres pour chacun des lots »
                 + (". Une visite du site sera alors obligatoire" if ao.get("idweb") == "26-120060" else "") + "</span>")
    else:
        if not lim and ao.get("_candidatures"):     # avis européens sans date d'offre : 6 avis lus, tous en deux temps
            rect += ('<span class="tag fort">D\'abord une candidature : l\'acheteur invite ensuite les entreprises retenues '
                     "à remettre une offre</span>")
        visite = visite_txt(ao)
        if visite and ao.get("idweb") in VISITES_DISPENSE:
            visite += '<span class="tag">Vous connaissez déjà le site ? L\'avis accepte que vous le prouviez dans votre offre à la place de la visite</span>'
        rect += visite + attestation_visite_txt(ao, visite)
        if visite and ao.get("_visite") and ao.get("_case_non"):
            rect += '<span class="tag">Une case de l\'avis dit « non » pour la visite, son texte la dit obligatoire : suivez le texte</span>'
    paru = paru_recent(ao)
    if paru:
        rect = f'<span class="tag">Avis paru le {paru:%d/%m/%Y}</span>' + rect
    # Montreuil (93) affichée en Isère sans explication (regard extérieur, 26-112464) : l'avis place chaque lot dans six
    # départements. La fiche le dit ; au-delà de huit, le nombre suffit (la Région Auvergne-Rhône-Alpes, douze).
    zone = ao.get("_deps") or []
    if dep and venu_d_ailleurs(ao, dep):
        # deux regards extérieurs (24/12) prenaient la fiche pour une erreur, même avec la liste des départements
        siens = (ao.get("_lots_dep") or {}).get(dep, [])
        rect += (f'<span class="tag">Acheteur d\'un autre département ({esc(DEPS.get(ao["_dep_acheteur"], ao["_dep_acheteur"]))}). Son avis '
                 + (f"a {'un lot' if len(siens) == 1 else 'des lots'} pour celui-ci : "
                    + esc(", ".join(f"« {l} »" for l in siens[:3]) + (f" et {len(siens) - 3} autre{'s' if len(siens) > 4 else ''}" if len(siens) > 3 else ""))
                    if siens else f"cite {len(zone)} départements, dont celui-ci : demandez-lui où sont les travaux") + "</span>")
    elif len(zone) >= 2:
        noms_zone = [DEPS[d] for d in zone]
        rect += (f'<span class="tag">D\'après l\'avis, travaux dans {len(zone)} départements'
                 + (f" : {esc(', '.join(noms_zone[:-1]))} et {esc(noms_zone[-1])}" if len(zone) <= 8 else "") + "</span>")
    # Regard extérieur du 25/12 (couvreur, Isère) : rénovation d'école sans montant, « trop gros pour moi ». Le nombre de lots
    # dit la taille du chantier, et qu'on n'en prend qu'un. En dessous de 8, les chantiers sont de toutes tailles.
    # « dans cet avis » : 8 avis sur 36 ne reprennent pas tous les lots du marché (26-105760 : 9 sur 13).
    # Décines (26-122131) : huit lots écrits, « il n'est plus possible de candidater » aux six premiers
    if ao.get("_tous_lots"):
        rect += (f'<span class="tag fort">{ao["_combien"]} lots dans cet avis, qui parle d\'une offre pour « tous les lots » : '
                 "demandez à l'acheteur si vous pouvez répondre pour un seul</span>")
    elif (ao.get("_combien") or 1) >= 8 and ao.get("idweb") != "26-122131":
        # regard extérieur du 30/12 (Pessac, 26-98084) : « la visite est passée », puis « vous pouvez répondre » : « je lis non, puis oui »
        rect += (f'<span class="tag">{ao["_combien"]} lots dans cet avis'
                 + ("" if "est passée" in rect else " : vous pouvez répondre pour un seul") + "</span>")
    if limite := ao.get("_limite_lots"):
        rect += f'<span class="tag fort">{limite}</span>'
    if ao.get("_relance"):
        rect += RELANCE_TAG
    if part_absente:
        rect += '<span class="tag">L\'avis ne donne pas le montant de chaque lot</span>'
    rect += option_txt(ao)
    rect += exigences_txt(ao)
    ici = lots_du_dep(ao["lots_elec"], dep)
    lots = "".join(f'<span class="tag lot">{esc(courants(t))}{f" <b>{prix}</b>" if prix else ""}</span>' for t, prix in etiquettes_utiles({**ao, "lots_elec": ici}))
    en_plus = len(ici) < len(ao["lots_elec"]) or any(not l.startswith("Marché entier") for l in ici[3:])
    if en_plus and esc(AUTRES_LOTS) not in lots:
        lots += f'<span class="tag lot">{esc(AUTRES_LOTS)}</span>'
    # Mesuré le 27/12 : sur 309 pages de 417, le titre de la première fiche (« musée », « IUT ») ne nomme pas le métier, et le
    # lot n'arrivait qu'après la date et le montant. Six regards extérieurs ont cru la fiche hors sujet.
    travaux = f'<div class="travaux"><span class="dit">Vos travaux :</span> {lots}</div>\n' if lots else ""
    if lots == f'<span class="tag lot">{esc(AUTRES_LOTS)}</span>':       # les lots affichables répètent tous le titre
        travaux = ""
    else:
        lots = ""
    titre, cadre = titre_clair(objet_lisible(ao["objet"], TABLE_ACCENTS))
    # tous les lots du métier, pas les trois affichés ; sans étiquette de lot, le titre s'il nomme le lot (26-114611)
    siens = [l for l in ao["lots_elec"] if not l.startswith("Marché entier")] or [titre] * bool(re.search(r"(?i)\blot\b", titre))
    if ao.get("_metier") and siens and all(plusieurs_metiers(ao["_metier"], l) for l in siens):
        lots += (f'<span class="tag">{"Ces lots réunissent chacun" if len(siens) > 1 else "Ce lot réunit"} plusieurs métiers : '
                 "pensez au groupement ou à la sous-traitance</span>")
    if cadre or ao.get("idweb") in CADRES_LUS:
        lots += CADRE_TAG
    elif ao.get("_case_cadre") and ao.get("idweb") not in CADRES_ECARTES and ao["idweb"] not in _CADRES_DITS:
        _CADRES_DITS.add(ao["idweb"])
        print(f"  case accord-cadre à relire : {ao['idweb']} {titre[:90]}")
    # un avis rectifié change de numéro sans être nouveau : son repère porte aussi les numéros des avis qu'il remplace
    lies = ao.get("annonce_lie") or [] if ao.get("etat") == "RECTIFICATIF" else []
    ids = [ao.get("idweb") or "", *([lies] if isinstance(lies, str) else lies)]
    repere = "" if ao.get("etat") == "RECTIFICATIF" and len(ids) < 2 else f' data-id="{esc(" ".join(ids))}"'
    # Même regard (Saint-Denis-de-Pile, Saint-Macaire) : boamp.fr montre un rectificatif, la fiche n'en disait rien. 62 fiches sur 796,
    # dates déjà appliquées pour la plupart. Le lien mène à la correction elle-même.
    corr = max((r for r in RECTIFICATIFS if r.get("etat") == "RECTIFICATIF" and r["idweb"] not in rect
                and ao.get("idweb") in (r.get("annonce_lie") or [])), key=lambda r: (r.get("dateparution") or "", r["idweb"]), default=None)
    if corr and corr.get("dateparution"):
        dossier = (f'<a href="https://www.boamp.fr/pages/avis/?q=idweb%3A{esc(corr["idweb"])}" target="_blank" rel="noopener">'
                   f'Correction du {datetime.fromisoformat(corr["dateparution"][:10]):%d/%m} par l\'acheteur ↗</a>') + dossier
    return avec_sigles(f"""<li class="c"{repere}{ferme}{' data-paru' if paru else ''}><p class="quoi">{esc(typo(titre))}</p>
<p class="qui">{esc(qui + siege(ao, qui, lieu))}</p>
{travaux}<dl class="faits"><div><dt>{lim_titre}</dt><dd>{lim_txt}</dd></div>{montant_txt}{duree_txt}{lieu_txt}</dl>
<div class="tags">{lots}{rect}</div>{ref_txt}{ligne_contact(ao)}
<div class="actions"><a href="{esc(ao.get('url_avis', ''))}" target="_blank" rel="noopener">Voir l'avis officiel ↗</a>{dossier}</div>{AIDE_AWS if lien and hote == "marches-publics.info" else ""}</li>""")


def liste_deps(prefixe: str, comptes: dict, mot: str, acheteurs: dict = {}, autres: dict = {}) -> str:
    """Les départements d'un métier. Regard extérieur du 29/12 : « 8 contrats » pour deux acheteurs, et un département sans
    contrat était un cul-de-sac alors que des appels d'offres y sont ouverts : il est dans la liste, montré à la recherche."""
    def texte(d: str, n: int) -> str:
        k = acheteurs.get(d, n)
        return pluriel(n, mot) + (f" <i>chez {pluriel(k, 'acheteur')}</i>" if k < n else "")      # <i> : ne se coupe pas entre le nombre et le mot

    def vide(d: str) -> str:
        k = autres.get(d, 0)
        suite = "" if not k else f", {pluriel(k, 'contrat')} à renouveler" if mot == "marché" else ", " + pluriel(k, "appel d'offres", "appels d'offres")
        return f"aucun {mot}{suite}"

    items = "".join(
        f'<li class="vide" data-k="{esc(d.lower() + " " + sans_accent(DEPS[d]).lower())}" hidden><a href="{prefixe}-{d}.html">'
        f'<span><b>{d}</b>{esc(DEPS[d])}</span><em>{esc(vide(d))}</em></a></li>' if d not in comptes else
        f'<li data-k="{esc(d.lower() + " " + sans_accent(DEPS.get(d, "")).lower())}">'
        f'<a href="{prefixe}-{d}.html"><span><b>{d}</b>{esc(DEPS.get(d, "Département " + d))}</span>'
        f'<em>{texte(d, comptes[d])}</em></a></li>'
        for d in sorted(set(comptes) | set(DEPS), key=dep_tri))
    return ('<div class="outil"><label for="q" class="saut">Chercher un département</label>'
            '<input id="q" type="search" placeholder="Tapez un numéro ou un nom de département" '
            f'autocomplete="off"></div><p id="ville" class="aide" role="status" hidden></p><ul class="deps">{items}</ul>'
            '<p id="rien" class="aide" role="status" hidden>Rien trouvé à ce nom. Essayez votre code postal ou le numéro de votre département.</p>')


# Demandé par tous les regards extérieurs du 29/12/2026 : « qui est derrière, et pourquoi c'est gratuit ? »
QUI = ' <a href="a-propos.html#qui">Qui fait Lotavis, et pourquoi c’est gratuit</a>'


def confiance(source: str) -> str:
    """Une ligne sous le titre. Trois regards extérieurs (23 et 24/12) : gratuité, date et source n'étaient qu'en bas."""
    return f'<p class="note preuve">Gratuit, sans inscription. Mis à jour le {date.today():%d/%m/%Y}. Source : {source}.{QUI}</p>'


def resume_fin(items: list) -> str:
    """Quelques chiffres propres à la page : principaux acheteurs, montant médian, mois le plus chargé."""
    # regard extérieur du 23/12 (couvreur) : « rien pour vérifier le contrat ». Cherché le même jour : le site du
    # ministère (data.economie.gouv.fr) n'ouvre pas un contrat précis, et 8 contrats sur 20 n'y sont pas.
    verifier = ('<p class="sous">Montants, dates de signature et durées viennent des données publiques de la commande '
                "publique (data.gouv.fr), parfois corrigées d'après l'avis officiel. Nous ne connaissons pas de page officielle à ouvrir pour chaque contrat : pour vérifier, "
                "demandez à l'acheteur en citant la référence.</p>")
    if len(items) < MIN_INDEX:      # la phrase manquait sur 139 pages de peu de contrats (regard extérieur du 31/12, menuiserie, Maine-et-Loire)
        return verifier
    par_acheteur: dict = defaultdict(int)
    par_mois: dict = defaultdict(int)
    for c in items:
        par_acheteur[c.get("acheteur_lisible") or nom_acheteur(c["acheteur"])] += 1   # le même nom que sur la fiche
        d = datetime.fromisoformat(c["fin_estimee"])
        par_mois[(d.year, d.month)] += 1
    top = sorted(par_acheteur.items(), key=lambda x: (-x[1], x[0]))[:3]
    montants = sorted(c["montant"] for c in items)
    mediane = round(statistics.median(montants))
    (an, mo), n_mois = max(par_mois.items(), key=lambda x: (x[1], -x[0][0], -x[0][1]))
    acheteurs = ", ".join(f"{esc(a)} ({n})" for a, n in top)
    # « Mois le plus chargé (1 contrat) » ne dit rien quand chaque mois n'en a qu'un (contrôle n° 23)
    charge = f" Mois le plus chargé : {MOIS[mo - 1]} {an} ({pluriel(n_mois, 'contrat')})." if n_mois > 1 and len(par_mois) > 1 else ""
    return f'<p class="sous">Principaux acheteurs : {acheteurs}.{charge}</p>' + verifier


# Départements qui se touchent, une seule fois par paire (l'autre sens est déduit). L'outre-mer n'a pas de voisin.
_FRONTIERES = """01 38 39 69 71 73 74|02 08 51 59 60 77 80|03 18 23 42 58 63 71|04 05 06 26 83 84|05 26 38 73|06 83|07 26 30 38 42 43 48 84|
08 51 55|09 11 31 66|10 21 51 52 77 89|11 31 34 66 81|12 15 30 34 46 48 81 82|13 30 83 84|14 27 50 61 76|15 19 43 46 48 63|16 17 24 79 86 87|
17 24 33 79 85|18 23 36 41 45 58|19 23 24 46 63 87|21 39 52 58 70 71 89|22 29 35 56|23 36 63 87|24 33 46 47 87|25 39 70 90|26 38 84|
27 28 60 61 76 78 95|28 41 45 61 72 78 91|29 56|2A 2B|30 34 48 84|31 32 65 81 82|32 40 47 64 65 82|33 40 47|34 81|35 44 49 50 53 56|36 37 41 86 87|
37 41 49 72 86|38 42 69 73|39 70 71|40 47 64|41 45 72|42 43 63 69 71|43 48 63|44 49 56 85|45 58 77 89 91|46 47 82|47 82|49 53 72 79 85 86|50 53 61|
51 52 55 77|52 55 70 88|53 61 72|54 55 57 67 88|55 88|57 67|58 71 89|59 62 80|60 76 77 80 95|61 72|62 80|64 65|67 68 88|68 88 90|69 71|70 88 90|88 90|
73 74|75 92 93 94|76 80|77 89 91 93 94 95|78 91 92 95|79 85 86|81 82|83 84|86 87|91 92 94|92 93 94 95|93 94 95"""
VOISINS: dict = {}
for _ligne in _FRONTIERES.replace("\n", "").split("|"):
    _a, *_bs = _ligne.split()
    for _b in _bs:
        VOISINS.setdefault(_a, set()).add(_b)
        VOISINS.setdefault(_b, set()).add(_a)


def voisins(metier: str, dep: str, prefixe: str, data: dict, mot: str, mots: str) -> str:
    """Le même métier et la même liste dans les départements qui touchent celui-ci, les plus fournis d'abord. Demandé par
    deux regards extérieurs, puis par celui du 25/12 (Drôme : 1 avis, et l'Ardèche à côté trouvée par hasard)."""
    n = {d: len(data.get((metier, d), [])) for d in VOISINS.get(dep, ())}
    titre = "dans les départements voisins"
    if VOISINS.get(dep) and not any(n.values()) and not data.get((metier, dep)):
        # Regard extérieur du 31/12 (couvreur, Puy-de-Dôme) : page vide, voisins vides aussi, rien ne le disait. On va un département plus loin.
        n = {d: len(data.get((metier, d), [])) for v in VOISINS[dep] for d in VOISINS[v] if d != dep and d not in VOISINS[dep]}
        titre = "un peu plus loin (rien dans les départements voisins)"
    liens = [f'<li><a href="{prefixe}{metier}-{d}.html">{esc(dep_nom(d))} : {pluriel(n[d], mot, mots)}</a></li>'
             for d in sorted(n, key=lambda d: (-n[d], dep_tri(d))) if n[d]]
    return f'<h2>{COURT[metier]}, {titre}</h2><ul class="liens">{"".join(liens)}</ul>' if liens else ""


def autres(dep: str, fin: dict, ouv: dict, courant: str) -> str:
    """Maillage : même département, autres métiers et autre liste (seulement les pages qui ont des fiches)."""
    liens = []
    # le métier de la page d'abord (regard extérieur du 23/12 : ses 5 appels d'offres étaient en dernier)
    for m, nom in sorted(COURT.items(), key=lambda x: courant not in (f"fin-{x[0]}-{dep}.html", f"{x[0]}-{dep}.html")):
        for f, data, mot in ((f"fin-{m}-{dep}.html", fin, "contrats à renouveler"),
                             (f"{m}-{dep}.html", ouv, "appels d'offres ouverts")):
            n = len(data.get((m, dep), []))
            if f != courant and n:
                liens.append(f'<li><a href="{f}">{nom} : {mot}&nbsp;({n})</a></li>')
    return f"<h2>Aussi dans ce département</h2><ul class=\"liens\">{''.join(liens)}</ul>" if liens else ""


# ---------- données ----------

# Titres finis par « … » alors que la source les donne en entier (48 lus le 29/12/2026, 10 complets) : SIREN|référence
OBJETS_ENTIERS = {"272000027|242023CS612", "264403072|202301092301", "216902569|202316_L01", "216902569|202508_L2",
                  "216902569|202316_L0300", "216902569|202316_L0400", "244500468|2023M23164GR", "216204131|2023910523fx00",
                  "130012354|2023130018963500", "393448881|2023250000000001"}


def charger_fin() -> dict:
    src = Path(__file__).parent / "out" / "echeances.json"
    groups: dict = defaultdict(list)
    rows = json.loads(src.read_text()) if src.exists() else []
    if len(rows) < 200:
        # Source en panne ou fichier absent : on s'arrête, pour que le site d'hier reste en ligne
        # plutôt que de publier des pages vides.
        sys.exit(f"ARRÊT : {len(rows)} contrats dans {src}, moins de 200. Rien n'est généré.")
    if True:
        coupes = {r["objet"][-30:] for r in rows if len(r["objet"]) == 100 and not re.search(r"[.)!»…]\s*$", r["objet"])}
        table = apprendre([r["objet"] for r in rows] + [r["acheteur"] for r in rows]
                          + [r.get("ville") or "" for r in rows])
        # le dernier mot de chaque objet est laissé de côté : c'est lui qui peut être coupé
        MOTS_ENTIERS.update(m.lower() for r in rows for m in re.findall(r"[A-Za-zÀ-ÿ]+", objet_lisible(r["objet"], table))[:-1])
        for r in rows:
            if r["metier"] in COURT:
                # Une seule relecture, ici ; toutes les pages affichent ces deux champs.
                # Reims, 26/12/2026 : « d¿une installation […] l¿air double flux @RF7T402 » (1 contrat) : apostrophe perdue, code interne
                r["objet_lisible"] = objet_lisible(re.sub(r"\s+@[A-Z0-9]{5,}$", "", re.sub(r"(?<=[A-Za-z])¿(?=\w)", "'", r["objet"])),
                                                   table, decp=True)
                # Même fin qu'un objet coupé à 100 caractères : l'acheteur a ajouté son lot au début du texte
                # déjà coupé (« …RELATIF-SOCIETE NOUVELLE IMHOFF-LOT 11-AUX … ET D’AME », contrôle n° 26).
                if r["objet"][-30:] in coupes and not r["objet_lisible"].endswith("…"):
                    r["objet_lisible"] = r["objet_lisible"].rstrip(" ,;:-–/'’") + "…"
                if (r["acheteur_siret"] or "")[:9] + "|" + r["reference"] in OBJETS_ENTIERS:
                    r["objet_lisible"] = r["objet_lisible"].rstrip("… ").replace("mer et Pins", "Mer et Pins")
                r["objet_lisible"] = re.sub(r"\bsa (d['’]HLM)\b", r"SA \1", r["objet_lisible"])       # contrôle n° 78
                r["acheteur_lisible"] = ville_dans_nom(nom_acheteur(corriger(r["acheteur"], table)), r.get("ville"))
                for d in deps_contrat(r):
                    groups[(r["metier"], d)].append(r)
    for v in groups.values():
        # par mois de fin, puis du plus petit au plus grand montant : un 1 M€ ne passe plus devant les petits du même
        # mois (regard extérieur, 22/12 : « les petits marchés, ceux qui me concernent, sont en bas »)
        v.sort(key=lambda r: (r["fin_estimee"][:7], par_annee(r), r["fin_estimee"], r.get("reference") or ""))
    return groups


def _feuilles(o, chemin=""):
    if isinstance(o, dict):
        for k, v in o.items():
            yield from _feuilles(v, f"{chemin}/{k}")
    elif isinstance(o, list):
        for v in o:
            yield from _feuilles(v, chemin)
    elif o is not None:
        yield chemin, str(o)


def _dep_cp(cp: str) -> str | None:
    return dep_cp(cp)


_DEP_PAR_NOM = {sans_accent(n).lower().replace("-", " "): c for c, n in DEPS.items()}


def _texte(v) -> str:
    return str(v.get("#text", "")) if isinstance(v, dict) else str(v or "")


def _trouver(o, cle: str):
    """Toutes les valeurs rangées sous `cle`, à n'importe quelle profondeur."""
    if isinstance(o, dict):
        for k, v in o.items():
            if k == cle:
                yield v
            yield from _trouver(v, cle)
    elif isinstance(o, list):
        for v in o:
            yield from _trouver(v, cle)


def _cp_acheteur_eforms(d: dict, champ: str = "cbc:PostalZone") -> str | None:
    """Code postal de l'ACHETEUR dans un avis eForms. Un avis liste plusieurs organisations (plateforme de
    publication, tribunal de recours…) : la bonne est celle que désigne `cac:ContractingParty`."""
    # L'identifiant direct de la partie, pas celui de son prestataire (`cac:ServiceProviderParty` = la
    # plateforme de publication : contrôle n° 4, La Baule rangée en Isère).
    ids = set()
    for partie in _trouver(d, "cac:ContractingParty"):
        for p in (partie if isinstance(partie, list) else [partie]):
            direct = (p.get("cac:Party") or {}) if isinstance(p, dict) else {}
            for q in (direct if isinstance(direct, list) else [direct]):
                if isinstance(q, dict):
                    ids |= {_texte(i) for i in _trouver(q.get("cac:PartyIdentification"), "cbc:ID")}
    for societe in _trouver(d, "efac:Company"):
        for s in (societe if isinstance(societe, list) else [societe]):
            if isinstance(s, dict) and ids & {_texte(i) for i in _trouver(s.get("cac:PartyIdentification"), "cbc:ID")}:
                for cp in _trouver(s.get("cac:PostalAddress"), champ):
                    return _texte(cp)
    return None


_COMMUNES = None


def _commune(texte: str) -> str | None:
    """Département d'une commune écrite en toutes lettres. communes.json (geo.api.gouv.fr) ne garde que les
    noms sans ambiguïté : un seul département, ou une commune dix fois plus peuplée que ses homonymes."""
    global _COMMUNES
    if _COMMUNES is None:
        f = Path(__file__).parent / "communes.json"
        _COMMUNES = json.loads(f.read_text()) if f.exists() else {}
    nom = " ".join(re.sub(r"[^a-z0-9]+", " ", sans_accent(re.sub(r"(?i)\bcedex\b.*|\(.*", "", texte)).lower()).split())
    return _COMMUNES.get(nom) or _COMMUNES.get(re.sub(r"^(ville|commune|mairie) (de |d )?", "", nom))


# Un code postal dans un texte libre, mais pas un numéro de boîte postale : « BP 90422, 35704 Rennes » et
# « CS30401 » rangeaient des avis dans le Territoire de Belfort et le Gard (contrôle n° 10).
CP = re.compile(r"(?<!\d)(?<!BP)(?<!BP )(?<!B\.P\. )(?<!CS)(?<!CS )(?<!TSA )(?<!TSA)(?<!n°)(?<!n° )\d{5}(?!\d)", re.I)


def _lieu_objet(objet: str) -> set:
    """Départements cités en chiffres dans l'objet d'un avis : code postal, « (78) », « 33 - … »."""
    deps = {_dep_cp(c) for c in re.findall(r"\((\d{5})\)|(?<!\d)(\d{5})(?= (?!Euros?\b|EUR\b|HT\b|TTC\b|Luminaires?\b|Points?\b|Logements?\b|M2\b|KWH?\b)[A-ZÀ-Ý][\wÀ-ÿ-]{2,})", objet) for c in c if c}
    deps = {d for d in deps if d in DEPS}
    deps |= {c.upper() for c in re.findall(r"\((\d{2}|2[AB]|97\d)\)(?!\s*(?:mois|ans?|ann[ée]es?|lots?|sites?|jours)\b)",
                                           objet, re.I) if c.upper() in DEPS}
    m = re.match(r"\s*(\d{2}|2[AB]|97\d) - [A-ZÀ-Ý]", objet)          # « 33 - LA TESTE DE BUCH - Base aérienne… »
    # … un département connu, suivi d'un nom de lieu et non d'un nom de lot (« 03 - Électricité », revue n° 11)
    suite = sans_accent(objet[m.end() - 1:]).lower() if m else ""
    if m and not deps and m.group(1) in DEPS and not re.match(
            r"(lot|electri|plomb|chauff|peint|menuis|couvert|charpent|etanch|gros|vrd|serrur|carrel|platr|maconn|demol|"
            r"travaux|maintenance|entretien|fourniture|accord|marche)", suite):
        deps.add(m.group(1))
    # Pas de lecture des noms de communes dans l'objet : essayée le 21/12/2026, 10 avis sur 18 mal déplacés
    # (« Vals de Saintonge » → Ariège, « Grand Passage » → Vosges). Seuls les codes écrits comptent.
    deps.discard(None)
    deps.discard("20")
    return deps


NUTS: dict = {}
if (Path(__file__).parent / "nuts.json").exists():
    NUTS.update(json.loads((Path(__file__).parent / "nuts.json").read_text()))


def apprendre_nuts(aos: list) -> None:
    """Code NUTS de niveau 3 (« FRG01 ») → département. Chaque organisation d'un avis eForms donne son code
    postal ET son code NUTS : on apprend la correspondance là, et on la garde dans nuts.json."""
    f = Path(__file__).parent / "nuts.json"
    if not NUTS and f.exists():
        NUTS.update(json.loads(f.read_text()))
    votes: dict = defaultdict(lambda: defaultdict(int))
    for a in aos:
        d = a.get("donnees")
        try:
            d = json.loads(d) if isinstance(d, str) else (d or {})
        except ValueError:
            continue
        for adr in _trouver(d, "cac:PostalAddress"):
            for x in (adr if isinstance(adr, list) else [adr]):
                if not isinstance(x, dict):
                    continue
                code, dep = _texte(x.get("cbc:CountrySubentityCode")).strip(), _dep_cp(_texte(x.get("cbc:PostalZone")))
                if re.fullmatch(r"FR[A-Z0-9]{3}", code) and dep:
                    votes[code][dep] += 1
    for code, v in votes.items():
        dep, n = max(v.items(), key=lambda x: x[1])
        if n >= 2 and n / sum(v.values()) >= 0.8:
            NUTS[code] = dep
    f.write_text(json.dumps(NUTS, ensure_ascii=False, sort_keys=True, indent=0))


# Lieu lu dans l'avis quand la source ne donne que le siège de l'acheteur (contrôle n° 41 : 77 avis relus, 3 mal placés).
LIEUX_AVIS_LUS = {
    "26-111564": ["50", "14"],          # Manche et Calvados, écrit dans l'avis (contrôle n° 91)
    "26-123760": ["37", "41"],          # ministère des Armées, siège à Rennes : base de défense de Tours, « départements 37 et 41 »
    "26-116689": ["22"],                # Urssaf Bretagne, siège à Rennes : site de Plérin, « cotes d armor » (contrôle n° 83)
    "26-119851": ["78", "92"],          # SID Île-de-France : « Yvelines (78) et Hauts-de-Seine (92) » (contrôle n° 79)
    "26-123242": ["92", "93", "94"],    # Sipperec, siège à Paris : communes de la périphérie (Sceaux, Livry-Gargan, Orly…)
    # Région Auvergne-Rhône-Alpes, siège à Lyon : 13 lots « 1 - ALLIER » … « 13 - HAUTE SAVOIE », tous dans le seul Rhône
    "26-111095": ["01", "03", "07", "15", "26", "38", "42", "43", "63", "69", "73", "74"],
    "26-125397": ["30"],                # DRAC Occitanie, siège à Montpellier : Villeneuve-lez-Avignon, dans le Gard (contrôle n° 93)
    "26-120042": ["92"],                # AP-HP Nord, siège à Paris : hôpitaux Beaujon (Clichy) et Louis-Mourier (Colombes)
}


def _deps_du_lot(nom: str) -> set:
    """Départements d'un lot qui ne porte que leur nom : « Lot 04 : DROME/ARDECHE Nord » (26-116647, Région
    Auvergne-Rhône-Alpes, 12 départements rangés à Lyon). Un seul mot inconnu, et le lot ne dit rien."""
    m = re.match(r"(?i)lot\s*(?:n\s*°\s*)?\d+\s*[:–-]\s*(.+)$", nom.strip())
    if not m:
        return set()
    noms = [re.sub(r"\s+(?:nord|sud|est|ouest)$", "", sans_accent(x).lower().replace("-", " ").strip()) for x in m.group(1).split("/")]
    deps = {_DEP_PAR_NOM.get(x) for x in noms}
    return set() if None in deps else deps


def lieu_deps(ao: dict) -> tuple:
    """Départements où se font les travaux d'un avis BOAMP, et d'où vient l'information.

    `code_departement` du BOAMP est la zone de DIFFUSION de l'annonce, pas le lieu des travaux (contrôle
    qualité du 21/12/2026 : 54 % des fiches mal placées). On lit donc l'avis lui-même, dans cet ordre :
    1. le code postal du lieu d'exécution ; 2. le département nommé comme lieu d'exécution ;
    3. le code postal de l'acheteur. Sans aucun des trois, l'avis n'est rangé dans aucun département."""
    if ao.get("idweb") in LIEUX_AVIS_LUS:
        return LIEUX_AVIS_LUS[ao["idweb"]], "lieu"
    d = ao.get("donnees")
    try:
        d = json.loads(d) if isinstance(d, str) else (d or {})
    except ValueError:
        d = {}
    lieu, nomme, acheteur, ailleurs, partout = set(), set(), [], False, 0
    des_lots: set = set()
    cp_acheteur = _cp_acheteur_eforms(d)
    if cp_acheteur:
        acheteur.append(_dep_cp(cp_acheteur))
    for chemin, v in _feuilles(d):
        if re.search(r"RealizedLocation/cac:Address/cbc:PostalZone$|lieuExecutionLivraison/cp$"
                     r"|description/lieuExecution/cp$", chemin):
            lieu.add(_dep_cp(v))
        elif re.search(r"RealizedLocation/cac:Address/cbc:CountrySubentityCode(/#text)?$", chemin):
            nomme.add(NUTS.get(v.strip()))               # « FRG01 » → 44, appris sur les adresses des avis
            if re.fullmatch(r"FR[A-Z0-9]{3}", v.strip()) and v.strip() not in NUTS:
                ailleurs = True                          # un lieu précis est donné, mais on ne sait pas le lire
        elif re.search(r"RealizedLocation/cac:Address/cbc:Region$", chemin) and v.strip() == "anyw-cou":
            partout += 1        # « anyw-cou » : partout en France
        elif chemin.endswith("lieuExecutionLivraison"):  # texte libre d'un lot : « Gare de Corti 20250 CORTE »
            lieu.update(_dep_cp(c) for c in CP.findall(v))
        elif chemin.endswith("natureMarche/lieuExecution"):
            # Texte libre : « FRJ15 - Pyrénées-Orientales », « rue X, 40280 Saint-Pierre-du-Mont », « (59) Nord »
            cps = [_dep_cp(c) for c in CP.findall(v)]
            if any(cps):
                lieu.update(cps)
                continue
            entre = re.findall(r"\((\d{2}|2[AB]|97\d)\)", v)
            nom = sans_accent(v.split(" - ", 1)[-1].split(",")[0]).lower().replace("-", " ").strip()
            # un département (« Pyrénées-Orientales ») ou, à défaut, une commune au nom sans homonyme (« Mâcon »)
            nomme.update(entre or [_DEP_PAR_NOM.get(nom) or _commune(v)])
            # contrôle n° 37 : « Au Palais du Luxembourg … (Paris VIe) … et à Longpont-sur-Orge (91) » : le
            # département de l'acheteur est nommé lui aussi, les travaux sont aux deux endroits
            chez = _dep_cp(_texte(((d.get("FNSimple") or {}).get("organisme") or {}).get("cp")))
            if entre and chez in DEPS and re.search(rf"\(\s*{re.escape(sans_accent(DEPS[chez]).lower())}\b", sans_accent(v).lower()):
                nomme.add(chez)
        elif re.search(r"ProcurementProjectLot/cac:ProcurementProject/cbc:Name(/#text)?$|lots/lot/(?:intitule|description)$", chemin) \
                and _deps_du_lot(v):
            des_lots |= _deps_du_lot(v)
        elif re.search(r"ProcurementProjectLot/cac:ProcurementProject/cbc:Name(/#text)?$|lots/lot/intitule$", chemin) \
                and re.fullmatch(r"[A-ZÀ-Ý' -]{4,}", v.strip()) and _commune(v):
            # contrôle n° 37 : lot nommé « DOLE » (GHT Franche-Comté), code de lieu resté à Besançon : le lot dit la ville
            nomme.add(_commune(v))
        elif re.search(r"organisme/cp$|organisme/adr/cp$", chemin) or (
                not cp_acheteur and chemin.endswith("efac:Company/cac:PostalAddress/cbc:PostalZone")):
            acheteur.append(_dep_cp(v))
    acheteur = [a for a in acheteur if a]
    if des_lots != {"59"}:      # « Lot 1 : Nord » seul est un secteur, pas le département du Nord
        nomme |= des_lots
    # L'objet nomme parfois le lieu (« lycée La Bruyère à Versailles (78000) ») alors que le champ « lieu
    # d'exécution » répète l'adresse de l'acheteur (contrôle n° 7). Si le seul lieu lu est le département de
    # l'acheteur et que l'objet en cite un autre, l'objet l'emporte.
    lieu.discard(None)
    nomme.discard(None)
    # « Partout en France » sur au moins dix lots : un marché national découpé en régions (Adoma, 78 lots, rangé
    # au siège à Paris : contrôle n° 12). Pas un avis local mal rempli (« anyw » sur un seul lot, Pithiviers).
    if partout >= 10 and not lieu:
        ailleurs = True
    # Un département n'entretient que ses propres bâtiments (collèges, routes) : son nom l'emporte sur un lieu
    # contraire (contrôle n° 12 : Seine-et-Marne, collège de Brou-sur-Chantereine, avis disant « (75) Paris »).
    m = re.match(r"(?i)(?:d[ée]partement|conseil d[ée]partemental) (?:de la |de l'|de l’|du |des |de |d')?(.+?)(?:\s+[-–]\s|\s*\(|,|$)",
                 html.unescape(ao.get("nomacheteur") or ""))
    if m:
        propre = _DEP_PAR_NOM.get(sans_accent(m.group(1)).lower().replace("-", " ").strip())
        if propre:
            return [propre], "acheteur"
    cite = _lieu_objet(html.unescape(ao.get("objet") or ""))
    if cite and (lieu | nomme) <= set(acheteur[:1]) and cite != set(acheteur[:1]):
        # « au Palais du Luxembourg (Paris VIe) … et à Longpont-sur-Orge (91) » : l'objet nomme aussi le
        # département de l'acheteur, les travaux sont aux deux endroits
        chez_lui = acheteur[:1] and acheteur[0] in DEPS and re.search(
            rf"\b{re.escape(sans_accent(DEPS[acheteur[0]]).lower())}\b", sans_accent(html.unescape(ao.get("objet") or "")).lower())
        return sorted(cite | (set(acheteur[:1]) if chez_lui else set())), "objet"
    for trouve, source in ((lieu, "lieu"), (nomme, "lieu")):
        if trouve:
            return sorted(trouve), source
    if ailleurs:      # plutôt absent que rangé au siège de l'acheteur, qui peut être dans un autre département
        return [], "inconnu"
    return ([acheteur[0]], "acheteur") if acheteur else ([], "inconnu")


def _titre_avis(a: dict) -> str | None:
    """Quand l'objet d'un avis n'est qu'un code (« STDENIS_RENOV_RDC », « 26TX203 »), la description de l'avis
    dit le travail. Rend sa première phrase, ou None si l'objet se lit déjà."""
    objet = html.unescape(a.get("objet") or "")
    if re.search(r"[▪•\uf0a7\uf0b7]", objet):       # contrôle n° 44 (26-114629) : une liste à puces au lieu du titre officiel
        try:
            for chemin, v in _feuilles(json.loads(a["donnees"]) if isinstance(a.get("donnees"), str) else a.get("donnees") or {}):
                if chemin.endswith("ContractNotice/cac:ProcurementProject/cbc:Name/#text") and not re.search(r"[▪•_]", v):
                    return " ".join(html.unescape(v).split())
        except ValueError:
            return None
    if len(re.findall(r"[A-Za-zÀ-ÿ]{4,}", objet.replace("_", " "))) >= 3 and "_" not in objet:
        return None
    d = a.get("donnees")
    try:
        d = json.loads(d) if isinstance(d, str) else (d or {})
    except ValueError:
        return None
    for chemin, v in _feuilles(d):
        if chemin.endswith("natureMarche/description") or chemin.endswith("cac:ProcurementProject/cbc:Description") \
                or (chemin.endswith("initial/description/objet") and "_" not in v):
            v = " ".join(v.split())
            if len(re.findall(r"[A-Za-zÀ-ÿ]{4,}", v)) >= 3:
                phrase = re.split(r"(?<=[a-zà-ÿ)])\. ", v)[0]
                return phrase[:1].upper() + phrase[1:]
    return None


# Contrôle n° 66 : l'objet est coupé dans l'avis lui-même, l'intitulé entier n'y est nulle part.
OBJETS_COUPES = {
    # 31/12/2026 : titres réduits à un nom de quartier ou à un code (« GOURGAN », « DTEM2026-303AO_TX_ST_NICOLAS2CHU »), sur aucune page
    "26-123760": "Base de défense de Tours : travaux et entretien des bâtiments militaires d'Indre-et-Loire et de Loir-et-Cher, accord-cadre",
    "26-122657": "Réhabilitation de l'éclairage public de la zone d'activité Blanche Maison à Bailleul",
    "26-121936": "Construction de trois immeubles collectifs, quartier de Gourgan à Rodez",
    "26-120891": "Restructuration et reconstruction de l'EHPAD et de l'USLD Saint-Nicolas du CHU d'Angers, lots 5, 7, 8, 14 et 22",
    # Contrôle n° 88 : le titre n'était qu'une adresse (« 11 RUE DU PROLETARIAT-ANCIEN COUVENT DES TRINITAIRES »), l'objet est dans la description
    "26-125966": "Quai de transfert de Teghime : couverture métallique, alvéoles de stockage et génie civil pour le tri des déchets",
    "26-116184": "Consolidation structurelle de l'immeuble du 11 rue du Prolétariat, ancien couvent des Trinitaires",
    "26-121731": "Travaux d'entretien, de maintenance et de réparation des bâtiments de la CAF du Val-d'Oise, accords-cadres à bons de commande",
    # Contrôle n° 68 : titres corrigés par l'acheteur (rectificatifs 26-122736 et 26-118004)
    "26-121324": "Remplacement des installations de rafraîchissement de l'unité de neurochirurgie (rez-de-chaussée) de l'hôpital neurologique",
    "26-116393": "Marché Public Global de Performance pour la conception, la réalisation, la maintenance et l'exploitation d'une centrale photovoltaïque, "
                 "ainsi que la fourniture, l'installation et la maintenance d'une borne de recharge en libre accès pour véhicules électriques",
    "26-123185": "Adaptation aux fortes chaleurs - Fourniture et pose de stores extérieurs, volets roulants, films solaires et stores "
                              "intérieurs/rideaux pour les bâtiments relevant du patrimoine du département du Morbihan"}


def _objet_complet(a: dict) -> str | None:
    """Contrôle n° 26 : BOAMP coupe le champ `objet` vers 180 ou 200 caractères (« 8d rue de Ballen »), alors que
    l'intitulé entier est dans l'avis. Rend cet intitulé quand il commence par l'objet affiché et le prolonge."""
    objet = " ".join(html.unescape(a.get("objet") or "").split())
    if a.get("idweb") in OBJETS_COUPES:
        return OBJETS_COUPES[a["idweb"]]
    if len(objet) < 20:
        return None
    d = a.get("donnees")
    try:
        d = json.loads(d) if isinstance(d, str) else (d or {})
    except ValueError:
        return None
    debut = objet.rstrip(" .…").lower()[:len(objet) - 3]
    for chemin, v in _feuilles(d):
        if re.search(r"(/natureMarche/intitule|/initial/description/objet)$", chemin):
            v = " ".join(html.unescape(v).split())
            if len(v) > len(objet) + 3 and v.lower().startswith(debut):
                return v
    # Contrôle n° 37 (Nièvre, « CVC, plom ») : l'intitulé entier est aussi dans le titre eForms, et la suite d'un objet
    # coupé (150 caractères ou plus, sans point final) dans la description : on va alors jusqu'à la fin de la phrase.
    for chemin, v in _feuilles(d):
        v = " ".join(html.unescape(v).split())
        if not (len(v) > len(objet) + 3 and v.lower().startswith(debut)) or re.match(r"(?i)\W*lot\s*\d+$", v[len(objet):]):
            continue
        if re.search(r"Notice/cac:ProcurementProject/cbc:Name(/#text)?$", chemin):
            return v
        if len(objet) >= 150 and not re.search(r"[.…]$", objet) and re.search(
                r"(Notice/cac:ProcurementProject/cbc:Description(/#text)?|natureMarche/description"
                r"|caracteristiques/principales)$", chemin):
            fin = re.search(r"[.;:](?=\s|$)|\s-\s|\s+Lot\s*(?:n°\s*)?1\s*:", v[len(objet):])      # « (4 lots) Lot 1 : … » (26-119608)
            v = v[:len(objet) + fin.start()].rstrip() if fin else v
            return v[:v.rindex("(")].rstrip() if v.count("(") > v.count(")") else v
    return None


def _fuseau(r: dict) -> ZoneInfo:
    """Fuseau du département de l'avis : Paris, sauf si tous ses départements sont outre-mer."""
    deps = [str(x) for x in r.get("code_departement") or []]
    return ZoneInfo(FUSEAUX[deps[0]] if deps and all(x in FUSEAUX for x in deps) else "Europe/Paris")


def limites_ecrites(r: dict) -> list[datetime]:
    """Dates limites des offres écrites dans un avis eForms, triées, sans doublon (une par lot si elles diffèrent).
    Le décalage écrit par l'acheteur est ignoré : « 14:00+02:00 » en janvier veut dire 14h00, et boamp.fr affiche
    14h00 (vérifié le 23/12/2026 sur 26-121536, 26-114622 et 26-118125)."""
    try:
        d = json.loads(r["donnees"]) if isinstance(r.get("donnees"), str) else (r.get("donnees") or {})
    except ValueError:
        return []
    vus = set()
    for b in _blocs(d, "cac:TenderSubmissionDeadlinePeriod"):
        m = re.match(r"\d{4}-\d\d-\d\d", str(b.get("cbc:EndDate") or ""))
        h = re.match(r"\d\d:\d\d", str(b.get("cbc:EndTime") or ""))
        if m and h:
            try:
                vus.add(datetime.fromisoformat(f"{m[0]}T{h[0]}:00").replace(tzinfo=_fuseau(r)))
            except ValueError:
                pass
    return sorted(vus)


def heure_limite_paris(r: dict) -> str | None:
    """`datelimitereponse` en ISO, avec l'heure écrite par l'acheteur et le fuseau de son département.
    FNSimple et MAPA : l'API colle « +00:00 » à l'heure du texte ; on garde l'heure. eForms : l'API convertit tantôt
    bien, tantôt pas (39 avis sur 405 le 23/12 : 16h00 devenait 17h00) ; on relit l'heure dans le texte, si elle est
    du même jour à 14 h près (un rectificatif a pu changer la date depuis). Une date qui porte déjà un autre décalage
    reste telle quelle : appliquée deux fois, la fonction ne change plus rien."""
    lim = r.get("datelimitereponse")
    if not lim or len(lim) < 16 or not re.search(r"(Z|\+00:00)$", lim):
        return lim
    d = r.get("donnees")
    d = d if isinstance(d, str) else json.dumps(d or {})
    try:
        brut = datetime.fromisoformat(lim[:19])
    except ValueError:
        return lim
    if '"EFORMS"' in d:
        proches = [x for x in limites_ecrites(r) if abs((x.replace(tzinfo=None) - brut).total_seconds()) <= 14 * 3600]
        return proches[-1].isoformat() if proches else lim
    return brut.replace(tzinfo=_fuseau(r)).isoformat()


def _clos(a: dict, maintenant: datetime) -> bool:
    """Date limite passée, à l'heure près : un marché clos à midi n'est plus « ouvert » l'après-midi."""
    lim = a.get("datelimitereponse")
    if not lim:
        return False
    try:
        d = datetime.fromisoformat(lim.replace("Z", "+00:00"))
    except ValueError:
        return False
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)) <= maintenant


def date_candidatures(a: dict) -> date | None:
    """Date limite des candidatures, lue dans l'avis. Une seule fonction : elle écarte les avis clos et elle est
    affichée sur la fiche (contrôle n° 12 : 5 fiches disaient « voir l'avis » alors que la date était là)."""
    d = a.get("donnees")
    try:
        d = json.loads(d) if isinstance(d, str) else (d or {})
    except ValueError:
        return None
    dates = []
    for chemin, v in _feuilles(d):
        if re.search(r"ParticipationRequestReceptionPeriod/cbc:EndDate|(?i:candidat\w*/?date|datelimitecandid|receptioncandid)", chemin):
            m = re.match(r"\d{4}-\d\d-\d\d", v.strip())
            if m:
                try:
                    dates.append(date.fromisoformat(m.group(0)))
                except ValueError:
                    pass
    return max(dates) if dates else None


def heure_candidatures(a: dict) -> datetime | None:
    """Date et heure limites des candidatures, telles qu'écrites dans un avis eForms (même jour que
    `date_candidatures`, qui reste la référence). L'heure est celle du département de l'acheteur."""
    jour = date_candidatures(a)
    try:
        d = json.loads(a["donnees"]) if isinstance(a.get("donnees"), str) else (a.get("donnees") or {})
    except ValueError:
        return None
    for b in _blocs(d, "cac:ParticipationRequestReceptionPeriod"):
        h = re.match(r"\d\d:\d\d", str(b.get("cbc:EndTime") or ""))
        if jour and h and str(b.get("cbc:EndDate") or "")[:10] == str(jour) and h[0] not in ("00:00", "23:59"):
            return datetime.fromisoformat(f"{jour}T{h[0]}:00").replace(tzinfo=_fuseau(a))
    return None


def _candidatures_closes(a: dict, maintenant: datetime) -> bool:
    """Avis sans date limite d'offres (procédure restreinte) : c'est la date limite des candidatures qui ferme
    la porte. Passée, l'avis n'est plus ouvert pour un nouvel entrant (contrôle n° 10 : 2 avis clos affichés)."""
    if a.get("datelimitereponse"):
        return False
    h = heure_candidatures(a) if "_heure_candidatures" not in a else a["_heure_candidatures"]
    if h:
        return h <= maintenant
    c = a.get("_candidatures", date_candidatures(a))
    return c is not None and c < maintenant.date()


def _rectificatifs() -> list:
    f = Path(__file__).parent / "out" / "rectificatifs.json"
    return json.loads(f.read_text()) if f.exists() else []


RECTIFICATIFS = _rectificatifs()


_NOMS_MOIS = {"janv": 1, "fevr": 2, "mars": 3, "avri": 4, "mai": 5, "juin": 6, "juil": 7, "aout": 8, "sept": 9, "octo": 10,
              "nove": 11, "dece": 12}
_JOUR_SEMAINE = r"(?:(?:lundi|mardi|mercredi|jeudi|vendredi|samedi)s?\s+)?"
_DATES_VISITE = re.compile(
    r"(?<![\d/])(?P<jn>\d{1,2})/(?P<mn>\d{1,2})/(?P<an>\d{4}|\d{2})(?!\d)|"
    r"(?:\ble |\bles |\bet |di )(?P<jc>\d{1,2})/(?P<mc>\d{1,2})(?![\d/])|"        # « PSE 1/2 » n'est pas une date
    # « à 10h30 et le mardi 19 janvier » (26-122535) : 30 sont des minutes, pas un jour
    r"(?<!\d)(?<!\dh)(?<!\dh )(?<!\d h )(?<!\d:)(?P<js>\d{1,2}(?:er)?(?:\s*(?:,|/|et/ou|et|ou|et/ ou)\s*(?:le\s+)?" + _JOUR_SEMAINE + r"\d{1,2}(?:er)?)*)\s+"
    r"(?P<ml>janvier|fevrier|mars|avril|mai|juin|juillet|aout|septembre|octobre|novembre|decembre)\b(?:\s+(?P<al>\d{4}))?")
# ce qui suit une phrase sur la visite et date autre chose
_FIN_VISITE = re.compile(r"question|demarrage|debut des travaux|periode de preparation|remise des offres|reception des offres|"
                         r"validite|notification|(?:remise|reception|depot)s? des (?:plis|offres|candidatures)|date limite de|"
                         r"date limite des (?:offres|plis)|prend(?:ra)? effet|debut du (?:contrat|marche)|renseignements complementaires|demandes avant|duree du|delai d")


_LOT_SUIVANT = re.compile(r"\s*(?:«[^»]{0,80}»)?\s*(?:,|et|&)?\s*n\s*°\s*((?:\d{1,2}(?!\d|h|/)(?:\s*(?:,|-|et|a|&)\s*)*)+)")


def _numeros_lots(t: str) -> set:
    """Numéros écrits après « lot(s) » : « lots 1 à 6, 12 à 13 et 16 », « lots 01 -02 et 04 », « Lot 2 GROS OEUVRE Lot 3 »."""
    out = set()
    for m in re.finditer(r"\blots?(?: suivants?)?(?: \(?s\)?)?\s*:?\s*(?:n\s*°?\s*s?\s*)?((?:\d{1,2}(?!\d|h|/)(?:\s*(?:,|-|et|a|&)\s*)*)+)", t):
        s_ = m.group(1)
        # Contrôle n° 85 : « lots n°01, 02, n°03 n°04 » (Carmaux) et « lots n°04 « Gros-oeuvre » et n°05 » (Blaye) s'arrêtaient au
        # premier « n° » répété, et le couvreur lisait que la visite ne le concernait pas
        fin = m.end()
        while r := _LOT_SUIVANT.match(t, fin):
            s_, fin = f"{s_}, {r.group(1)}", r.end()
        if re.match(r"\s*[a-z]", t[fin:]) and re.search(r":\s*\d{1,2}\s*-\s*$", t[m.start():fin]):      # « lots : 1- GROS-OEUVRE 13- AMENAGEMENTS » (Bernay)
            s_ += ", " + ", ".join(re.findall(r"(?<![\d/-])(\d{1,2})\s*-\s*[a-z]{3}", re.split(r"[.;]", t[fin:fin + 250])[0]))
        for x, y in re.findall(r"(\d{1,2})\s*a\s*(\d{1,2})", s_):
            out |= set(range(int(x), int(y) + 1))
        out |= {int(x) for x in re.findall(r"\d{1,2}", s_)}
    return out


def _lots_visite(texte: str, oblige: list) -> list | None:
    """Lots dont la visite est obligatoire, ou None si l'avis ne les dit pas clairement (« sauf le lot 7 »)."""
    out = set()
    for m in oblige:
        debut = texte[max(0, m.start() - 70):m.start()]
        avant = re.search(r"\blots?\s*(?:n\s*°?s?\s*)?\d[\d\s,°a-et-]*:?\s*(?:la\s*|(?:devront|devra|doivent|doit)\s*)?$", debut)
        suite = texte[m.start():m.end() + 330]
        if re.search(r"\bsauf\b|exception", suite[:len(m.group(0)) + 90]):
            return None
        suite = re.split(r"facultati|autres lots|conseille|recommande|\bvisites? (?:les?|ont|auront|se)\b|attestation|"
                         r"revetements? de sols? souples?|deux creneaux|\|", suite)[0]
        suite = avant.group(0) if avant else suite
        # SDEE de la Lozère (26-124693) : « pas requise pour les lots 1, 3, 4, 5 et 6 […] obligatoire pour les lots 2 et 7 »
        suite = re.sub(r"\b(?:pas|non) (?:requise|necessaire|obligatoire|exigee) pour les? lots?\s*(?:n\s*°?s?\s*)?\d[\d\s,aet-]*", " ", suite)
        # « lots 1-5 » : deux numéros ou une plage ? On ne tranche pas.
        if any(int(y) != int(x) + 1 for x, y in re.findall(
                r"\blots?\s*(?:n\s*°?\s*s?\s*)?(\d{1,2})\s*-\s*(\d{1,2})(?!\d|\s*-)", suite)):
            return None
        out |= _numeros_lots(suite)
    return sorted(out) or None


class TousSauf(list):
    """Lots à visite obligatoire quand l'avis dit « tous sauf le lot N » ; une simple liste de lots ne le dit pas."""
    dispense = 0


def case_visite(d: dict) -> str | None:
    """Phrase « visite obligatoire : … » tirée de la case officielle des avis FNSimple (`informComplementaire.oui`), ou None.
    Contrôle n° 53 (Crous de Nice, 26-120578) : la case disait oui, le détail donnait la seule date sans le mot
    « obligatoire », et la fiche n'en disait rien. Sur 226 avis ouverts à la case « oui », 109 étaient dans ce cas.
    « doute » si le texte dit la visite facultative ou conseillée (7 avis) ; rien si elle est réservée à une phase."""
    try:
        oui = d["FNSimple"]["initial"]["informComplementaire"]["oui"]
    except (KeyError, TypeError):
        return None
    detail = _texte(oui.get("visiteDetail")) if isinstance(oui, dict) else ""
    tout = " ".join(html.unescape(html.unescape(str(v))) for _, v in _feuilles(d["FNSimple"]["initial"]["informComplementaire"]))
    plat = lambda x: " ".join(sans_accent(re.sub(r"<[^>]+>", " ", x)).lower().replace("’", "'").split())
    if "en phase offre" in plat(tout):
        return None
    if re.search(r"visite[^.|]{0,120}?(?:facultati|conseill|recom|recopmm|preconis|non obligatoire|pas obligatoire)", plat(tout)):
        return "doute"
    t = plat(html.unescape(html.unescape(detail))).replace("|", " ")
    # ni « sauf les 22 et 24 décembre », ni « fermé du 19/12 au 03/01 » ne sont des dates de visite
    t = re.sub(r"\bsauf (?:le|les|du)\b[^.;:]*|\bferme[es]*\b[^.;:]*|\bpendant les (?:conges|vacances)\b[^.;:]*", " ", t)
    lots = re.search(r"\b(?:seule?s?|ne concerne que|concerne uniquement) (les? lots? (?:n ?° ?)?\d[\d\s,&et]*)", t)
    return f"visite obligatoire{' pour ' + lots.group(1).strip() if lots else ''} : {t}"


def case_visite_non(a: dict) -> bool:
    """La case officielle de la visite dit « non » (avis FNSimple). Contrôle n° 57 : un texte qui la contredit est signalé."""
    try:
        d = json.loads(a["donnees"]) if isinstance(a.get("donnees"), str) else (a.get("donnees") or {})
        return "non" in d["FNSimple"]["initial"]["informComplementaire"]
    except (KeyError, TypeError, ValueError):
        return False


def visite_avis(a: dict, oblige_ailleurs: bool = False) -> tuple | None:
    """(pour certains lots seulement ?, dernière date de visite écrite ou None) si l'avis impose une visite du site, sinon
    None. Contrôle n° 39 (crèche d'Auxerre) : visite obligatoire les 14 et 15/12, passée, et la fiche n'en disait rien. Un
    avis sur trois impose une visite ; une offre sans attestation est rejetée."""
    try:
        d = json.loads(a["donnees"]) if isinstance(a.get("donnees"), str) else (a.get("donnees") or {})
        parution = date.fromisoformat((a.get("dateparution") or "")[:10])
    except ValueError:
        return None
    blocs = []
    for _, v in _feuilles(d):
        t = html.unescape(html.unescape(str(v)))
        if re.search(r"(?i)visit|cr[ée]neau", t):
            t = " ".join(sans_accent(re.sub(r"<[^>]+>", " ", _texte_visite(t))).lower().replace("’", "'").split())
            if t not in blocs:
                blocs.append(t)
    case = case_visite(d)
    if case and case != "doute":
        blocs.insert(0, case)
    elif case:      # contrôle n° 75 (Hermeray, 26-117071) : la case ne porte que des dates, sans le mot « visite »
        detail = d["FNSimple"]["initial"]["informComplementaire"]["oui"]
        detail = _texte(detail.get("visiteDetail")) if isinstance(detail, dict) else ""
        detail = " ".join(sans_accent(_texte_visite(html.unescape(html.unescape(detail)))).lower().replace("|", " ").split())
        if detail and "visit" not in detail:
            blocs.insert(0, f"visite : {detail}")
    # « le lycée sera fermé du 19/12/2026 au 03/01/2027 » (26-121330) : pas une date de visite
    texte = re.sub(r"\b(?:sera|est|seront|sont) fermee?s?\b[^.|]*", " ", " | ".join(blocs))
    oblige = [m for m in re.finditer(
        r"visites?\b[^.|]{0,110}?\bobligatoires?\b|\bobligatoires?\b[^.|]{0,40}?\bvisites?\b|"
        r"\b(?:obligatoirement|imperativement|obligation de)\b[^.|]{0,90}?\bvisite[rs]?\b|"
        r"visites?\b[^.|]{0,60}?\bdoit etre effectuee|n'a pas effectue cette visite[^.|]{0,20}sera (?:declaree|rejetee|eliminee)|"
        r"visites?\b[^|]{0,170}?\b(?:elle est )?obligatoire pour les? lots?|"
        r"(?:attestation|certificat) de visite\b[^.|]{0,90}?(?:obligatoirement|a peine de rejet|irreguliere|eliminatoire)|"
        r"sans attestation de visite|absence d'attestation de visite", texte)
        if not re.search(r"\bnon obligatoire|(?:pas|aucun) (?:de |un )?(?:caractere )?obligatoire|facultative|conseillee|"
                         r"inscription[^.]{0,30}obligatoire|reservation obligatoire|equipements?\b|recommandee(?! mais non)",
                         m.group(0)) or re.search(r"mais (?:elle )?est obligatoire", m.group(0))]
    # contrôle n° 82 (Billy, 26-116060) : « Pas de visite obligatoire », le refus est écrit avant le mot « visite »
    oblige = [m for m in oblige if not re.search(r"\b(?:pas|aucune?) (?:de )?$", texte[max(0, m.start() - 12):m.start()])]
    # Contrôle n° 43 : 9 avis imposaient la visite avec d'autres mots. Les 114 avis affichés qui parlent de visite sans
    # étiquette ont été parcourus. Une attestation à joindre ne compte que si l'avis ne dit pas la visite conseillée.
    oblige += [m for m in re.finditer(
        r"\b(?:devra|devront|doit|doivent|tenus? d[e'])[^.|]{0,50}?\b(?:effectuer|participer a|realiser|proceder a|faire) "
        r"(?:une|la) visite\b|obligatoirement s'etre rendue?s? sur|\bdevr(?:a|ont) se rendre sur (?:place|(?:le )?site) pour visiter|"
        r"\bvisite\b[^.|]{0,40}?\best imposee|mais (?:elle )?est obligatoire pour (?:tous )?les autres lots", texte)
        if not any(m.start() < o.end() and o.start() < m.end() for o in oblige)
        # « devront prendre rendez-vous pour effectuer la visite », « n'est pas tenu de », « aucune visite n'est imposée »
        and not re.search(r"\b(?:pour (?:effectuer|participer|realiser|proceder|faire)|prendre|contacter|souhait\w*|desir\w*|s'ils?|si|pas|n'est)\b", m.group(0))
        and not re.search(r"(?:\baucune|\bpas|\bsouhait\w*[^.|]{0,40}|\bdesir\w*[^.|]{0,40}) $", texte[max(0, m.start() - 60):m.start()])]
    if not oblige and not re.search(r"facultati|conseill|recom+and|recopmm|preconis|souhait|pas obligatoire", texte):
        oblige = list(re.finditer(
            r"(?:les candidats devront completer le certificat|attestation|certificat) de visite\b"
            r"(?:[^|]{0,60}?\bdevra etre jointe?\b|[^|]{0,60}?\ba joindre a l'offre| dument datee|(?<=completer le certificat de visite))", texte))
    trouble = not oblige and case == "doute"
    if not oblige and not oblige_ailleurs and not trouble:
        return None
    lots = any(re.match(r"[^.|]{0,130}?\b(?:pour|sauf)\b[^.|]{0,20}?\blots?\b(?! concern)", texte[m.end():m.end() + 170])
               and not re.match(r"[^.|]{0,130}?pour (?:tous les|les differents|chaque|chacun des|l'ensemble des) lots?", texte[m.end():m.end() + 170])
               or re.search(r"obligatoire pour les? lots?$|mais (?:elle )?est obligatoire", m.group(0))
               or re.search(r"\blots?\s*(?:n\s*°?s?\s*)?\d[\d\s,°net-]*:?\s*(?:la\s*|(?:devront|devra|doivent|doit)\s*)?$", texte[max(0, m.start() - 70):m.start()])
               for m in oblige)
    quels = _lots_visite(texte, oblige) if lots else None
    # « non obligatoire pour le lot 8, mais obligatoire pour tous les autres » (Limoges, 26-122547) : tous sauf le 8
    sauf = re.search(r"(?:non|pas) obligatoire pour le lot (\d{1,2})\b[^.|]*mais (?:elle )?est obligatoire pour (?:tous )?les autres lots", texte)
    # contrôle n° 44 (Douai, 26-118459) : « obligatoire sauf pour le lot 7 » ne disait pas au menuisier qu'il est concerné
    sauf = sauf or re.search(r"\bvisite\b(?:(?!\bnon\b|\bpas\b|n\'est)[^.|]){0,40}\bobligatoire,? (?:sauf|excepte|a l'exception) (?:pour |du )?(?:le )?lot (?:n ?° ?)?(\d{1,2})\b"
                             r"(?! ?(?:,|et|a|/|-) ?(?:le |lot )?\d)(?![^.|]{0,60}\blots? (?:n ?° ?)?\d)", texte)
    if sauf:        # nombre de lots inconnu : « certains lots », jamais le lot dispensé
        quels = TousSauf(n for n in range(1, nb_lots(a) + 1) if n != int(sauf.group(1))) if nb_lots(a) > 1 else None
        if quels:
            quels.dispense = int(sauf.group(1))
    dates = []
    # « visites impossibles du 18 décembre au 4 janvier » (Chalon-sur-Saône) : ce ne sont pas des dates de visite
    texte = re.sub(r"\bvisites?\b[^.|]{0,40}?\b(?:impossibles?|ne seront pas (?:realisees|possibles))\b[^.|]*", " ", texte)
    for m in re.finditer(r"\bvisites?\b|\bcreneaux?\b|\bsessions?\b", texte):
        f = texte[m.end():m.end() + 330]
        fin = _FIN_VISITE.search(f)
        for x in _DATES_VISITE.finditer(f[:fin.start()] if fin else f):
            # « les visites auront lieu à compter du 26 novembre » (Sénat, 26-114145) : un début, pas une dernière date
            if re.search(r"\b(?:a compter|a partir) du (?:lundi |mardi |mercredi |jeudi |vendredi )?$", f[:x.start()]):
                dates.append(None)
                continue
            num = x["mn"] or x["mc"]
            mois = int(num) if num else _NOMS_MOIS[x["ml"][:4]]
            an = x["an"] or x["al"]
            for j in ([x["jn"] or x["jc"]] if num else re.findall(r"\d+", x["js"])):
                try:
                    if an:
                        j_ = date(int(an) + (2000 if len(an) == 2 else 0), mois, int(j))
                    else:
                        j_ = date(parution.year, mois, int(j))
                        j_ = j_ if j_ >= parution - timedelta(days=30) else date(parution.year + 1, mois, int(j))
                except ValueError:
                    continue
                if parution - timedelta(days=45) <= j_ <= parution + timedelta(days=200):     # « 12/11/2029 », « 6 janvier 2026 » : fautes
                    dates.append(j_)
                else:
                    dates.append(None)
    dates = [x for x in dates if not x or str(x) != (a.get("datelimitereponse") or "")[:10]]   # la date limite n'est pas une visite
    # une date illisible ou fautive : on ne dit pas « passée » sur la foi des autres
    fin = None if None in dates or not dates else max(dates)
    if trouble:         # contrôle n° 67 (Morlaix, 26-124071) : deux créneaux écrits dans l'avis, et la fiche les taisait
        return "doute", fin
    return lots and (quels or True), fin


# Visite obligatoire dont le jour change selon le lot, lue dans l'avis : (avis, métier) -> (jour, heure). CHU de Clermont-Ferrand.
VISITES_LUES = {# Teghime : sur rendez-vous, « au moins 48h00 avant la date limite », qui est le 28/01/2027 à 13h00 ; lu le 31/12/2026
                ("26-125966", "couverture"): (date(2027, 1, 26), " à 13h00"),
                ("26-116335", "electricite"): (date(2027, 1, 8), " inclus"),        # Antibes : « jusqu'au vendredi 08 janvier 2027 inclus » (n° 76)
                ("26-116184", "couverture"): (date(2026, 10, 7), " à 09h00"),       # Tarascon, contrôle n° 86
                ("26-118158", "cvc"): (date(2027, 1, 7), " à 10h00"), ("26-118158", "electricite"): (date(2027, 1, 5), " à 10h00"),
                ("26-118158", "menuiserie"): (date(2027, 1, 8), " à 10h00"), ("26-118158", "peinture"): (date(2027, 1, 8), " à 10h00")}
# Besançon (contrôle n° 87) : six vendredis, du 08/01 au 19/02, à 9h30 ; obligatoire pour les lots 02b, 03a, 03b, 10, 11 et 12
VISITES_LUES |= {("26-116967", m): (date(2027, 2, 19), " à 09h30, à condition de prévenir l'acheteur avant") for m in ("couverture", "cvc", "electricite", "menuiserie")}
# Lots du métier concernés, écrits comme dans l'avis, quand la fiche mêle un lot à visite obligatoire et un lot à visite facultative
VISITES_LOTS_METIER = {("26-116967", "menuiserie"): ["03a (façade courbe)", "03b (mur rideau)"]}
# Visite facultative pour ce métier alors qu'elle est obligatoire pour d'autres : (mot, dernière date, heure)
VISITES_LIBRES_LUES = {("26-116967", "peinture"): ("conseillée, pas obligatoire", date(2027, 2, 19), " à 09h30, à condition de prévenir l'acheteur avant")}


# Visite obligatoire certains jours de la semaine, sans date : la phrase de l'avis (contrôle n° 86, Toulouse)
VISITES_JOURS = {"26-120985": "le mardi ou le jeudi, de 10h à 12h et de 14h à 16h"}


# Lots concernés par la visite obligatoire, quand l'avis le dit loin du mot « visite ». Flers (contrôle n° 74) : lot 1 seulement.
VISITE_LOTS_LUS = {"26-122627": [1],
                   "26-119061": [1],         # Shom, Brest : « pour le lot 1 …, la visite est obligatoire […] pour les autres lots, facultative » (n° 87)
                   "26-119741": [2, 3]}      # « seuls les candidats répondant aux lots 2 et 3 » (contrôle n° 76)


def visite_au_statut_trouble(a: dict) -> bool:
    """L'avis parle d'obligation, de conseil ou d'accès libre près du mot visite, sans que `visite_avis` ni `visite_libre` l'aient
    compris : la fiche ne doit pas dire « l'avis ne dit pas si elle est obligatoire »."""
    t = " ".join(sans_accent(texte_avis(a)).lower().split())
    return any(re.search(r"obligat|imperati|impos|exige|irreguli|rejet|elimin|facultati|conseill|recomm?and|libre acces|par eux.memes|\baucune visite|"
                         r"pas (?:de |prevu de )visite", t[max(0, m.start() - 120):m.end() + 200])
               for m in re.finditer(r"\bvisites?\b", t))


def visite_mauvaise_annee(a: dict) -> date | None:
    """Dernière date de visite écrite avec l'année d'avant : passée de presque un an à la parution, mais juste à un an près, avant
    la date limite. None s'il n'y en a pas."""
    try:
        parution, limite = (date.fromisoformat((a.get(c) or "")[:10]) for c in ("dateparution", "datelimitereponse"))
    except ValueError:
        return None
    t = " ".join(sans_accent(_texte_visite(texte_avis(a))).lower().split())
    vues = set()
    for m in re.finditer(r"\bvisites?\b", t):
        for x in re.finditer(r"(?<![\d/])(\d{1,2})(?:/(\d{1,2})/| (" + "|".join(_MOIS_SIMPLES) + r") )(20\d\d)(?!\d)", t[m.end():m.end() + 230]):
            try:
                j = date(int(x[4]), int(x[2]) if x[2] else _MOIS_SIMPLES.index(x[3]) + 1, int(x[1]))
                if parution <= j.replace(year=j.year + 1) < limite:
                    vues.add(j)
            except ValueError:
                continue
    return max(vues) if vues else None


def visite_libre(a: dict) -> tuple | None:
    """(« conseillée, pas obligatoire » ou « possible, pas obligatoire », dernière date écrite ou None) quand l'avis propose
    une visite sans l'imposer à aucun lot. Regard extérieur du 26/12 (plombière, CHU de Nice, 26-123842) : « j'ai déjà perdu
    deux fois : la visite, j'aurais voulu la voir ». 69 avis affichés parlaient d'une visite que la fiche taisait."""
    if visite_avis(a):
        return None
    t = " ".join(sans_accent(re.sub(r"<[^>]+>", " ", texte_avis(a))).lower().replace("’", "'").split())
    # imposée à certains lots, ou plus tard : ni « conseillée », ni « pas obligatoire »
    if re.search(r"\bvisite\b[^|]{0,120}(?:libre acces|par eux.memes)|par eux.memes une visite", t):     # rien à organiser
        return None
    if re.search(r"visites?\b[^.|]{0,80}?(?<!non )(?<!pas )\b(?:sera|est|sont) obligatoires?\b|(?<!pas de )\bvisites? obligatoires?\b|\bobligatoire pour les? lots?\b", t):
        return None
    autour = [t[max(0, m.start() - 70):m.end() + 130] for m in re.finditer(r"\bvisites? ?(?!de chantier|preventive|annuelle|periodique)", t)]
    conseil = r"conseill|recommand|preconis|\brecom"
    if any(re.search(rf"(?:{conseil})\w*[^.|]{{0,60}}\bvisites?\b|\bvisites?\b[^.|]{{0,110}}(?:{conseil})", z) for z in autour):
        mot = "conseillée, pas obligatoire"
        # contrôle n° 93 (Saint-Omer, 26-114743) : « préconisée pour le lot 5 », et l'électricien du lot 2 la lisait pour lui
        if seul := re.search(rf"\bvisites?\b[^.|]{{0,60}}(?:{conseil})\w* pour le lot (\d{{1,2}})\b(?! ?(?:,|et|a) ?\d)", t):
            mot = f"conseillée pour le lot {seul[1]} seulement"
    elif any(re.search(r"\bvisites?\b[^.|]{0,60}(?:facultati|(?:non|pas) obligatoire)|facultati\w*[^.|]{0,40}\bvisites?\b", z) for z in autour):
        mot = "possible, pas obligatoire"
    else:
        return None
    lue = visite_avis(a, oblige_ailleurs=True)
    return mot, lue and lue[1]


def ou_visiter(a: dict) -> str | None:
    """Où l'artisan trouve la visite quand aucune date n'est lisible. Regard extérieur du 25/12 (couvreur, Rhône) : « si je
    rate la visite je suis dehors, et on ne me dit pas où regarder ». « contact » : un téléphone ou un e-mail suit le mot
    visite ; « plateforme » : la visite se demande par la messagerie du site de l'acheteur ; « dossier » : l'avis ne donne ni date, ni jour, ni contact. None : on ne tranche pas."""
    # « article 6.2 du règlement » n'est pas une date
    t = re.sub(r"\b(?:art(?:icles?|\.)?|points?|§) ?(?:n° ?)?(?:[ivx]+\.)?\d+(?:[.\-]\d+)*", "article",
               sans_accent(texte_avis(a)).lower())
    t = re.sub(r"\s+", " ", re.sub(r"\bpse ?(?:n° ?)?\d/\d", "pse", t))        # « Pse 1/1 » n'est pas une date (26-122627)
    # « visiteDetail » est la case officielle de la visite : une fois sur trois, elle est la seule à en parler
    zones = [t[max(0, m.start() - 120):m.end() + 300]
             for m in re.finditer(r"\bvisites?(?:detail)?\b|\bvisiter\b", t)]
    if not zones:       # la case dit oui et rien d'autre (contrôle n° 86, Royan, 26-116930) : l'avis ne donne pas de date
        try:
            return "dossier" if case_visite(json.loads(a["donnees"]) if isinstance(a.get("donnees"), str) else a.get("donnees") or {}) else None
        except ValueError:
            return None
    contact = (r"(?:(?:\+33 ?\(?0?\)? ?|\b0)[1-9](?:[ .\-]?\d\d){4}\b|[\w.\-]+ ?@[\w\-]+\.\w+|"
               r"\b0\d{3}[ .]\d\d[ .]\d\d[ .]\d\d\b)")
    if any(re.search(r"\bvisite(?:s|r|detail)?\b(?:(?!renseignement|autresinform|recours|tribunal|procedure).){0,230}?" + contact, z)
           for z in zones):
        return "contact"
    if any(re.search(r"(?:solliciter|demanderont) (?:une visite|un rendez-vous).{0,80}(?:messagerie|plate-?forme)", z) for z in zones):
        return "plateforme"
    # Contrôle n° 73 : la case renvoie au règlement, et une date voisine (début du marché, fermeture de Noël) faisait dire
    # « dates dans l'avis » à 11 fiches. La case se lit seule, d'abord.
    case = " ".join(m[1] for m in re.finditer(r"visitedetail : (.*?)(?= , \w+ : |$)", t))
    if case and not re.search(r"\b\d{1,2} ?[/.] ?\d{1,2}\b|\b\d{1,2}(?:er)? (?:" + "|".join(_NOMS_MOIS) + r")|\b\d{1,2} ?h(?:\d\d|eures?)?\b|"
                              r"\b(?:lundi|mardi|mercredi|jeudi|vendredi)s?\b|\bvacant\b|librement|dates sont proposees", case):
        if re.search(r"prendre (?:un )?rendez.?vous aupres", case):
            return "rendezvous"
        if re.search(r"\breglement\b|\brc\b|\bdce\b", case):
            return "dossier"
    if any(re.search(r"dates sont proposees|visiteront donc librement|\bvacant\b|\b\d{1,2} ?[/.] ?\d{1,2}\b|"
                     r"\b\d{1,2}(?:er)? (?:" + "|".join(_NOMS_MOIS) + r")|\b\d{1,2} ?h(?:\d\d|eures?)?\b|"
                     r"\b(?:lundi|mardi|mercredi|jeudi|vendredi)s?\b", z) for z in zones):
        return None
    if any(re.search(r"\breglement\b|\brc\b|\bdce\b", z) for z in zones):
        return "dossier"
    if any(re.search(r"contacter|aupres d|prendre contact|prendre rendez", z) for z in zones):
        return None
    return "dossier"


def nb_lots(a: dict) -> int:
    """Nombre de lots écrits dans l'avis (1 s'il n'est pas alloti)."""
    try:
        d = json.loads(a["donnees"]) if isinstance(a.get("donnees"), str) else (a.get("donnees") or {})
    except ValueError:
        return 1
    # « GLO-0001 » est un groupe de lots, pas un lot (26-115803)
    return max(1, sum(bool(re.search(r"ProcurementProjectLot/cbc:ID/#text$|lots/lot/description$", c)) and not str(v).startswith("GLO-")
                      and not re.match(r"\W*(?:lot\s*(?:n\s*°\s*)?)?00\b", str(v), re.I)      # « 00 - prescriptions communes » (26-120928)
                      for c, v in _feuilles(d)))


def avis_abandonnes(avis: list) -> set:
    """Avis dont la consultation est annulée ou entièrement sans suite (contrôle n° 39). L'annulation peut viser le
    rectificatif plutôt que l'original : on suit les liens. Une partie seulement des lots : signalé « à relire »."""
    def liens(r):
        lie = r.get("annonce_lie") or []
        return [lie] if isinstance(lie, str) else lie
    par_id, out = {a.get("idweb"): a for a in avis}, set()
    for r in RECTIFICATIFS:
        etat = str(r.get("etat") or "").upper()
        for i in liens(r):
            if etat.startswith("ANNUL"):
                out.add(i)
            elif etat == "SANS SUITE" and i in par_id:
                if r.get("lots_clos", 0) >= nb_lots(par_id[i]):
                    out.add(i)
                elif (par_id[i].get("datelimitereponse") or "9")[:10] >= date.today().isoformat():      # déjà clos : rien à relire
                    print(f"  à relire : {i} en partie sans suite d'après {r['idweb']} "
                          f"({r.get('lots_clos', 0)} lots sur {nb_lots(par_id[i])})")
    # l'original annulé emporte son rectificatif, et l'inverse
    couples = [(r.get("idweb"), i) for r in list(avis) + RECTIFICATIFS
               if str(r.get("etat") or "").upper().startswith("RECTIF") for i in liens(r)]
    avant = -1
    while len(out) != avant:
        avant = len(out)
        for x, y in couples:
            if x in out or y in out:
                out |= {x, y}
    return out


def pose_nommee(ao: dict, lots: list) -> bool:
    """L'avis est codé « fournitures », mais son titre ou son lot demande une pose, une exploitation ou un entretien (26-123531,
    « Exploitation des installations de chauffage » à Wimereux ; 26-114778, « Fourniture et pose de 8 bornes »)."""
    t = plat(html.unescape(" ; ".join([ao.get("objet") or "", *lots])))
    return bool(re.search(r"\bfourniture,? (?:et |l.)?(?:pose|installation)\b|^(?:exploitation|entretien|maintenance|installation|pose)\b", t))


# Avis lus en entier, sans travail pour nos métiers malgré leurs codes. 26-124903 (Paris) : clôtures, tentes et bungalows à monter
LOTS_HORS_METIER = {       # le lot porte un mot du métier, le chantier est d'un autre : lus le 30/12/2026, à l'ouverture de la lecture par lot
    ("26-119292", "couverture"), ("26-121791", "couverture"), ("26-125660", "couverture"),      # réservoirs et château d'eau potable
    ("26-124853", "couverture"),                                       # fond de bassin de piscine
    ("26-125434", "couverture"), ("26-125434", "peinture"),            # arches d'un pont de la RN 19
    ("26-109264", "electricite"), ("26-124327", "electricite"),        # clôtures et portails ; entretien de voirie
    ("26-123443", "electricite"),                                      # Meyzieu, lot 2 : chauffage « gaz, électrique, aérothermie » ; reste en chauffage
}
AVIS_HORS_SUJET = {"26-98032",      # achat d'électricité (fourniture et acheminement), ouvert jusqu'en 2035
                   "26-124903",
                   "26-124172",      # Lyon, pont de l'Université : charpente métallique et plomb sous confinement, 13 M€ en un lot (contrôle n° 76)
                   "26-119974",      # INRAE Theix : logiciel de supervision Panorama et bases SQL, un travail d'informaticien
                   "26-123883"}     # aspiration des poussières d'un atelier, zone ATEX : ni menuiserie ni chauffage (contrôle n° 71)
# Contrôle n° 61 (26/12/2026, Chirongui) : un rectificatif paru à part n'était repris que pour sa date et sa visite. Les 54 qui visent
# un avis affiché sont lus ; cinq changent ce que la fiche dit. {avis visé: (rectificatif, [(texte de l'avis, texte corrigé)])}
CORRIGES_LUS = {
    "26-112774": ("26-112787", [
        ('{"description": "Lot n°3 : Menuiserie aluminium / Menuiserie Bois / Metallerie",',
         '{"description": "Lot n°3 : Menuiserie aluminium"}, {"description": "Lot n°4 : Menuiserie bois / métallerie",'),
        ('{"description": "Lot n°6 : Carrelage/ Platrerie / Peinture /NETTOYAGE",',
         '{"description": "Lot n°7 : Carrelage"}, {"description": "Lot n°8 : Plâtrerie / peinture",')]),
    "26-116631": ("26-116848", [('"dureeMois": "12"', '"dureeMois": "10"')]),
    "26-122127": ("26-123154", [('"dureeMois": "11"', '"dureeMois": "11.5"')]),
    "26-118473": ("26-122339", [('"dureeMois": "72"', '"dureeMois": "69"')]),
    "26-115895": ("26-118935", [("0386486836", "0386466836"), ("03 86 48 68 36", "03 86 46 68 36")]),
}
# rectificatifs lus le 26/12/2026 : date, visite, ou correction déjà reprise
RECTIFS_LUS = set("""
    26-119802 26-121309 26-119371 26-117524 26-117766 26-117699 26-118004 26-118208 26-115799 26-116120 26-118430 26-121314 26-113162
    26-120907 26-121598 26-121973 26-122544 26-122261 26-118935 26-119690 26-115756 26-116976 26-122339 26-120022 26-121899 26-123269
    26-121237 26-119499 26-122447 26-112787 26-117821 26-116848 26-120057 26-122736 26-122761 26-122935 26-117836 26-117701 26-118413
    26-122466 26-122474 26-122897 26-123154 26-120889 26-120024 26-119785 26-119290 26-119521 26-119750 26-122977 26-123447 26-123562
    26-123533 26-124834 26-125123 26-125272 26-125306 26-116868 26-120026 26-120501 26-121916 26-123287 26-125444
""".split())
_PIECES = r"(?:\bcctp\b|\bdpgf\b|\bdce\b|dossier de consultation|\bpieces\b|\bcriteres|reglement de (?:la )?consultation|\bplans?\b)"
_CHANGE = r"(?:modifi\w*|complete[es]*|ajoute?r?|rajout|mis a jour|nouvelles? versions?)"
DOSSIER_MODIFIE = re.compile(rf"{_PIECES}[^.|]{{0,160}}?\b{_CHANGE}|\b{_CHANGE}[^.|]{{0,120}}?{_PIECES}")

# 26-123810 : « aucune autre modification n'a été apportée au DCE »
PAS_MODIFIE = re.compile(r"se reserve|\baucune?s? (?:autres? )?(?:modification|changement|piece|document)|sans (?:autre )?modification|"
                         r"\bn.(?:a|ont|est|sont) pas (?:ete )?(?:modifi|chang)|inchange")


def dossier_modifie(correction: str) -> bool:
    """L'acheteur dit avoir changé le dossier à télécharger. « Se réserve le droit d'apporter des modifications » n'en est pas une."""
    return any(DOSSIER_MODIFIE.search(p) and not PAS_MODIFIE.search(p) or re.fullmatch(r"\W*(?:cctp|dpgf)\b.{0,30}", p)     # Yvetot : « CCTP article 5.8.10 »
               for p in re.split(r"(?<!\d)\.\s|\|", re.sub(r"\betc\s*(?:\.+|…)", "etc", plat(correction))))      # « ( plans, CCTP etc...) » ne finit pas la phrase


def corriger_avis(a: dict) -> None:
    """Reporte dans l'avis ce qu'un rectificatif séparé corrige : table lue à la main, et « Durée, au lieu de X mois, lire Y mois »."""
    i, d = a.get("idweb"), a.get("donnees")
    if not isinstance(d, str):
        return
    rects = [r for r in RECTIFICATIFS if r.get("correction") and i in ([r["annonce_lie"]] if isinstance(r.get("annonce_lie"), str)
                                                                    else r.get("annonce_lie") or [])]
    if i in CORRIGES_LUS:
        for avant, apres in CORRIGES_LUS[i][1]:
            if avant not in d:
                print(f"  à relire : correction de {i} sans effet, texte introuvable : {avant[:60]!r}")
            d = d.replace(avant, apres)
    for r in sorted(rects, key=lambda r: r.get("dateparution") or ""):
        if i not in CORRIGES_LUS and (m := re.search(r"(?i)\bdur[ée]e\b[^|]{0,40}au lieu de (\d+) mois,? (?:lire|veuillez lire) (\d+) mois(?! et)", r["correction"])):
            d = d.replace(f'"dureeMois": "{m[1]}"', f'"dureeMois": "{m[2]}"')
        if dossier_modifie(r["correction"]):
            a["_dossier_modifie"] = (r["dateparution"], r["idweb"])
    a["donnees"] = d


def corrections_a_lire(affiches: set) -> None:
    for r in RECTIFICATIFS:
        lie = r.get("annonce_lie") or []
        vises = affiches & set([lie] if isinstance(lie, str) else lie)
        if vises and r.get("correction") and r.get("idweb") not in RECTIFS_LUS \
                and re.search(r"\blots?\b|\bmois\b|\bduree|telephone|\btel\b|montant|lieu\(?x?\)? d.execution|intitule|erreur|qualifi|e-?mail|courriel", plat(r["correction"])):
            print(f"  à relire : rectificatif {r['idweb']} de {', '.join(sorted(vises))} | {r['correction'][:220]}")


def charger_ouverts(sources: list) -> dict:
    groups: dict = defaultdict(list)
    for src in sources:                       # d'abord tous les fichiers : la table NUTS sert à chacun
        apprendre_nuts(json.loads(Path(src).read_text()))
    # Chaque métier lit tous les avis collectés, pas seulement ceux de son descripteur BOAMP : un lot
    # d'électricité publié sous « matériel électrique » ou « chauffage » manquait chez l'électricien
    # (contrôle n° 16 : Libourne 26-121989). Un avis ne s'affiche que si un lot ou l'objet nomme le métier.
    tous: dict = {}
    for src in sources:
        for a in json.loads(Path(src).read_text()):
            tous.setdefault(a.get("idweb"), a)
    for a in tous.values():
        corriger_avis(a)
    for r in tous.values():
        nommer_lots(r)
    abandonnes = avis_abandonnes(list(tous.values()))
    print(f"{len(abandonnes & set(tous))} consultations annulées ou sans suite retirées : "
          f"{', '.join(sorted(abandonnes & set(tous)))}")
    for src in sources:
        metier = metier_of(src)
        if metier not in COURT:
            continue
        aos = copy.deepcopy([a for a in tous.values() if a.get("idweb") not in abandonnes])
        if aos and "note" in aos[0]:
            sys.exit(f"ARRÊT : {src} est un fichier déjà noté, sans le texte des avis : le lieu des travaux "
                     "ne peut plus être lu. Donner les fichiers bruts de fetch.py.")
        # Contrôle n° 34 : l'heure limite d'un avis FNSimple ou MAPA est l'heure de Paris, mais l'API la marque
        # « +00:00 » (« dateReceptionOffres » : 2026-12-22T12:00:00, boamp.fr : 12h00, Lotavis : 13h00).
        # Normalisée une fois ici, pour tout ce qui la lit ensuite (fiche, « clos », « fermé aujourd'hui »).
        for r in list(aos) + RECTIFICATIFS:
            r["datelimitereponse"] = heure_limite_paris(r)
        # La date rectifiée d'abord, le tri « clos » ensuite : un avis prolongé reste ouvert.
        for r in RECTIFICATIFS:
            lie = r.get("annonce_lie") or []
            if str(r.get("etat") or "").upper().startswith("RECTIF") and r.get("datelimitereponse"):
                for a in aos:
                    if a.get("idweb") in ([lie] if isinstance(lie, str) else lie):
                        a["datelimitereponse"] = r["datelimitereponse"]
        maintenant = datetime.now(timezone.utc)
        for a in aos:
            reporter(a, maintenant)
        aos = [a for a in aos if not _clos(a, maintenant) and not _candidatures_closes(a, maintenant)]
        lieux = {a.get("idweb"): lieu_deps(a) for a in aos}   # lu AVANT : la notation retire `donnees`
        chez = {a.get("idweb"): dep_acheteur(a) for a in aos}
        titres = {a.get("idweb"): _titre_avis(a) for a in aos}
        corrections_de: dict = {}
        for r in RECTIFICATIFS:
            lie = r.get("annonce_lie") or []
            for n in [lie] if isinstance(lie, str) else lie:
                corrections_de.setdefault(n, []).append(r.get("correction") or "")
        modifies = {a.get("idweb"): a["_dossier_modifie"] for a in aos if a.get("_dossier_modifie")}     # `analyse` retire les champs « _ »
        complets = {a.get("idweb"): _objet_complet(a) for a in aos}
        noms = {a.get("idweb"): acheteur_avis(a) for a in aos}      # avant `analyse`, qui retire `donnees`
        estimes = {a.get("idweb"): estime_avis(a) for a in aos}
        restreintes = {a.get("idweb"): restreinte(a) for a in aos}
        fourchettes = {a.get("idweb"): fourchette_avis(a) for a in aos}
        reperes = {a.get("idweb"): reperes_avis(a) for a in aos}
        limites = {a.get("idweb"): limites_ecrites(a) for a in aos}
        visites = {a.get("idweb"): visite_avis(a) for a in aos}
        for i, n in VISITE_LOTS_LUS.items():
            if visites.get(i):
                visites[i] = (n, visites[i][1])
        libres = {a.get("idweb"): visite_libre(a) for a in aos}
        mauvaises = {a.get("idweb"): visite_mauvaise_annee(a) for a in aos if visites.get(a.get("idweb"))}
        debuts_visite = {a.get("idweb"): m[1] for a in aos if (j := mauvaises.get(a.get("idweb")))
                         and (m := re.search(rf"\bdu (\d{{1,2}}) au 0?{j.day} {_MOIS_SIMPLES[j.month - 1]}", " ".join(sans_accent(texte_avis(a)).lower().split())))}
        dites = {a.get("idweb"): (visite_avis(a, oblige_ailleurs=True) or (0, None))[1] for a in aos
                 if not visites.get(a.get("idweb")) and not libres.get(a.get("idweb")) and not visite_au_statut_trouble(a)}
        ou_visites = {a.get("idweb"): ou_visiter(a) for a in aos if (visites.get(a.get("idweb")) or (0, 1))[1] is None}
        cases_non = {a.get("idweb"): case_visite_non(a) for a in aos}
        cases_cadre = {a.get("idweb") for a in aos if case_cadre(a)}
        fluides = {a.get("idweb"): fluides_avis(a) for a in aos}
        qualifs = {a.get("idweb"): qualifications_avis(a) for a in aos}
        ca_vus = {a.get("idweb") for a in aos if _CA_EXIGE.search(texte_avis(a))}
        amiante_lus = AMIANTE_ECARTES | {i for i, _ in AMIANTE_LUS}
        amiante_vus = {a.get("idweb") for a in aos if a.get("idweb") not in amiante_lus and _SOUS_SECTION_4.search(texte_avis(a))}
        annuels = {a.get("idweb"): montant_annuel(a) for a in aos}
        maximums = {a.get("idweb"): maximum_avis(a) for a in aos}
        totaux = {a.get("idweb"): total_avis(a) for a in aos}
        sieges = {a.get("idweb"): standard_avis(a) for a in aos}
        joindre = {a.get("idweb"): CONTACTS_LUS.get(a.get("idweb")) or contact_avis(a) for a in aos}
        options = {a.get("idweb"): options_exigees(a) for a in aos}
        durees = {a.get("idweb"): DUREES_LUES.get(a.get("idweb")) or duree_avis(a) or duree_renouvelable(a) for a in aos}
        dossiers = {a.get("idweb"): adresse_dossier(a) for a in aos}
        numeros = {a.get("idweb"): numeros_lots(a) for a in aos}
        combien = {a.get("idweb"): nb_lots(a) for a in aos}
        tous_coches = {a.get("idweb") for a in aos if tous_lots_coches(a)}
        lots_permis = {a.get("idweb"): limite_lots(a) for a in aos}         # avant `analyse`, qui retire le texte de l'avis
        lots_deps = {a.get("idweb"): lots_par_dep(a) for a in aos}
        textes = {a.get("idweb"): texte_avis(a) for a in aos}
        par_lot = {a.get("idweb"): montants_lots(a) for a in aos}
        cands = {a.get("idweb"): date_candidatures(a) for a in aos if not a.get("datelimitereponse")}
        heures = {a.get("idweb"): heure_candidatures(a) for a in aos if not a.get("datelimitereponse")}
        villes = {a.get("idweb"): ville_acheteur(a) for a in aos}
        ecrits = {a.get("idweb"): montant_ecrit(a, metier, texte_avis(a)) for a in aos}
        plafonds = {a.get("idweb"): montants_lots(a, PLAFOND_DU_LOT) for a in aos if nb_lots(a) > 1}
        sommes = {a.get("idweb"): sommes_non_lues(texte_avis(a)) for a in aos if (a.get("idweb"), metier) not in MONTANTS_ECRITS
                  and a.get("idweb") not in MONTANTS_SANS_OBJET}
        aos = analyse(aos, metier=metier)

        def chiffrer(a: dict) -> None:
            """Montant des lots affichés. Refait quand une étiquette est retirée (contrôle n° 58, Clermont-Ferrand : le prix
            du lot de serrurerie, non affiché, faisait taire celui du lot de menuiserie)."""
            a["_estime"] = estimes.get(a.get("idweb"), (None, None, False))
            a["_estime"] = estime_metier(a, par_lot.get(a.get("idweb"))) or a["_estime"]
            a["_periode"] = periode_montant(a, textes[a.get("idweb")])
            a["_combien"] = combien.get(a.get("idweb"), 1)
            a["_en_partie"] = bool(EN_PARTIE.search(textes[a.get("idweb")]))
            a["_plafond_lots"] = plafond_lots(a, plafonds.get(a.get("idweb")))
            # le montant de chaque lot affiché, pour dire de quoi parle « Montant estimé » (à un seul lot : du marché)
            a["_par_lot"] = {l: estime_metier({**a, "lots_elec": [l]}, par_lot.get(a.get("idweb")))
                             for l in a.get("lots_elec") or []} if combien.get(a.get("idweb"), 1) > 1 else {}
            if (a["_annuel"] == "an" or a["_periode"] == "par an") and a["_estime"][0]:      # le rangement « gros marché » se juge aussi par an
                a["_estime"] = (a["_estime"][0], a["_estime"][0], a["_estime"][2])
            if (a.get("idweb"), metier) in PLAFONDS_LUS:
                a["_estime"] = (PLAFONDS_LUS[a["idweb"], metier],) * 2 + (True,)

        for a in aos:
            a["_lieu"] = lieux.get(a.get("idweb"), ([], "inconnu"))
            a["_acheteur"] = noms.get(a.get("idweb"))
            a["_dossier_modifie"] = modifies.get(a.get("idweb"))
            a["_ecrit"], a["_sommes"] = ecrits.get(a.get("idweb")), sommes.get(a.get("idweb"))
            a["_dep_acheteur"] = chez.get(a.get("idweb"))
            a["_ville"] = villes.get(a.get("idweb"))
            a["_reperes"] = reperes.get(a.get("idweb"))
            a["_limites"] = None if a.get("idweb") in LIMITE_UNIQUE else limites.get(a.get("idweb"))
            a["_decalage"] = decalage_ecrit(textes[a.get("idweb")] or "")
            a["_visite"] = visites.get(a.get("idweb"))
            a["_visite_autres"] = visite_des_autres(textes[a.get("idweb")], (a["_visite"] or (None,))[0])
            a["_visite_libre"] = libres.get(a.get("idweb"))
            a["_visite_autrement"] = (not (a["_visite"] or a["_visite_libre"] or dites.get(a.get("idweb")) or a["_visite_autres"])
                                      and visite_autrement(textes[a.get("idweb")]))
            a["_visite_dite"], a["_visite_an"] = dites.get(a.get("idweb")), mauvaises.get(a.get("idweb"))
            a["_visite_an_debut"] = debuts_visite.get(a.get("idweb"))
            a["_visite_an_heure"] = heure_visite(textes[a.get("idweb")], a["_visite_an"]) if a["_visite_an"] else ""
            jour_visite = (a["_visite"] or a["_visite_libre"] or (None, a["_visite_dite"]))[1]
            a["_heure_visite"] = (HEURES_VISITE_LUES.get(a.get("idweb")) or heure_visite(textes[a.get("idweb")], jour_visite)) if jour_visite else ""
            if (a.get("idweb"), metier) in VISITES_LUES:        # une date par lot
                jour_visite, a["_heure_visite"] = VISITES_LUES[a["idweb"], metier]
                a["_visite"] = (VISITES_LOTS_METIER.get((a["idweb"], metier), False), jour_visite)
            if (a.get("idweb"), metier) in VISITES_LIBRES_LUES:
                mot, jour_visite, a["_heure_visite"] = VISITES_LIBRES_LUES[a["idweb"], metier]
                a["_visite"], a["_visite_libre"], a["_visite_autres"] = None, (mot, jour_visite), ""
            a["_muet"] = a.get("idweb") in MONTANTS_AUTRES or not UN_MONTANT.search(textes[a.get("idweb")] or "1 €")
            a["_attestation_visite"] = (ATTESTATIONS_VISITE_LUES.get(a.get("idweb")) or attestation_visite(textes[a.get("idweb")])
                                        or next(filter(None, map(attestation_visite, corrections_de.get(a.get("idweb"), ()))), ""))
            a["_inscription"] = (visite_sur_inscription(textes[a.get("idweb")])     # ou son rectificatif (26-125272 : visites ajoutées)
                                 or any(visite_sur_inscription(c) for c in corrections_de.get(a.get("idweb"), ())))
            a["_case_non"] = cases_non.get(a.get("idweb"))
            a["_case_cadre"] = a.get("idweb") in cases_cadre
            a["_relance"] = est_relance(a, textes[a.get("idweb")])
            a["_fluides"] = fluides.get(a.get("idweb"))
            a["_qualifs"] = QUALIFS_LUES[a["idweb"]].get(metier, []) if a.get("idweb") in QUALIFS_LUES else qualifs.get(a.get("idweb"))
            a["_equivalent"] = bool(a["_qualifs"]) and qualif_ou_equivalent(textes[a.get("idweb")])
            a["_mh"] = monuments_demandes(textes[a.get("idweb")])
            a["_ca"] = CA_LUS.get((a.get("idweb"), metier)) or CA_LUS.get((a.get("idweb"), None))
            # écarté pour un métier, un avis peut en gagner un autre ensuite (contrôle n° 75, 26-120060 : la menuiserie de Toulon)
            a["_ca_a_lire"] = a.get("idweb") in ca_vus and not a["_ca"] and (
                a.get("idweb") not in CA_ECARTES or any(i == a.get("idweb") for i, _ in CA_LUS)) \
                and (a.get("idweb"), metier) not in CA_SANS_OBJET
            a["_amiante_a_lire"] = a.get("idweb") in amiante_vus
            a["_ou_visiter"] = ou_visites.get(a.get("idweb"))
            a["_restreinte"] = restreintes.get(a.get("idweb"))
            a["_fourchette"] = fourchettes.get(a.get("idweb"))
            a["_annuel"] = annuels.get(a.get("idweb"))
            chiffrer(a)
            a["_maximum"] = maximums.get(a.get("idweb"))
            a["_total"] = totaux.get(a.get("idweb"))
            # Brasseurs d'air à Lyon (26-117441) : 9 500 000 et 1 500 000 € selon le lot, et une fiche sans montant
            prix = {round(m) for _, m in par_lot.get(a.get("idweb")) or [] if m >= 1000}
            if len(prix) > 1 and a.get("idweb") not in MONTANTS_SANS_OBJET and not prix & SEUILS_EUROPEENS \
                    and all(l.startswith("Marché entier") for l in a.get("lots_elec") or []):
                a["_selon_lot"] = (min(prix), max(prix))
            a["_periode"] = periode_montant(a, textes[a.get("idweb")])      # à refaire : le maximum n'était pas encore connu
            a["_contact"] = joindre.get(a.get("idweb"))
            a["_standard"] = sieges.get(a.get("idweb"))
            a["_dossier"] = dossiers.get(a.get("idweb"))
            a["_duree"] = DUREES_LUES.get((a.get("idweb"), metier)) or durees.get(a.get("idweb"))
            a["_options"] = options.get(a.get("idweb"))
            a["_limite_lots"] = lots_permis.get(a.get("idweb"))
            a["_tous_lots"] = a.get("idweb") in tous_coches
            a["_lots_dep"] = lots_deps.get(a.get("idweb"))
            a["_numeros"] = numeros.get(a.get("idweb"))
            if a.get("idweb") in cands:
                a["_candidatures"] = cands[a["idweb"]]
                a["_heure_candidatures"] = heures[a["idweb"]]
            if complets.get(a.get("idweb")):
                a["objet"] = complets[a["idweb"]]
            if titres.get(a.get("idweb")) and a.get("idweb") not in OBJETS_COUPES:      # un titre lu à la main l'emporte
                a["objet"] = titres[a["idweb"]]
        # Un rectificatif remplace l'avis qu'il cite : on n'affiche pas les deux, avec deux dates limites.
        remplaces, rectifies = set(), {}
        for a in list(aos) + RECTIFICATIFS:
            lie = a.get("annonce_lie") or []
            etat = str(a.get("etat") or "").upper()
            for i in ([lie] if isinstance(lie, str) else lie):
                if etat.startswith("ANNUL"):
                    remplaces.add(i)                      # une annulation retire l'avis qu'elle cite
                elif etat.startswith("RECTIF"):
                    # nouvelle date si elle est donnée, sinon on sait seulement que l'avis a été rectifié
                    rectifies[i] = (a.get("datelimitereponse"), a.get("dateparution"), a.get("parle_date", True))
        presents = {a.get("idweb") for a in aos}
        # Un rectificatif présent dans nos fichiers porte tout l'avis : il remplace l'original.
        for a in aos:
            lie = a.get("annonce_lie") or []
            if str(a.get("etat") or "").upper().startswith("RECTIF"):
                remplaces |= set([lie] if isinstance(lie, str) else lie)
        vus = set()
        # Le plus récent d'abord : un avis republié (même acheteur, même objet) n'est gardé qu'une fois.
        for a in sorted(aos, key=lambda a: a.get("dateparution") or "", reverse=True):
            if str(a.get("etat") or "").upper().startswith("ANNUL") or a.get("idweb") in remplaces:
                continue
            jumeau = (sans_accent(a.get("nomacheteur") or "").lower(), sans_accent(a.get("objet") or "").lower())
            if not a["lots_elec"] or a.get("idweb") in vus or jumeau in vus or a.get("idweb") in AVIS_HORS_SUJET \
                    or (a.get("idweb"), metier) in LOTS_HORS_METIER:
                continue
            if len(re.findall(r"[A-Za-zÀ-ÿ]{4,}", html.unescape(a.get("objet") or ""))) < 2:
                # « Bail Bat » : un titre qui ne dit pas le travail, et aucune description lisible. Signalé : Gourgan (26-121936) manquait
                print(f"  titre trop court à relire : {a.get('idweb')} ({metier}) « {html.unescape(a.get('objet') or '')} » (OBJETS_COUPES)")
                continue
            # Pas un chantier d'artisan : choisir un exploitant ou un concessionnaire (contrôle n° 16 : Apt,
            # opérateur de bornes de recharge ; 5 avis sur tout le fichier, relus un par un)
            if re.search(r"\b(selection d un operateur|appel a manifestation d interet|concessions?)\b",
                         re.sub(r"[^a-z0-9]+", " ", plat(html.unescape(a.get("objet") or "")))):
                continue
            a["_metier"] = metier
            avant = len(a["lots_elec"])
            # une étiquette de lot exclue du métier ne s'affiche pas (contrôle n° 19 : « Charpente métallique »
            # en couverture, « Serrurerie » seule en menuiserie)
            a["lots_elec"] = [l for l in a["lots_elec"] if l.startswith("Marché entier")
                              or metier == "electricite" and illuminations_jointes(l, a["lots_elec"])
                              or not (hors_metier(metier, l) or macro_autre_metier(metier, l) or lot_electricien(metier, l)
                                      or lot_tous_corps(l))]
            if not a["lots_elec"]:
                continue
            if len(a["lots_elec"]) != avant:
                chiffrer(a)
            noms = [l for l in a["lots_elec"] if not l.startswith("Marché entier")]
            if hors_metier(metier, " ".join(noms) or a.get("objet") or ""):
                continue
            vus.update((a.get("idweb"), jumeau))
            types = [str(t).upper() for t in (a.get("type_marche") or [])]
            if types and all(t.startswith("FOURNITURE") for t in types) and not pose_nommee(a, noms):   # achat ou location de matériel
                continue
            if a.get("idweb") in rectifies:
                nouvelle, parue, parle_date = rectifies[a["idweb"]]
                if nouvelle:
                    a["datelimitereponse"] = nouvelle
                a["rectifie_le"] = None if nouvelle or not parle_date else parue
            deps, a["lieu_source"] = a.pop("_lieu", None) or lieu_deps(a)
            a["_deps"] = sorted((d for d in deps if d in DEPS), key=dep_tri)
            for d in a["_deps"]:
                groups[(metier, d)].append(a)
    for v in groups.values():
        v.sort(key=lambda a: a.get("datelimitereponse") or "9999")
    corrections_a_lire({a.get("idweb") for v in groups.values() for a in v})
    return groups


# ---------- construction ----------

def main() -> None:
    out = Path(__file__).parent / "site"
    out.mkdir(exist_ok=True)
    # On charge AVANT d'effacer : si la source manque, le script s'arrête et le site d'hier reste entier.
    fin, ouv = charger_fin(), charger_ouverts(sys.argv[1:])
    signales = set()
    for (metier, _), avis in ouv.items():
        for a in avis:      # un montant écrit que la fiche ne montre pas : à lire, puis à ranger dans l'une des deux tables
            if a.get("_amiante_a_lire") and (a["idweb"], "amiante") not in signales:
                signales.add((a["idweb"], "amiante"))
                print(f"  formation amiante à relire : {a['idweb']} (AMIANTE_LUS ou AMIANTE_ECARTES)")
            if a.get("_ca_a_lire") and (a["idweb"], metier, "ca") not in signales:
                signales.add((a["idweb"], metier, "ca"))
                print(f"  chiffre d'affaires exigé à relire : {a['idweb']} ({metier} : CA_LUS, CA_SANS_OBJET ou CA_ECARTES)")
            if a.get("_sommes") and (a["idweb"], metier) not in signales and not re.search(MONTANT_AFFICHE, card_ouvert(a)):
                signales.add((a["idweb"], metier))
                print(f"  montant écrit à relire : {a['idweb']} ({metier}) … {a['_sommes'][0][-120:]}")
    for old in [*out.glob("*.html"), *out.glob("*.xml"), *out.glob("*.txt")]:
        old.unlink()
    # Une page département existe dès qu'une des deux listes a une fiche : adresses stables, liens croisés.
    # Toutes les paires métier × département existent, même vides : le formulaire d'accueil ne mène
    # jamais à une page absente (13e défaut du contrôle qualité du 21/12/2026).
    paires = sorted(set(fin) | set(ouv) | {(m, d) for m in COURT for d in DEPS})
    indexables: list = []

    departement = {f"{prefixe}{m}-{d}.html" for m, d in paires for prefixe in ("", "fin-")}
    metiers = {f"{prefixe}{m}.html" for m in COURT for prefixe in ("ouverts-", "fin-")}
    sans_dessin = []

    def ecrire(fichier: str, title: str, desc: str, body: str, index: bool = True, extra: str = "") -> None:
        texte = page(fichier, title, desc, body, index, extra)
        habit = (transformer if fichier in departement else transformer_metier if fichier in metiers
                 else transformer_accueil if fichier == "index.html" else transformer_texte)
        if AVANT:       # la page d'avant le dessin, pour la comparaison (outils/verifier_dessin.py)
            (Path(AVANT) / fichier).write_text(texte)
        try:
            texte = habit(texte)
        except Exception as e:      # l'ancien dessin plutôt qu'une page absente : le contenu reste juste
            sans_dessin.append(fichier)
            print(f"ATTENTION : {fichier} garde l'ancien dessin ({type(e).__name__} : {e})")
        # Safari (essai du 29/12/2026) coupait la ligne après « : espace insécable, hors balises, styles et scripts
        # et une ligne ne commence pas par « : », « ? » ou le tiret qui sépare deux parties d'un titre (31/12, planches ordinateur)
        texte = re.sub(r"(?s)(<(script|style)\b.*?</\2>|<[^>]*>)|« | »| (?=[:;?!](?:\s|$|<))| (?=[-–] )",
                       lambda m: m[1] or m[0].replace(" ", "\u00a0"), texte)
        (out / fichier).write_text(texte)
        if index:
            indexables.append(fichier)

    for metier, dep in paires:
        nom, m = dep_nom(dep), COURT[metier]
        # --- contrats à renouveler ---
        items, f = fin.get((metier, dep), []), f"fin-{metier}-{dep}.html"
        if items:
            petits = sum(petit(c) for c in items)
            acheteurs = len({c["acheteur"] for c in items})
            seul_appel = (len(items) > 1 and items[0].get("acheteur_siret") and len({c.get("acheteur_siret") for c in items}) == 1 and not any(map(deja_ouvert, items))
                          and bool((coordonnees_contrat(items[0]) or {}).get("telephone")))
            CONTACTS_DITS.clear()
            blocs, courant = [], None
            grands = [c for c in items if gros(c)]
            for c in items:
                if gros(c):
                    continue
                d = datetime.fromisoformat(c["fin_estimee"])
                if (d.year, d.month) != courant:
                    if courant:
                        blocs.append("</ul>")
                    courant = (d.year, d.month)
                    blocs.append(f'<h3 data-mois aria-level="2">{MOIS[d.month - 1]} {d.year}</h3><ul class="fiches">')
                    blocs.append([])
                blocs[-1].append(c)
            if courant:
                blocs.append("</ul>")
            blocs = [fiches_fin(b) if isinstance(b, list) else b for b in blocs]
            # regard extérieur (24/12, électricien) : ce paragraphe de chiffres coupait la liste après le premier mois
            resume = ('<div id="resume">' + resume_fin(items) +
                         '<p class="aide"><strong>Pourquoi c\'est utile :</strong> quand un contrat se termine, '
                         "l'acheteur relance en général un appel d'offres. Présentez-vous maintenant, avant que tout le monde "
                         'ne voie l\'annonce. <a href="guide.html">Comment se faire connaître, en 5 étapes</a></p></div>')
            blocs += [resume] if blocs else []      # Aude : que des gros marchés, le résumé passait avant la première fiche
            if grands:
                blocs.append(f'<h2 id="gros">{"Gros marchés" if len(grands) > 1 else "Gros marché"} ({len(grands)})</h2><p class="aide">Plus de '
                             f"{euro(GROS_MARCHE)} par an et par entreprise. Difficile à prendre seul : à viser en "
                             'groupement ou en sous-traitance.</p><ul class="fiches">'
                             + fiches_fin(grands) + "</ul>" + (resume if len(grands) == len(items) else ""))
            # regard extérieur (28/12, électricien, Nord) : « 11 lignes grises, je saute », « gros marché expliqué en bas de page »,
            # « un seul appel : coup de fil ou appel d'offres ? » (la phrase est passée dans « Que dire au téléphone ? »)
            plus_tard = " (ou plus tard, quand la fiche donne deux dates)" if any(map(fin_autre, items)) else ""
            tenus = "tenus par d'autres entreprises, se terminent" if len(items) > 1 else "tenu par une autre entreprise, se termine"
            corps = (f'<p class="lead">{pluriel(len(items), "contrat")} d\'entretien, '
                     # regard extérieur (22/12, Savoie) : l'idée de prévenir avant l'annonce arrivait sous la 1re fiche
                     f'{tenus} '
                     # deux regards extérieurs (23/12, Baugé) : « dans les 12 mois » en haut, « 2027 ou 2028 » sur la fiche
                     # la parenthèse passe après l'acheteur : « deux dates chez un seul acheteur » se lisait de travers (planches du 30/12)
                     'dans les 12 mois chez '
                     # deux regards extérieurs (28/12, Yonne) : « 6 contrats annoncés, mais c'est un seul appel à passer »
                     + (f"un seul acheteur public{plus_tard} : <strong>un seul coup de téléphone pour les {len(items)}</strong>. " if seul_appel else
                        f'{pluriel(acheteurs, "acheteur public", "acheteurs publics")}{plus_tard}. ')
                     # mesuré le 26/12 : première fiche sous le premier écran sur 119 pages mobiles de 311
                     + ((f"Tous sont de gros marchés, plus de {euro(GROS_MARCHE)} par an. " if len(grands) > 1 else
                         f"C'est un gros marché, plus de {euro(GROS_MARCHE)} par an. ") if len(grands) == len(items) else
                        # regard extérieur (29/12, Somme) : « 4 contrats, 1 gros marché : 4 en tout, ou 4 plus 1 ? »
                        f'Parmi eux, {pluriel(len(grands), "gros marché", "gros marchés")}, plus de {euro(GROS_MARCHE)} par an, '
                        f'<a href="#gros">en bas de page</a>. ' if grands else "")
                     + ("Si l'appel d'offres est déjà paru, la fiche le dit : répondez-y tout de suite. <strong>Sinon, présentez-vous à "
                        "l'acheteur avant l'annonce.</strong>" if annonce_deja_vue(items) else
                        "Aucune annonce trouvée pour les remplacer : <strong>présentez-vous à l'acheteur avant que l'annonce paraisse.</strong>").replace("les remplacer", "les remplacer" if len(items) > 1 else "le remplacer")
                     # regard extérieur (23/12, peintre, Gironde) : 6 appels d'offres ouverts, trouvés par hasard tout en bas
                     + (f' Pour répondre dès maintenant, à d\'autres travaux : <a href="{metier}-{dep}.html">'
                        f"""{pluriel(len(ouv.get((metier, dep), [])), "appel d'offres", "appels d'offres")}</a>."""
                        if ouv.get((metier, dep)) else "") + "</p>"
                     # le nombre est dans la case : le texte du haut parlait de 13 contrats quand il en restait 1. Rien à
                     # cocher si tous les contrats, ou aucun, sont petits.
                     + (f'<div class="outil petits"><label><input type="checkbox" id="petits"> <span><strong>Vous cherchez plus petit ?</strong> Voir les '
                        f'contrats de moins de {euro(PETIT_MARCHE)} par an ({petits} sur {len(items)})<small id="tri" hidden> Liste réduite : {pluriel(petits, "contrat")}.</small></span></label></div>'
                        if 0 < petits < len(items) else "")
                     + "".join(blocs)
                     + '<p class="note">La date de fin est une estimation : date de signature + durée déclarée par '
                       "l'acheteur. Un contrat peut être prolongé ou ne pas être relancé : seul l'acheteur "
                       "peut vous le dire."
                       # regard extérieur (29/12, Rhône) : « rien ne dit que l'information est cachée exprès ou absente »
                       " Nous n'affichons pas le nom des entreprises en place, car c'est parfois celui d'une personne : l'acheteur peut vous le donner.</p>")
        else:
            # regard extérieur du 22/12 (couvreur, Dordogne) : page vide, il partait sans voir les 2 appels
            # d'offres ouverts du département, cités tout en bas. On les met en premier.
            n_ouv = len(ouv.get((metier, dep), []))
            OUV1, OUVN = "appel d'offres ouvert", "appels d'offres ouverts"
            corps = ('<p class="lead">Aucun contrat à renouveler repéré pour ce métier dans ce département en ce moment.</p>'
                     + (f'<p><a class="btn" href="{metier}-{dep}.html">Voir {pluriel(n_ouv, OUV1, OUVN)} '
                        f'ici, {"auxquels" if n_ouv > 1 else "auquel"} vous pouvez répondre maintenant</a></p>' if n_ouv else "")
                     + f'<p><a class="{"" if n_ouv else "btn"}" href="fin-{metier}.html">Voir les autres départements</a></p>')
        ecrire(f, f"{m}, {nom} : contrats à renouveler | Lotavis",
               f"{m} — {nom} : {pluriel(len(items), 'contrat public', 'contrats publics')} d'entretien à "
               "renouveler dans les 12 mois. Acheteur, montant, date de fin, contact.",
               fil(("Accueil", "./"), (m, f"fin-{metier}.html"), (nom, None))
               + f"<h1>{m} : contrats publics à renouveler — {esc(nom)}</h1>"
               + confiance("données publiques de l'État (data.gouv.fr)") + une_seule_fois(corps)
               + rappel_page(metier, dep, True) + voisins(metier, dep, "fin-", fin, "contrat à renouveler", "contrats à renouveler")
               + autres(dep, fin, ouv, f), index=len(items) >= MIN_INDEX)
        # --- appels d'offres ouverts ---
        items, f = ouv.get((metier, dep), []), f"{metier}-{dep}.html"
        if items:
            def urgent_en_bas(grands_: list, hauts: list) -> str:
                """Regard extérieur (29/12, Rhône) : « les plus urgents n'y sont pas en premier », deux gros marchés à rendre avant
                la première fiche de la page étaient tout en bas."""
                premier = min((date_affichee(a) for a in grands_), default="9999")
                if not re.match(r"20\d\d-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])", premier) or premier >= min((date_affichee(a) for a in hauts), default="0"):
                    return ""
                return f" (réponse avant le\u00a0{date.fromisoformat(premier[:10]):%d/%m}{' pour le premier' if len(grands_) > 1 else ''})"

            # regard extérieur (24/12, couvreur, Isère) : la mairie de Montreuil en première fiche, il partait. Un avis étalé
            # sur trois départements ou plus passe après les chantiers du coin, sauf dans le département de l'acheteur.
            items = sorted(items, key=lambda a: (venu_d_ailleurs(a, dep), visite_passee(a), rang_metier(a, metier), date_affichee(a)))
            # contrôle n° 77 : à part, les gros marchés suivent la date seule (cvc-13 : 12 janvier, 8 février, puis 6 janvier)
            grands = sorted((a for a in items if gros_avis(a)), key=date_affichee)
            normaux = [a for a in items if not gros_avis(a)]
            recents = sum(1 for a in items if paru_recent(a))
            proches = [a for a in normaux if not venu_d_ailleurs(a, dep)]
            a_temps = [a for a in proches if not visite_passee(a)]
            n_passes = len(proches) - len(a_temps)
            ordre = "; ".join(x for x in (
                "d'abord les fiches qui nomment la couverture ou la toiture, puis l'étanchéité, la charpente et le bardage"
                if len({rang_metier(a, metier) for a in a_temps}) > 1 else "par date limite, la plus proche en premier"
                if len(a_temps) > 1 else "",
                "à la fin, ceux dont la visite obligatoire est passée" if 0 < len(a_temps) < len(proches) else "",
                "puis les avis venus d'un autre département" if proches and len(proches) < len(normaux) else "",
                "les gros marchés sont à part, en bas de page" if grands and (len(a_temps) > 1 or n_passes) else "") if x)
            ordre = ordre.replace("; ", " ; ")
            for debut, phrase in (("à la fin, ceux", "à la fin, les avis"), ("puis les avis", "les avis du département, puis ceux")):
                ordre = phrase + ordre[len(debut):] if ordre.startswith(debut) else ordre
            # regard extérieur (29/12, Rhône) : « la plus proche en premier », mais le 8 et le 15 janvier étaient tout en bas
            bas = len(items) - len(a_temps)
            abrege = (f"par date limite, sauf {f'les {bas}' if bas > 1 else 'la fiche'} du bas de page"
                      if bas and ordre.startswith("par date") else ordre.split(" ; ")[0] + "…")
            # regard extérieur (26/12, plombière, Hérault) : après le 4 février venait le 28 décembre, l'explication étant repliée
            groupes = ""
            for titre_, aide, liste in (
                    ("", "", a_temps),
                    ("Visite obligatoire déjà passée", "Demandez à l'acheteur s'il reste un créneau avant de préparer une offre.",
                     [a for a in proches if visite_passee(a)]),
                    ("Avis venus d'un autre département", "", [a for a in normaux if venu_d_ailleurs(a, dep)])):
                if liste:
                    groupes += ((f'<div class="groupe"><h2>{titre_} ({len(liste)})</h2>' + (f'<p class="aide">{aide}</p>' if aide else "") if titre_ else "<div>")
                                + '<ul class="fiches">' + "".join(card_ouvert(a, dep) for a in liste) + "</ul></div>")
            corps = (f'<p class="lead">{pluriel(len(items), "marché public ouvert", "marchés publics ouverts")} : '
                     # deux regards extérieurs (26/12, couvreur et peintre) : « je ne vois pas la différence avec les contrats à renouveler »
                     + ("les acheteurs attendent" if len(items) > 1 else "l'acheteur attend") + " des offres en ce moment."
                     # mesuré le 26/12 : première fiche sous le premier écran sur 119 pages mobiles de 311 ; le seuil est écrit plus bas
                     + ((" Tous sont de gros marchés." if len(grands) > 1 else " C'est un gros marché.") if len(grands) == len(items) else
                        f' Dont {pluriel(len(grands), "gros marché", "gros marchés")}, <a href="#gros">en bas de page</a>{urgent_en_bas(grands, a_temps or normaux)}.' if grands else "")
                     # regard extérieur (26/12, électricien, Rennes) : « le 5 du haut me paraît gonflé », deux visites étaient passées
                     + (f" Pour {n_passes if n_passes > 1 else 'un autre' if grands else 'un'}, la visite obligatoire est déjà passée."
                        if 0 < n_passes < len(items) else " Attention : la visite obligatoire est déjà passée." if n_passes else "")
                     + "</p>"
                     # regard extérieur (25/12, plomberie, Toulon) : « la vraie raison de venir, et j'ai failli la rater »
                     # deux lecteurs (28/12) : trop de cadres avant la première annonce, et « on me dit de prendre la place d'un collègue ? »
                     + (f'<p class="aide">À préparer aussi : <strong><a href="fin-{metier}-{dep}.html">{pluriel(len(fin[(metier, dep)]), "contrat")} '
                        f"d'entretien</a></strong> {'qui se terminent' if len(fin[(metier, dep)]) > 1 else 'qui se termine'} dans les 12 mois"
                        f"{dont_petits(fin[(metier, dep)])}.</p>" if fin.get((metier, dep)) else "")
                     # regard extérieur (24/12, plombier, Rhône) : « 7 avis parus, mais pas lesquels » ; « l'ordre n'est écrit
                     # nulle part ». La case ne garde que les avis récents ; rien à cocher s'ils le sont tous.
                     + (f'<div class="outil"><label><input type="checkbox" id="recents"> Voir seulement les avis parus depuis '
                        f'{JOURS_RECENTS} jours ({recents} sur {len(items)})</label></div>' if 0 < recents < len(items) and len(items) > PEU_DE_FICHES else "")
                     # demandé par quatre regards extérieurs (24 et 25/12) : « rien ne me dit lesquelles sont nouvelles »
                     + '<p class="aide" id="nouveaux" hidden></p>'
                     + '<details class="note"><summary>Première fois, ou seul ? Vous pouvez répondre</summary>'
                     # regard extérieur (25/12, électricien seul) : c'était écrit dans le guide, pas ici
                     "Une entreprise d'une seule personne peut répondre, seule ou à plusieurs."
                     # regard extérieur (23/12, peintre, Gironde) : « 32 sanitaires, ce n'est pas pour nous » (lot 7 peinture)
                     + (" Un « lot » est une partie du chantier : en général, on peut répondre pour un seul."
                        if any("Lot " in x for x in map(card_ouvert, items)) else "")
                     + ' <a href="repondre.html">Comment répondre, en 6 étapes</a>.'
                     + "</details>"
                     # regard extérieur (26/12, plombière, Nice) : l'ordre, sous « Première fois ? », n'était pas lu
                     + (f'<details class="note"><summary>Ordre des fiches : {abrege}</summary>'
                        f'{ordre[:1].upper() + ordre[1:]}.</details>' if " ; " in ordre else
                        f'<p class="note">Ordre des fiches : {ordre}.</p>' if ordre and (len(items) > PEU_DE_FICHES or not ordre.startswith("par date")) else "")
                     + groupes
                     + (f'<h2 id="gros">{"Gros marchés" if len(grands) > 1 else "Gros marché"} ({len(grands)})</h2>'
                        f'<p class="aide">Plus de {euro(GROS_MARCHE)}, par an ou pour tout le chantier, d\'après le montant '
                        "estimé par l'acheteur. Difficile à prendre seul : à viser en groupement ou en sous-traitance."
                        # regard extérieur (24/12, Eybens) : « aucun montant : d'où ça sort ? » 31 avis rangés sur une moyenne
                        + (" Sans montant pour votre lot, nous comptons une moyenne ou un plafond : il peut être plus petit."
                           if any(not re.search(MONTANT_AFFICHE, card_ouvert(a)) for a in grands) else "") + "</p>"
                        '<ul class="fiches">' + "".join(card_ouvert(a, dep) for a in grands) + "</ul>" if grands else "")
                     + ("<p class=\"note\">« Au plus » et « Maximum » : l'acheteur commande selon ses besoins, sans dépasser cette somme. "
                        "Ce n'est pas une somme garantie.</p>" if any(re.search(r"<dt>Maximum|<dd>[^<]*Au plus", x) for x in map(card_ouvert, items)) else ""))
        else:
            corps = ('<p class="lead">Aucun appel d\'offres ouvert aujourd\'hui pour ce métier dans ce département. '
                     "La liste est mise à jour chaque jour.</p>"
                     + (f'<p><a class="btn" href="fin-{metier}-{dep}.html">Voir les contrats à renouveler</a></p>'
                        if fin.get((metier, dep)) else ""))
        ecrire(f, f"{m}, {nom} : appels d'offres ouverts | Lotavis",
               f"{m} — {nom} : {pluriel(len(items), 'marché public ouvert', 'marchés publics ouverts')}, "
               "mis à jour chaque jour. Date limite et lien vers l'avis officiel.",
               fil(("Accueil", "./"), (m, f"ouverts-{metier}.html"), (nom, None))
               + f"<h1>{m} : appels d'offres ouverts — {esc(nom)}</h1>"
               + confiance("BOAMP, bulletin officiel") + une_seule_fois(corps)
               + rappel_page(metier, dep, False) + voisins(metier, dep, "", ouv, "appel d'offres ouvert", "appels d'offres ouverts")
               + autres(dep, fin, ouv, f), index=len(items) >= MIN_INDEX)

    # --- pages métier + cartes d'accueil (compteurs = fiches réellement affichées) ---
    cartes_fin, cartes_ouv, tot_fin, tot_ouv = [], [], 0, 0
    fins_pays: dict = defaultdict(int)      # la frise de l'accueil : les mêmes contrats que le total
    for metier, m in COURT.items():
        cf = {d: len(v) for (mm, d), v in fin.items() if mm == metier}
        co = {d: len(v) for (mm, d), v in ouv.items() if mm == metier}
        clients = {d: len({sans_accent(c.get("acheteur_lisible") or nom_acheteur(c["acheteur"])).lower() for c in v})
                   for (mm, d), v in fin.items() if mm == metier}
        uniques = len({a.get("idweb") for (mm, _), v in ouv.items() if mm == metier for a in v})
        # un contrat de plusieurs départements est sur plusieurs pages : on compte les contrats, pas les fiches
        n_fin = len({id(c) for (mm, _), v in fin.items() if mm == metier for c in v})
        tot_fin += n_fin
        for c in {id(c): c for (mm, _), v in fin.items() if mm == metier for c in v}.values():
            fins_pays[c["fin_estimee"][:7]] += 1
        ecrire(f"fin-{metier}.html", f"{m} : contrats publics à renouveler | Lotavis",
               f"{m} : {pluriel(n_fin, 'contrat public', 'contrats publics')} d'entretien à renouveler dans les "
               "12 mois. Choisissez votre département.",
               fil(("Accueil", "./"), (m, None))
               + f"<h1>{m} : contrats publics à renouveler</h1>"
               f'<p class="lead">{pluriel(n_fin, "contrat")} se {"terminent" if n_fin > 1 else "termine"} dans les '
               "12 mois. Choisissez votre département.</p>"
               + ('<p class="aide">Un même contrat peut couvrir plusieurs départements : il est alors sur chaque '
                  'page.</p>' if sum(cf.values()) > n_fin else "")
               + (liste_deps(f"fin-{metier}", cf, "contrat", clients, co)
                  + '<p class="aide" style="margin-top:18px">«\u00a0Aucun contrat\u00a0»\u00a0: nous n\'en avons repéré aucun de ce métier '
                    "qui se termine dans les 12 mois. La liste est refaite chaque jour.</p>" if cf else "<p>Aucun contrat repéré en ce moment.</p>")
               + f'<p style="margin-top:22px"><a href="ouverts-{metier}.html" data-n="{espace(uniques)}">{m} : voir aussi les appels '
                 "d'offres ouverts</a></p>")
        ecrire(f"ouverts-{metier}.html", f"{m} : appels d'offres ouverts | Lotavis",
               f"{m} : {pluriel(uniques, 'marché public ouvert', 'marchés publics ouverts')} en ce moment. "
               "Choisissez votre département.",
               fil(("Accueil", "./"), (m, None))
               + f"<h1>{m} : appels d'offres ouverts</h1>"
               f'<p class="lead">{pluriel(uniques, "marché ouvert", "marchés ouverts")} en ce moment. '
               "Un même marché peut couvrir plusieurs départements.</p>"
               + (liste_deps(metier, co, "marché", autres=cf) if co else
                  "<p>Aucun appel d'offres ouvert aujourd'hui. La liste est mise à jour chaque jour.</p>")
               + f'<p style="margin-top:22px"><a href="fin-{metier}.html" data-n="{espace(n_fin)}">{m} : voir aussi les contrats à '
                 "renouveler</a></p>")
        cartes_fin.append(f'<li><a href="fin-{metier}.html"><i aria-hidden="true">{ICONE[metier]}</i><b>{m}</b>'
                          f'<span>{pluriel(n_fin, "contrat")}</span></a></li>')
        cartes_ouv.append(f'<li><a href="ouverts-{metier}.html"><i aria-hidden="true">{ICONE[metier]}</i><b>{m}</b>'
                          f'<span>{pluriel(uniques, "marché ouvert", "marchés ouverts")}</span></a></li>')
        print(f"{metier} : à renouveler {n_fin} ({len(cf)} dép.), ouverts {uniques} ({len(co)} dép.)")

    # --- accueil ---
    exemples = sorted((c for c in {id(c): c for v in fin.values() for c in v}.values()
                       if petit(c)
                       # Monchecourt (contrôle n° 73) : un second contrat d'éclairage, signé 17 jours après, court peut-être jusqu'en 2028
                       and ((c.get("acheteur_siret") or "")[:9], c["reference"]) != ("215904095", "2024T00002")
                       # regard extérieur du 25/12 (couvreur) : « patrimoine d'ICF Novedis sis en IDF » en vitrine, incompréhensible
                       and re.match(r"(?:commune|mairie|ville|lycee|college|centre hospitalier|hopital)\b",
                                    sans_accent(nom_acheteur(c["acheteur"])).lower())
                       and not re.search(r"\b[A-Z]{2,}\b|\b[A-Z]\d+\b|\bsis\b|patrimoine|\b[Ll]ots?\b", c["objet"])
                       and 30 < len(c["objet"]) < 130 and mois_restants(c["fin_estimee"]) >= 3),
                      key=lambda c: c["fin_estimee"])
    # deux métiers et deux acheteurs différents (regard extérieur : deux fiches de menuiserie presque identiques)
    exemples = [c for i, c in enumerate(exemples)
                if i == next(k for k, x in enumerate(exemples) if x["metier"] == c["metier"])]
    exemples = [c for i, c in enumerate(exemples) if c["acheteur"] not in {x["acheteur"] for x in exemples[:i]}][:2]
    deps_opts = "".join(f'<option value="{d}">{d} · {esc(DEPS.get(d, d))}</option>'
                        for d in sorted(DEPS, key=dep_tri))
    met_opts = "".join(f'<option value="{k}">{v}</option>' for k, v in COURT.items())
    ld_site = {"@context": "https://schema.org", "@type": "WebSite", "name": "Lotavis", "url": BASE + "/",
               "description": "Les contrats publics d'entretien qui vont être relancés, pour les artisans du bâtiment."}
    # « 58:0:1 » : département, contrats à renouveler, appels d'offres ouverts ; les mêmes nombres que les pages. Lu par le script de la page.
    combien = "".join(f' data-{k}="' + " ".join(f"{d}:{len(fin.get((k, d)) or ())}:{len(ouv.get((k, d)) or ())}" for d in sorted(DEPS, key=dep_tri)
                                                if fin.get((k, d)) or ouv.get((k, d))) + '"' for k in COURT)
    body = ("<h1>Artisans : sachez quel contrat public va se libérer près de chez vous</h1>"
            '<p class="lead">Mairies, écoles, hôpitaux : leurs contrats d\'entretien ont une date de fin. '
            "Lotavis vous la donne, pour vous présenter avant l'appel d'offres.</p>"
            f'<form class="choix" id="go"{combien}><div><label for="m">Votre métier</label>'
            f'<select id="m">{met_opts}</select></div><div><label for="d">Votre département</label>'
            f'<select id="d"><option value="">Tous les départements</option>{deps_opts}</select></div>'
            '<button class="btn" type="submit">Voir les contrats</button></form><p id="combien" role="status" hidden></p>')
    # un avis qui touche plusieurs métiers ne compte qu'une fois (contrôle n° 15 : 827 affichés pour 465 avis)
    tot_ouv = len({a.get("idweb") for v in ouv.values() for a in v})
    # regard extérieur du 29/12 (profil 1) : les marchés à sa taille étaient dans l'autre liste, et rien ne le disait en haut
    body += (f'<p class="note">Gratuit, sans inscription.{QUI}. Pour répondre dès maintenant : <a href="#ouverts">'
             f'{pluriel(tot_ouv, "appel")} d\'offres ouvert{"s" if tot_ouv > 1 else ""}</a>.</p>')
    if exemples:
        body += ('<h2>Exemple : ce que vous allez trouver</h2><ul class="fiches">'
                 # regard extérieur (29/12) : « Commune de Labry, je ne sais pas où c'est »
                 + "".join(card_fin(c).replace("</p>\n<dl", f" · {esc(DEPS.get(c['dep'], ''))} ({c['dep']})</p>\n<dl", 1) for c in exemples) + "</ul>")
    body += (f'<h2 id="renouveler">Contrats à renouveler ({espace(tot_fin)})</h2>'
             '<p class="sous"><strong>À préparer.</strong> Ces contrats se terminent dans les 12 mois : '
             "l'acheteur peut en relancer un, et il est encore temps de l'appeler.</p>"
             f'<ul class="metiers" data-mois="{",".join(f"{x}:{n}" for x, n in sorted(fins_pays.items()))}">{"".join(cartes_fin)}</ul>'
             f'<h2 id="ouverts">Appels d\'offres ouverts ({espace(tot_ouv)})</h2>'
             '<p class="sous"><strong>À répondre maintenant.</strong> Ces marchés sont publiés et attendent '
             "des offres. Un avis qui touche plusieurs métiers compte une fois dans ce total, et une fois "
             "dans chaque métier ci-dessous.</p>"
             f'<ul class="metiers">{"".join(cartes_ouv)}</ul>'
             "<h2>Vous débutez dans les marchés publics ?</h2>"
             '<p><a class="btn" href="guide.html">Lire le guide en 5 étapes</a></p>')
    ecrire("index.html", "Lotavis : les contrats publics à renouveler, pour les artisans",
           "Contrats publics d'entretien qui se terminent bientôt et appels d'offres ouverts, par métier et par "
           "département. Gratuit, données officielles.", body,
           extra=f'<script type="application/ld+json">{json.dumps(ld_site, ensure_ascii=False)}</script>')

    # --- pages fixes ---
    ecrire("repondre.html", "Répondre à un appel d'offres public : 6 étapes pour un artisan | Lotavis",
           "Artisans : où trouver le dossier, quoi mettre dans votre réponse, où la déposer. 6 étapes tirées des pages "
           "officielles de Service-Public.",
           fil(("Accueil", "./"), ("Répondre à un appel d'offres", None)) + REPONDRE)
    ecrire("guide.html", "Se faire connaître d'un acheteur public : le guide | Lotavis",
           "Artisans : 5 étapes simples et un modèle de message pour vous présenter à une mairie ou un "
           "établissement public avant que son contrat ne soit relancé.",
           fil(("Accueil", "./"), ("Guide", None)) + GUIDE.replace("MODELE_MESSAGE", esc(modele_message(
               "[objet du contrat]", "référence [référence], signé le [date]", "[mois/année]", "de [votre métier]"))))
    ecrire("a-propos.html", "À propos de Lotavis",
           "Qui fait Lotavis, d'où viennent les données et comment elles sont traitées.",
           fil(("Accueil", "./"), ("À propos", None)) + A_PROPOS)
    p404 = page("404.html", "Page introuvable | Lotavis", "Cette page n'existe pas ou plus.",
                "<h1 style='margin-top:22px'>Cette page n'existe pas, ou plus</h1>"
                '<p class="lead">Les listes changent chaque jour : un marché clôturé disparaît.</p>'
                '<p><a class="btn" href="/">Revenir à l\'accueil</a></p>', index=False)
    for rel in ('href="./#', 'href="./"', 'href="guide.html"', 'href="repondre.html"', 'href="a-propos.html"', 'href="a-propos.html#mentions"'):
        p404 = p404.replace(rel, rel.replace('href="./', 'href="/').replace('href="g', 'href="/g').replace('href="r', 'href="/r')
                            .replace('href="a-', 'href="/a-'))
    # cette page s'ouvre à n'importe quelle adresse : ses liens et ses polices partent de la racine
    (out / "404.html").write_text(transformer_texte(p404).replace('class="logo t" href="./"', 'class="logo t" href="/"').replace("url(polices/", "url(/polices/"))

    if len(sans_dessin) > 20:
        raise SystemExit(f"{len(sans_dessin)} pages sans le nouveau dessin : le contenu a changé de forme, rien n'est publié")
    shutil.copytree(Path(__file__).parent / "polices", out / "polices", dirs_exist_ok=True)
    shutil.copytree(Path(__file__).parent / "villes", out / "villes", dirs_exist_ok=True)      # la recherche par ville

    # --- plan du site : en dernier, à partir des fichiers réellement produits ---
    presents = [f for f in indexables if (out / f).exists()]
    urls = "".join(f"<url><loc>{BASE}/{'' if f == 'index.html' else f}</loc></url>" for f in presents)
    (out / "sitemap.xml").write_text(
        f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>')
    if DOMAINE:     # docs/ est refait à chaque mise à jour : sans ce fichier, GitHub oublierait le domaine
        (out / "CNAME").write_text(DOMAINE + "\n")
    else:
        (out / "CNAME").unlink(missing_ok=True)
    (out / "agenda").mkdir(exist_ok=True)
    for vieux in (out / "agenda").glob("*.ics"):
        vieux.unlink()
    for cle, contenu in AGENDAS.items():
        (out / "agenda" / f"{cle}.ics").write_bytes(contenu)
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
(il lance la procédure). La fiche Lotavis donne un téléphone et un e-mail quand
l'annuaire officiel de l'administration ou un avis récent de l'acheteur les donne : demandez l'un de ces deux services. Dans une petite commune, écrivez au secrétariat de mairie.</p>

<h2 id="message">2. Présentez-vous en quelques lignes</h2>
<p>Sur presque toutes les fiches de contrats, ce message est déjà rempli : dépliez « Préparer l'appel », « Préparer l'e-mail » ou « Joindre l'acheteur », puis « Lire ou copier le message prêt ».
Complétez les mots entre [crochets] : votre nom, votre ville, deux chantiers comparables (un chantier
chez un particulier ou une entreprise convient, si vous n'avez jamais travaillé pour une mairie). Gardez à portée de main vos
qualifications (Qualibat, Qualifelec, RGE…) et votre attestation d'assurance : l'acheteur peut vous les demander.</p>
<p class="modele">MODELE_MESSAGE</p>

<h2>3. Pensez aux petits marchés</h2>
<p>En dessous d'un certain montant, fixé par la loi, un acheteur public peut choisir une entreprise sans publier
d'annonce. Il consulte alors les entreprises qu'il connaît déjà. Être connu de lui, c'est avoir une chance d'être
appelé. Les montants en vigueur sont sur
<a href="https://entreprendre.service-public.gouv.fr/">le site officiel Entreprendre.Service-Public</a>.</p>

<h2>4. Surveillez la sortie de l'annonce</h2>
<p>Pour les marchés plus importants, l'acheteur publie une annonce sur son « profil d'acheteur » (sa plateforme
de marchés) et souvent au BOAMP. Demandez-lui quelle plateforme il utilise et créez-y une alerte gratuite.
La date de fin affichée sur Lotavis vous dit <em>quand</em> regarder.</p>

<p>Quand l'annonce sort : <a href="repondre.html">comment répondre, en 6 étapes</a>.</p>

<h2>5. Restez dans les règles</h2>
<p>Un acheteur public doit traiter toutes les entreprises de la même façon. Vous pouvez vous présenter et poser
des questions générales. Vous ne pouvez pas demander d'information réservée ni d'avantage. Si une consultation
est déjà lancée, posez vos questions par la plateforme, comme tout le monde.</p>

<p class="aide"><strong>À savoir :</strong> la date de fin affichée sur Lotavis est une estimation. Un contrat
peut être prolongé, ou ne pas être relancé. Un simple appel à l'acheteur permet de le vérifier.</p>
<p class="note">Cette page donne une information générale. Elle ne remplace pas un conseil juridique.</p>
<p><a class="btn" href="./#renouveler">Voir les contrats à renouveler</a></p>"""

# Écrit le 23/12/2026 d'après Entreprendre.Service-Public : F32130 (dossier), F32144 (candidature), F32106 (dépôt),
# vérifiées par la DILA le 01/04/2026, et F32154 (offre), le 21/08/2026. Le seuil de 60 000 € HT vient de ces pages :
# à relire si elles changent. Regard extérieur du 23/12 (peintre) : « j'arrive sur le BOAMP, je ne sais pas quoi envoyer
# ni à qui. Le guide n'en parle pas. Je ferme. »
_SP = "https://entreprendre.service-public.gouv.fr/vosdroits/"
REPONDRE = f"""
<h1>Comment répondre à un appel d'offres public</h1>
<p class="lead">Vous avez trouvé un appel d'offres qui vous convient ? Voici quoi envoyer, et où, en 6 étapes. Une
micro-entreprise peut répondre aussi.</p>

<h2>1. Téléchargez le dossier, c'est gratuit</h2>
<p>Sur la fiche Lotavis, touchez « Dossier sur… » quand il y est. Sinon, ouvrez l'avis officiel : il donne l'adresse du site où
l'acheteur met son dossier. On appelle ce site le « profil d'acheteur ». Le dossier décrit le travail demandé et contient les papiers à remplir.</p>
<p>Le site propose de vous inscrire, et demande parfois de recopier une image. Pour seulement regarder, cherchez le téléchargement « anonyme » :
il se fait sans compte. Si vous comptez répondre, inscrivez-vous : sans cela, vous n'êtes pas prévenu quand l'acheteur change le dossier ou la date.</p>
<p>Le lien donné par l'avis s'arrête parfois à l'accueil de ce site, au milieu de centaines d'annonces. Cherchez alors avec la référence de
l'acheteur, écrite dans l'avis officiel et, le plus souvent, sur la fiche Lotavis. Toujours introuvable ? L'avis officiel indique souvent un
contact : <span style="white-space:nowrap">appelez-le</span>.</p>

<h2>2. Lisez d'abord le « règlement de la consultation »</h2>
<p>C'est le mode d'emploi. Dans l'avis, « voir RC » renvoie à ce document. Il dit quels papiers rendre, avant quelle heure, comment les offres seront notées, et si une
visite des lieux est prévue. Regardez aussi si l'acheteur demande un chiffre d'affaires minimum ou une qualification :
c'est là que vous saurez si le marché est à votre taille.</p>

<h2>3. Présentez votre entreprise : la « candidature »</h2>
<p>Vous déclarez sur l'honneur que vous avez le droit de répondre, et vous montrez que vous savez faire le travail. Deux
façons de le faire :</p>
<ul><li>les formulaires <strong>DC1</strong> (lettre de candidature) et <strong>DC2</strong> (votre entreprise) ;</li>
<li>ou le <strong>DUME</strong>, un formulaire en ligne que vous pourrez réutiliser. L'acheteur ne peut pas le refuser.</li></ul>
<p>Si vous confiez une partie du travail à un sous-traitant, ajoutez le formulaire DC4.</p>

<h2>4. Préparez votre prix et votre méthode : l'« offre »</h2>
<ul><li><strong>Le prix :</strong> remplissez le tableau de prix fourni dans le dossier.</li>
<li><strong>La méthode :</strong> expliquez avec vos mots qui viendra, avec quel matériel, dans quel ordre et comment vous
contrôlez le travail. Ce document s'appelle le « mémoire technique ». Répondez à chaque point demandé : un texte passe-partout
se voit.</li></ul>
<p>Pour un marché de moins de 60 000 € hors taxes, un simple devis suffit le plus souvent.</p>

<h2>5. Déposez avant l'heure limite</h2>
<p>À partir de 60 000 € hors taxes, la réponse se dépose sur le profil d'acheteur, jamais par e-mail ni sur papier. En
dessous, l'acheteur choisit : son site ou une adresse e-mail. Une réponse en retard est éliminée, même de quelques minutes :
créez votre accès au site et déposez la veille.</p>

<h2>6. Une question ? Posez-la par écrit</h2>
<p>Utilisez la messagerie du profil d'acheteur, ou l'adresse e-mail donnée dans le dossier.</p>

<p class="aide"><strong>Trop gros pour vous seul ?</strong> Vous pouvez répondre à plusieurs entreprises : c'est un
« groupement ». Chacune présente sa candidature, et l'une d'elles parle à l'acheteur au nom des autres.</p>

<h2>Les pages officielles</h2>
<ul><li><a href="{_SP}F32130" target="_blank" rel="noopener">Consulter le dossier ↗</a></li>
<li><a href="{_SP}F32144" target="_blank" rel="noopener">Préparer la candidature (DC1, DC2, DUME) ↗</a></li>
<li><a href="{_SP}F32154" target="_blank" rel="noopener">Préparer l'offre ↗</a></li>
<li><a href="{_SP}F32106" target="_blank" rel="noopener">Déposer la réponse ↗</a></li></ul>
<p class="note">Page écrite le 23/12/2026 d'après ces quatre pages de Service-Public. Elle donne une information générale :
en cas de doute, le règlement de la consultation et les pages officielles font foi.</p>
<p><a class="btn" href="./#ouverts">Voir les appels d'offres ouverts</a></p>"""

A_PROPOS = """
<h1>À propos de Lotavis</h1>
<p class="lead">Lotavis aide les artisans du bâtiment à repérer les contrats publics d'entretien qui vont être
relancés près de chez eux.</p>
<h2 id="qui">Qui fait Lotavis</h2>
<p>Hugo, un particulier, avec l'aide d'un agent IA. Le site a ouvert en décembre 2026. L'agent IA lit les données
publiques, trie les contrats et écrit les fiches.</p>
<p>Il se trompe parfois. À chaque changement important, vingt fiches tirées au hasard sont comparées à leur source officielle, et les erreurs
trouvées sont corrigées. Les 30 et 31 décembre 2026, sur 200 fiches contrôlées, 13 étaient fausses, soit environ une sur quinze ;
31 autres étaient incomplètes ou peu claires. Il en reste donc sûrement : ouvrez toujours l'avis officiel, ou appelez l'acheteur, avant de vous engager.</p>
<h2>Pourquoi c'est gratuit</h2>
<p>Les données sont publiques, et le site coûte peu à tenir : son hébergement est gratuit. Aucun acheteur et aucune entreprise
ne paie pour y figurer. Il n'y a pas de publicité, aucun compte à créer, aucune carte bancaire demandée.</p>
<h2>D'où viennent les informations</h2>
<p>Toutes les données sont publiques et officielles :</p>
<ul><li>les <strong>contrats à renouveler</strong> viennent des « données essentielles de la commande publique »,
publiées par les acheteurs publics et regroupées sur data.gouv.fr (Licence Ouverte 2.0) ;</li>
<li>les contours de la carte : référentiel géographique Opendatasoft (Licence Ouverte 2.0) ;</li>
<li>les noms des communes : geo.api.gouv.fr, service de l'État (Licence Ouverte 2.0) ;</li>
<li>les <strong>appels d'offres ouverts</strong> viennent du BOAMP, le bulletin officiel des annonces de marchés
publics (DILA) ;</li>
<li>des montants, des durées et des contacts viennent aussi du TED, le journal européen des marchés publics, et de l'annuaire
officiel de l'administration.</li></ul>
<p>Le site est mis à jour chaque jour, automatiquement.</p>
<h2>Ce que Lotavis calcule</h2>
<p>La date de fin d'un contrat est une <strong>estimation</strong> : date de signature + durée déclarée par
l'acheteur. Quand nous avons lu une autre date dans l'avis officiel, c'est elle que la fiche donne. Nous ne gardons que les contrats d'entretien, de maintenance et les accords-cadres, car un chantier
ponctuel n'est pas relancé. Les données d'origine peuvent contenir des erreurs de saisie des acheteurs.</p>
<h2>Ce que Lotavis n'est pas</h2>
<p>Lotavis n'est pas un service de l'administration et ne dépose aucune offre à votre place. Le site ne pose
aucun cookie et ne collecte aucune donnée sur ses visiteurs. Pour vous signaler les nouveaux avis, votre navigateur garde la liste de ceux que vous
avez déjà vus. Elle reste sur votre appareil : nous ne la recevons pas.</p>
<h2>Écrire à Lotavis</h2>
<p>Une erreur sur une fiche, une question ? Écrivez à <a href="mailto:contact@lotavis.fr">contact@lotavis.fr</a>. Pour une erreur,
donnez la référence du contrat ou le numéro de l'avis. Pour répondre à un marché, c'est l'acheteur qu'il faut contacter, pas Lotavis.</p>
MENTIONS"""

# Cas A, choisi le 29/12/2026 (Hugo a laissé le choix) : site non professionnel, l'identité n'est donnée qu'à l'hébergeur.
# Le texte affirme que GitHub la connaît : il ne s'affiche qu'une fois que Hugo a dit l'avoir remplie. À la première vente,
# passer au cas B avant d'encaisser (docs/MENTIONS-LEGALES.md).
IDENTITE_CHEZ_GITHUB = True      # confirmé par Hugo le 29/12/2026
MENTIONS = """<h2 id="mentions">Mentions légales</h2>
<p>Lotavis est un site gratuit, tenu à titre non professionnel par Hugo. Contact :
<a href="mailto:contact@lotavis.fr">contact@lotavis.fr</a>.</p>
<p>Son identité a été communiquée à l'hébergeur, comme le permet l'article 1-1 de la loi n° 2004-575 du 21 juin 2004.</p>
<p>Hébergeur : GitHub, Inc., 88 Colin P. Kelly Jr. Street, San Francisco, CA 94107, États-Unis,
<a href="https://github.com/contact" target="_blank" rel="noopener">github.com/contact ↗</a>.</p>"""
A_PROPOS = A_PROPOS.replace("MENTIONS", MENTIONS if IDENTITE_CHEZ_GITHUB else
                            "<p>Les mentions légales complètes seront ajoutées sur cette page.</p>")


if __name__ == "__main__":
    main()
