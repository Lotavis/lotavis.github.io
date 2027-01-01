#!/usr/bin/env python3
"""Lotavis — dessin des pages département (accord de Hugo le 29/12/2026, 16:18), selon docs/DESIGN.md.

site_gen.py écrit le contenu ; ce fichier l'habille : bande de date, frise, gestes, reste replié. Aucun chiffre n'est calculé
ici, sauf le temps restant. Vérification : outils/verifier_dessin.py compare chaque fiche avant et après.
"""
from __future__ import annotations

import html
import re
from collections import Counter
from datetime import date

from bs4 import BeautifulSoup

from carte_france import FRANCE, HAUTEUR, HAUTEUR_PARIS, PARIS

HORIZON = 12
MOIS_COURT = ["JAN", "FÉV", "MAR", "AVR", "MAI", "JUIN", "JUIL", "AOÛT", "SEPT", "OCT", "NOV", "DÉC"]
MOIS_LONG = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
             "novembre", "décembre"]
MIN_FRISE = 3       # une frise d'une ou deux barres ne dit rien de plus que la fiche, et la repousse vers le bas

CSS = """
@font-face{font-family:Barlow;font-weight:400;font-display:swap;src:url(polices/barlow-400-normal.fr.woff2) format("woff2")}
@font-face{font-family:Barlow;font-weight:600;font-display:swap;src:url(polices/barlow-600-normal.fr.woff2) format("woff2")}
@font-face{font-family:"Barlow Condensed";font-weight:700;font-display:swap;src:url(polices/barlow-condensed-700-normal.fr.woff2) format("woff2")}
:root{--papier:#F4F1EA;--encre:#161513;--jaune:#FFD400;--rouge:#D6311F;--gris:#57524a;--mono:ui-monospace,Menlo,Consolas,monospace;--trait:2px solid var(--encre)}
@media(prefers-color-scheme:dark){:root{--papier:#161513;--encre:#F4F1EA;--gris:#b3ad9f}}
*{box-sizing:border-box}[hidden]{display:none!important}
body{margin:0;background:var(--papier);color:var(--encre);font:400 17px/1.5 Barlow,sans-serif;overflow-wrap:anywhere}
a{color:inherit}
a:focus-visible,summary:focus-visible,input:focus-visible,button:focus-visible{outline:3px solid var(--jaune);outline-offset:2px;box-shadow:0 0 0 2px var(--encre)}
.saut{position:absolute;left:-999px}.saut:focus{left:8px;top:8px;background:var(--papier);padding:8px 12px;z-index:9}
.t,h1,h2,h3{font-family:"Barlow Condensed",sans-serif;font-weight:700;text-transform:uppercase;letter-spacing:.01em}
header,main,footer{max-width:880px;margin:0 auto;padding:0 20px}
header{display:flex;flex-wrap:wrap;align-items:center;gap:2px 24px;padding-top:12px;padding-bottom:8px;border-bottom:var(--trait)}
.logo{font-size:30px;line-height:1;text-decoration:none;display:flex;align-items:center;gap:8px}
.logo i{display:block;width:14px;height:26px;background:var(--jaune);border:var(--trait)}
header nav{display:flex;flex-wrap:wrap;gap:0 18px;font-weight:600;font-size:16px}
header nav a{display:inline-block;padding:7px 0;text-decoration:none}header nav a:hover{text-decoration:underline}
header nav [aria-current]{box-shadow:inset 0 -3px var(--jaune)}
.fil ol{list-style:none;margin:6px 0 0;padding:0;display:flex;flex-wrap:wrap;font-size:15px;color:var(--gris)}
.fil li{padding:4px 0}.fil li+li:before{content:"›";margin:0 8px}
h1{font-size:42px;line-height:1;margin:8px 0 10px}h1 i{font-style:normal;display:inline-block}h1 span{display:block;font-size:26px;line-height:1.1;margin-top:4px}
h2{font-size:26px;line-height:1.05;margin:38px 0 8px}
.lead{font-size:18px;line-height:1.42;margin:0 0 6px;max-width:64ch}
.preuve,.note,.sous{font-size:14px;color:var(--gris);max-width:76ch}.preuve{margin:0 0 16px}main>.preuve,main>.note{max-width:none}p,li,dd,summary,.legende span,h2{text-wrap:pretty}
.aide{border-left:6px solid var(--jaune);padding:2px 0 2px 12px;margin:14px 0;max-width:72ch}

/* Deux listes, deux gestes : prévenir avant l'annonce, ou répondre maintenant */
.listes{display:flex;margin:0 0 16px;border:var(--trait)}
.listes>*{flex:1 1 0;padding:8px 10px;text-decoration:none;font-weight:600;font-size:16px;line-height:1.2}
.listes>*+*{border-left:var(--trait)}.listes b{font:700 22px/1 "Barlow Condensed",sans-serif;margin-right:4px}
.listes [aria-current]{background:var(--encre);color:var(--papier)}.listes a:hover{background:var(--jaune);color:#161513}

/* 1. La frise */
.frise{display:grid;grid-auto-flow:column;grid-auto-columns:1fr;border:var(--trait)}
.frise>*{display:flex;flex-direction:column;justify-content:flex-end;text-decoration:none;height:124px;border-left:var(--trait)}
.frise>*:first-child{border-left:0}
.frise .barre{background:var(--encre);width:calc(100% - 10px);max-width:72px;margin:0 auto;border:var(--trait);border-bottom:0}
.frise .tot{font-size:22px;line-height:1;text-align:center;padding:4px 0 3px}
.frise .mois{font-size:16px;line-height:1;text-align:center;padding:6px 0 5px;border-top:var(--trait)}
.frise .an{display:block;font:400 12px/1 var(--mono);margin-top:3px;color:var(--gris)}
.frise .proche .barre{background:var(--jaune)}.frise .urgent .barre{background:var(--rouge)}
.frise .vide{color:var(--gris)}.frise .vide .tot{font-size:17px}
.frise a:hover .mois,.frise a:focus-visible .mois{background:var(--jaune);color:#161513}
.frise a:hover .an{color:#161513}
.legende{display:flex;flex-wrap:wrap;gap:2px 16px;font-size:14px;color:var(--gris);margin:6px 0 0}
.legende .k:before{content:"";display:inline-block;width:12px;height:12px;border:var(--trait);margin-right:6px;vertical-align:-1px}
.legende .r:before{background:var(--rouge)}.legende .j:before{background:var(--jaune)}.legende .n:before{background:var(--encre)}
main:has(#petits:checked) .planning,main:has(#petits:checked) h3 small{display:none}

.outil{margin:16px 0 0}.outil label{display:flex;align-items:center;gap:12px;border:var(--trait);padding:9px 12px;cursor:pointer;line-height:1.3}
.outil input{appearance:none;-webkit-appearance:none;width:22px;height:22px;margin:0;border:var(--trait);border-radius:0;background:transparent;display:grid;place-content:center;flex:none}
.outil input:checked{background:var(--jaune)}.outil input:checked:before{content:"";width:14px;height:14px;background:#161513;clip-path:polygon(14% 44%,0 60%,40% 100%,100% 18%,84% 4%,38% 68%)}
@media(forced-colors:active){.outil input{appearance:auto;-webkit-appearance:auto}.outil input:checked:before{content:none}}
.outil small{display:block}

/* 2. La fiche « étiquette » */
h3{font-size:26px;line-height:1;margin:28px 0 0;padding-bottom:6px;border-bottom:var(--trait);display:flex;flex-wrap:wrap;
justify-content:space-between;align-items:baseline;gap:2px 12px;scroll-margin-top:10px}
h3 small{font:400 14px/1.2 Barlow,sans-serif;text-transform:none;letter-spacing:0;color:var(--gris)}
ul.fiches{list-style:none;margin:0;padding:0}
.c{display:grid;grid-template-columns:104px minmax(0,1fr);border:var(--trait);margin:14px 0 0}
.eph{border-right:var(--trait);display:flex;flex-direction:column;align-items:center;padding:14px 4px 12px;text-align:center;background:var(--encre);color:var(--papier)}
.eph .fin{font-size:12px;line-height:1.15;font-weight:600;text-transform:uppercase;letter-spacing:.04em;margin-bottom:6px}
.eph .m{font-size:38px;line-height:.9}.eph .a{font-size:22px;line-height:1;margin-top:4px}
.eph .dans{font-size:14px;line-height:1.2;margin-top:10px;font-weight:600}
.proche>.eph{background:var(--jaune);color:#161513}.urgent>.eph{background:var(--rouge);color:#fff}
.corps{padding:12px 14px 14px;min-width:0}
.quoi{font-weight:600;font-size:19px;line-height:1.26;margin:0 0 4px}
.qui{margin:0 0 10px;color:var(--gris);font-size:16px;line-height:1.35}
.faits{display:flex;flex-wrap:wrap;gap:6px 30px;margin:0 0 10px}.faits dt{font-size:13px;color:var(--gris);line-height:1.3}
.faits dd{margin:0;font:700 25px/1.1 "Barlow Condensed",sans-serif}
.faits dd small{display:block;font:400 15px/1.3 Barlow,sans-serif}
.petit{display:inline-block;border:var(--trait);padding:1px 7px;font:600 14px/1.3 Barlow,sans-serif;margin-top:4px}
.jauge{display:flex;align-items:center;gap:10px;margin:0 0 10px;font-size:16px;line-height:1.25}
.jauge svg{display:block;height:22px;width:98px;flex:none}
.jauge .p{fill:var(--encre);stroke:var(--encre)}.jauge .v{fill:none;stroke:var(--encre)}
.tag{display:block;border-left:2px solid var(--gris);padding:0 0 0 10px;margin:0 0 7px;font-size:15px;line-height:1.35;color:var(--gris)}
.tag.fort{border-left:6px solid var(--encre);padding-left:8px;color:var(--encre);font-weight:600}
.tag.agir{border:var(--trait);background:var(--jaune);color:#161513;padding:7px 10px}
.avis .eph .m{font-size:32px}.avis .eph .a{font-size:19px}.eph small{font-size:12px;line-height:1.2;margin-top:8px;text-wrap:wrap}
.travaux{margin:0 0 10px;font-size:16px}.travaux .dit{color:var(--gris);font-size:14px}
.tag.lot{border:0;padding:0;margin:2px 0 0;color:var(--encre);font-weight:600;font-size:17px;line-height:1.3}.tag.lot b{display:block}
.faits .rien dd small{font-size:16px;margin-top:3px}.faits .long dd{font:600 17px/1.3 Barlow,sans-serif}
.ref{font:400 13px/1.4 var(--mono);color:var(--gris);margin:0 0 10px}
.c .note{margin:0 0 7px}
.gestes{display:flex;flex-wrap:wrap;gap:8px}
.gestes a,.copier{display:inline-block;border:var(--trait);padding:10px 14px;font:600 16px/1.25 Barlow,sans-serif;text-decoration:none;text-align:center;white-space:nowrap}
.gestes a.un{background:var(--encre);color:var(--papier)}.gestes a:hover{background:var(--jaune);color:#161513}
.copier{background:none;color:inherit;cursor:pointer;margin-right:12px}
.source{font-size:14px;line-height:1.4;color:var(--gris);margin:8px 0 0}
details>summary{cursor:pointer;font-weight:600;text-decoration:underline;text-underline-offset:3px;padding:8px 0}
.prep{margin-top:6px}.prep[open]{padding-bottom:4px}.prep>summary{font-size:16px}.prep>summary small{display:inline-block;width:100%;text-decoration:none;padding-left:18px;font-weight:400;font-size:14px;color:var(--gris)}
.prep .actions{margin-top:8px;font-size:15px}.prep .msg{border-top:1px solid var(--gris);margin-top:8px}.rappel{font-size:15px;margin:8px 0 0}.gestes+.note{margin-top:10px}#rappel{scroll-margin-top:90px}#rappel:target{border-left:6px solid var(--jaune);padding-left:12px}
.modele{white-space:pre-wrap;font-size:15px;border:1px dashed var(--gris);padding:12px;margin:6px 0 10px}
.c.lots .fiches .c{border-width:2px 0 0;grid-template-columns:minmax(0,1fr)}
.lots .fiches .eph{border-right:0;padding:7px 0;background:none!important;color:inherit!important}.lots .fiches .corps{padding:4px 0 12px}
.eph.ligne,.lots .fiches .eph{flex-direction:row;align-items:baseline;gap:7px;text-align:left}
.lots .fiches .eph>*{margin:0;font-size:16px}.lots .fiches .eph .dans{margin-left:auto}
ul.liens{list-style:none;margin:0;padding:0;border-top:var(--trait)}
ul.liens a{display:block;padding:10px 0;border-bottom:1px solid var(--gris);text-decoration:none}ul.liens a:hover{background:var(--jaune);color:#161513}
footer{border-top:var(--trait);margin-top:38px;padding-top:12px;padding-bottom:30px;font-size:14px;color:var(--gris)}
footer a{display:inline-block;padding:6px 0;margin-right:16px}
.btn{display:inline-block;border:var(--trait);background:var(--encre);color:var(--papier);padding:10px 14px;font-weight:600;font-size:16px;line-height:1.25;text-decoration:none}.btn:hover{background:var(--jaune);color:#161513}
@media(max-width:560px){header,main,footer{padding-left:16px;padding-right:16px}
.fil li+li+li:last-child{display:none}
h1{font-size:33px;margin:4px 0 7px}h1 span{font-size:22px;margin-top:2px}.lead{font-size:17px;line-height:1.38}.preuve{margin-bottom:7px}.listes{margin-bottom:11px}.outil{margin-top:11px}h3{margin-top:24px}
.c{grid-template-columns:minmax(0,1fr)}
.eph{flex-direction:row;align-items:baseline;gap:7px;border-right:0;border-bottom:var(--trait);padding:8px 14px 7px;text-align:left}
.eph .fin{margin:0;font-size:13px}.eph .m,.eph .a{font-size:27px;line-height:1;margin:0}.eph .dans{margin:0 0 0 auto;font-size:15px}.eph{flex-wrap:wrap}.eph .m,.eph .a{white-space:nowrap}.avis .eph .m{font-size:27px}.avis .eph .a{font-size:20px}.eph small{flex:1 0 100%;margin:0;font-size:13px}
.frise>*{height:96px}.frise .barre{width:calc(100% - 4px);max-width:72px}.frise .tot{font-size:18px}.frise .mois{font-size:13px}.frise .an{display:none}
.gestes a{flex:1 1 auto;white-space:normal;overflow-wrap:anywhere;min-width:0}.avis .faits{display:grid;grid-template-columns:1fr 1fr;gap:10px 16px}.avis .faits .long{grid-column:1/-1}}
/* Imprimé, souvent sans les fonds : tout en noir sur blanc. Le noir passe après les couleurs de nuit. */
@media print{:root{--papier:#fff;--encre:#000;--gris:#333}header nav,.outil,.listes,.planning,.legende,.prep,ul.liens{display:none}.c{break-inside:avoid}
.c>.eph,.c.proche>.eph,.c.urgent>.eph,.gestes a.un,.tag.agir{background:none;color:#000}h2,h3{break-after:avoid}
.avis .prep{display:block}.avis .prep>summary{display:none}.avis .prep::details-content{content-visibility:visible}}
"""


# Demandé par tous les regards extérieurs du 29/12/2026 : « qui est derrière, et pourquoi c'est gratuit ? »
QUI = ' <a href="a-propos.html#qui">Qui fait Lotavis, et pourquoi c’est gratuit</a>'
# Deux regards extérieurs du 31/12/2026 : le rappel d'agenda est « tout en bas de la page, après toutes les fiches ». Le lien y descend.
RAPPEL_HAUT = '. <a href="#rappel">Un rappel d’agenda pour revenir</a>'


def rang(an: int, mois: int) -> int:
    """Mois entre ce mois-ci et le mois de fin. La règle unique : frise, bloc date et texte."""
    t = date.today()
    return (an - t.year) * 12 + mois - t.month


def classe(n: int) -> str:
    return "urgent" if n < 3 else "proche" if n < 6 else ""


def silhouettes(offres: int) -> str:
    dessin = "".join(
        f'<g class="{"p" if i < offres else "v"}" stroke-width="2" transform="translate({i * 22} 0)"><circle cx="9" cy="6" r="4.5"/>'
        '<path d="M1.5 23v-4a7.5 7.5 0 0 1 15 0v4z"/></g>' for i in range(5))
    return f'<svg viewBox="0 0 108 24" aria-hidden="true">{dessin}</svg>'


def fin_de(li) -> tuple[int, int]:
    """(année, mois) écrits sur la fiche : « vers 10/2027 »."""
    dd = next(d.dd for d in li.select(".faits > div") if d.dt.get_text() == "Fin estimée")
    m, a = re.search(r"(\d\d)/(\d{4})", dd.get_text()).groups()
    return int(a), int(m)


def morceau(html: str):
    return BeautifulSoup(html, "html.parser")


def etiquette_date(fins: list, autre: str = "") -> str:
    (a, m), (a2, m2) = min(fins), max(fins)
    n, n2 = rang(a, m), rang(a2, m2)
    suite = f' <span class="dans">dans {n} mois{autre}</span>' if n == n2 else f' <span class="dans">puis jusqu\'à {MOIS_LONG[m2 - 1]} {a2}</span>'
    return (f'<div class="eph"><span class="fin">Fin estimée</span> <span class="m t">{MOIS_COURT[m - 1]}</span> '
            f'<span class="a t">{a}</span>{suite}</div>')


def marquer_longs(li) -> None:
    """Une adresse ou une phrase ne s'écrit pas comme un chiffre : au-delà de 30 signes, taille du texte. Vu le 30/12/2026 en
    regardant les 451 hauts de page : des lieux sur six lignes en gros caractères serrés."""
    for d in li.select(".faits > div"):
        gros = "".join(x if isinstance(x, str) else "" if x.name == "small" else x.get_text() for x in d.dd.children)
        if len(" ".join(gros.split())) > 30:
            d["class"] = [*d.get("class", []), "long"]


def habiller(li) -> None:
    """Une fiche du site → une fiche « étiquette ». Aucun texte n'est perdu : ce qui sert après l'appel est replié."""
    dedans = li.select_one("ul.fiches")
    fins = [fin_de(x) for x in dedans.select("li.c")] if dedans else [fin_de(li)]
    li["class"] = [*li["class"], *([classe(rang(*min(fins)))] if classe(rang(*min(fins))) else [])]
    if dedans:
        for x in dedans.select("li.c"):
            habiller(x)
    autre = ""
    for tag in [t for t in li.select(".tag") if t.find_parent("li") is li]:
        texte = tag.get_text()
        if re.match(r"Se termine dans \d+ mois$", texte):     # le bloc date le dit, avec la seule règle de calcul
            tag.decompose()
        elif d := re.search(r"fin en \d\d/\d{4} ou (\d\d/\d{4})", texte):
            autre = f", ou en {d.group(1)}"
        elif o := re.match(r"(\d+)( seule)? entreprises? avai", texte):
            li.select_one(".faits").insert_after(morceau(f'<p class="jauge">{silhouettes(int(o.group(1)))}<span>{texte}</span></p>'))
            tag.decompose()
        elif re.match(r"Moins de [\d\s]+€ par an$", texte):      # le montant par an est écrit juste au-dessus
            li["data-petit"] = ""
            tag.decompose()
        elif texte.startswith("Déjà remis en concurrence"):
            tag["class"] = ["tag", "agir"]
    if not dedans:
        for d in li.select(".faits > div"):
            if d.dt.get_text() == "Fin estimée":
                d.decompose()
            elif d.dt.get_text() == "Montant, toute la durée":
                d.dt.string = "Montant total"
            elif (n := re.fullmatch(r"(\d+) mois", d.dd.get_text())) and int(n.group(1)) % 12 == 0:
                ans = int(n.group(1)) // 12
                d.dd.string = f"{ans} an{'s' if ans > 1 else ''}"
    if not dedans and (petit := next((d for d in li.select(".faits > div") if d.dt.get_text() == "Montant total"), None)) \
            and li.has_attr("data-petit"):
        petit.dd.append(morceau(' <span class="petit">Petit contrat</span>'))
    marquer_longs(li)
    # Le client ne sait pas s'il arrive trop tard : la fiche le dit quand la fin est à moins de 3 mois
    if "urgent" in li["class"] and not li.find_parent("li") and not re.search(r"Déjà remis|appel d'offres proche", li.get_text()):
        li.select_one(".faits, .qui").insert_after(morceau('<div class="tags"><span class="tag fort">Aucune annonce trouvée à ce jour : appelez dès maintenant</span></div>'))
    # Les gestes : appeler, écrire. Le reste (source, phrase à dire, message, adresse, rappel) sous une seule ligne à ouvrir.
    propres = lambda sel: [x for x in li.select(sel) if x.find_parent("li") is li]
    gestes = next(iter(propres(".actions.contact")), None)
    if gestes:
        gestes["class"] = ["gestes"]
        for i, a in enumerate(gestes.find_all("a")):
            a["class"] = ["un"] if i == 0 and not li.select_one(":scope > .tags .agir") else []
            if a["href"].startswith("mailto:"):
                a.string = "E-mail prêt à compléter"
    a_ranger = [x for x in li.find_all(["p", "div", "details"], recursive=False)
                if set(x.get("class", [])) & {"source", "msg", "actions", "rappel"}]
    seul = next((x for x in a_ranger if x.get_text().startswith("Cet acheteur a une autre fiche")), None)
    if seul:
        a_ranger.remove(seul)
        seul.string = "Cet acheteur a une autre fiche sur cette page : un seul appel suffit."
    titres = [x.summary.get_text() for x in a_ranger if x.name == "details"]
    dit = [("que dire", any("Que dire" in t for t in titres)), ("message prêt", any("message prêt" in t for t in titres)),
           ("rappel", any("rappel" in x.get("class", []) for x in a_ranger)), ("source du contact", bool(gestes) and not seul)]
    noms = [n for n, oui in dit if oui] or ["adresse de l'acheteur"]
    if a_ranger:
        tete = (noms[0].capitalize() if len(noms) == 1 else
                f'{"Joindre l’acheteur" if not gestes else "Préparer l’appel" if gestes.select_one("a[href^=tel]") else "Préparer l’e-mail"}<small>{", ".join(noms).capitalize()}</small>')
        prep = morceau(f'<details class="prep"><summary>{tete}</summary></details>')
        # regard extérieur (29/12, électricien) : « les conseils sont cachés sous deux ouvertures, je risque d'appeler sans les lire »
        dire = lambda x: x.name == "details" and "Que dire" in x.summary.get_text()
        for x in sorted(a_ranger, key=lambda x: not dire(x)):
            if dire(x):
                x["open"] = ""
            prep.details.append(x.extract())
        li.append(prep)
    corps = morceau('<div class="corps"></div>')
    for x in list(li.children):
        corps.div.append(x.extract())
    li.append(morceau(etiquette_date(fins, autre)))
    li.append(corps)


def frise(fins: list, ancres: set, n_gros: int) -> str:
    par_rang = Counter(rang(*f) for f in fins)
    t, maxi, cases, vus = date.today(), max(par_rang.values()), [], set()
    for i in range(min(par_rang), max(HORIZON, max(par_rang)) + 1):
        an, mo = t.year + (t.month - 1 + i) // 12, (t.month - 1 + i) % 12 + 1
        n = par_rang.get(i, 0)
        mois = f'<span class="mois t">{MOIS_COURT[mo - 1]}<span class="an">{an}</span></span>'
        if not n:
            cases.append(f'<span class="vide"><span class="tot t">0</span>{mois}</span>')
            continue
        vus.add(classe(i))
        cible = f"m-{an}-{mo:02d}" if (an, mo) in ancres else "gros"
        cases.append(f'<a class="{classe(i)}" href="#{cible}" aria-label="{MOIS_LONG[mo - 1]} {an} : {n} contrat{"s" if n > 1 else ""}">'
                     f'<span class="tot t">{n}</span><span class="barre" style="height:{round(8 + 40 * n / maxi)}px"></span>{mois}</a>')
    legende = "".join(f'<span class="k {c}">{txt}</span>' for cl, c, txt in (
        ("urgent", "r", "moins de 3 mois"), ("proche", "j", "moins de 6 mois"), ("", "n", "6 mois et plus")) if cl in vus) if vus != {""} else ""
    ans = {t.year + (t.month - 1 + i) // 12 for i in range(min(par_rang), max(HORIZON, max(par_rang)) + 1)}
    annee = f", {ans.pop()}" if len(ans) == 1 else ""
    tout = n_gros == len(fins)
    grands = (f', {"tous des" if tout else f"dont {n_gros}"} <a href="#gros">gros marché{"s" if n_gros > 1 or tout else ""}</a>' if n_gros and not tout else "")
    return (f'<div class="planning"><nav class="frise" aria-label="Contrats qui se terminent, mois par mois">{"".join(cases)}</nav>'
            f'<p class="legende"><span>Contrats par mois de fin{annee}{grands}. Touchez un mois pour y aller.</span>{legende}</p></div>')


def urgence(jours: int) -> str:
    """Appels d'offres : le temps de préparer une réponse, pas des mois. Rouge à une semaine, jaune à trois."""
    return "urgent" if jours <= 7 else "proche" if jours <= 21 else ""


def habiller_avis(li) -> None:
    """Un appel d'offres → la même étiquette : le jour limite et l'heure en tête, le lot du lecteur juste sous le titre."""
    case = next(d for d in li.select(".faits > div") if re.search(r"avant le$|aujourd'hui$", d.dt.get_text()))
    j, m, a, reste = re.match(r"(\d\d)/(\d\d)/(\d{4})(.*)", case.dd.decode_contents(), re.S).groups()
    jours = (date(int(a), int(m), int(j)) - date.today()).days
    # une liste d'entreprises ouverte jusqu'en 2031 (26-113122) s'affichait « 18 SEPT, dans 1721 jours »
    an = f" {a}" if jours > 330 else ""
    compte = "" if jours > 365 else f' data-jour="{a}-{m}-{j}"'      # le script de la page recompte les jours
    dans = f"dans plus de {jours // 365} an{'s' if jours >= 730 else ''}" if jours > 365 else "aujourd'hui" if jours == 0 else "demain" if jours == 1 else f"dans {jours} jours"
    heure = re.sub(r"^,? ?(?=à|heure|avant)", "", reste.partition("<small>")[0]).strip()
    precision = "".join(f"<small>{x}</small>" for x in re.findall(r"<small>(.*?)</small>", reste))
    titre = "Répondre" if "Répondre" in case.dt.get_text() else "Candidater"
    if urgence(jours):
        li["class"] = [*li["class"], urgence(jours)]
    li["class"] = [*li["class"], "avis"]
    case.decompose()
    for d in li.select(".faits > div"):        # « Montant : l'avis n'en donne pas » : une ligne de texte, pas un chiffre
        if d.dd.get_text() == "L'avis n'en donne pas":
            d["class"] = ["rien"]
    marquer_longs(li)
    for t in li.select(".tag"):                # une visite obligatoire sans date compte autant qu'avec une date
        if t.get_text().startswith("Visite du site obligatoire"):
            t["class"] = ["tag", "fort"]
    if not li.select(".faits > div"):
        li.select_one(".faits").decompose()
    gestes = li.select_one(".actions")
    if gestes:
        gestes["class"] = ["gestes"]
        for i, x in enumerate(gestes.find_all("a")):
            x["class"] = ["un"] if i == 0 else []
    ranger = [x for x in li.find_all("p", recursive=False) if x.get_text().startswith("Référence de l'acheteur") and "se télécharge" not in x.get_text()
              or "source" in x.get("class", [])]
    if ranger:
        a_contact = any(x.select_one('a[href^="tel:"], a[href^="mailto:"]') for x in ranger)
        a_ref = any("Référence" in x.get_text() for x in ranger)
        noms = [n for n, oui in (("contact", a_contact), ("référence", a_ref)) if oui]
        prep = morceau(f'<details class="prep"><summary>Une question sur ce marché ?<small>{", ".join(noms).capitalize()}</small></summary></details>'
                       if noms else '<details class="prep"><summary>Une question sur ce marché ?</summary></details>')
        for x in ranger:
            prep.details.append(x.extract())
        li.append(prep)
    corps = morceau('<div class="corps"></div>')
    for x in list(li.children):
        corps.div.append(x.extract())
    li.append(morceau(f'<div class="eph"><span class="fin">{titre} avant le</span> <span class="m t">{int(j)} {MOIS_COURT[int(m) - 1]}{an}</span> '
                      f'<span class="a t">{heure}</span> <span class="dans"{compte}>{dans}</span>{precision}</div>'))
    li.append(corps)


def transformer_avis(s) -> None:
    main = s.main
    fiches = main.select("li.c")
    for li in fiches:
        habiller_avis(li)
    metier, dep = re.match(r"(.+?) : appels d'offres ouverts — (.+)", main.h1.get_text()).groups()
    main.h1.clear()
    main.h1.append(morceau(f"{metier} — <i>{dep}</i><span>Appels d'offres ouverts</span>"))
    lead = main.select_one(".lead")
    n = int(re.match(r"\d+", lead.get_text()).group(0))
    vers = next((a for p in main.select(".aide") for a in p.select("a") if re.fullmatch(r"\d+ contrats? d'entretien", a.get_text())), None)
    listes, suite = '<nav class="listes" aria-label="Les deux listes">', ""
    if vers:
        k = vers.get_text().split()[0]
        listes += f'<a href="{vers["href"]}"><b>{k}</b>à renouveler</a>'
        vers.find_parent("p").decompose()
        # regard extérieur (29/12, profil 2) : « à renouveler par qui ? J'ai dû cliquer pour comprendre »
        suite = '<p class="note">« À renouveler » : des contrats d\'entretien tenus par d\'autres, bientôt finis. À préparer avant l\'annonce.</p>'
    listes += f'<span aria-current="page"><b>{n}</b>appel{"s" if n > 1 else ""} d\'offres</span></nav>'
    lead.insert_after(morceau(listes + suite))
    for x in lead.find_all(string=re.compile("Pour un autre, la visite")):
        x.replace_with(x.replace("Pour un autre, la visite", "Pour un autre marché, la visite"))
    preuve = main.select_one(".preuve").extract()
    preuve.string = f"Gratuit, sans inscription. Bulletin officiel (BOAMP), {re.search(r'[0-9/]{10}', preuve.get_text()).group(0)}."
    preuve.append(BeautifulSoup(QUI + (RAPPEL_HAUT if main.select_one("#rappel") else ""), "html.parser"))
    lead.insert_after(preuve)


def transformer(page: str) -> str:
    """La page département écrite par site_gen.py → la même, dans le dessin de Lotavis. Lève une erreur si un repère manque."""
    s = morceau(page)
    main = s.main
    ouverts = "appels d'offres ouverts" in main.h1.get_text()
    if not main.select_one("li.c"):         # rien dans ce département : le titre et les liens, sans liste
        metier, quoi, dep = re.match(r"(.+?) : (.+?) — (.+)", main.h1.get_text()).groups()
        main.h1.clear()
        main.h1.append(morceau(f"{metier} — <i>{dep}</i><span>{quoi[0].upper() + quoi[1:]}</span>"))
    elif ouverts:
        transformer_avis(s)
    else:
        transformer_fin(s)
    s.select_one("a.brand").replace_with(morceau('<a class="logo t" href="./"><i></i>Lotavis</a>'))
    s.style.string = CSS
    assert len(main.select(".eph")) == len(main.select("li.c")), "une fiche sans date"
    return str(s)


def transformer_fin(s) -> None:
    main = s.main
    fiches = [li for li in main.select("li.c") if not li.select_one("ul.fiches")]
    fins = [fin_de(li) for li in fiches]
    gros = main.select_one("#gros")
    fins_gros = [fin_de(li) for li in gros.find_next("ul", class_="fiches").select("li.c") if not li.select_one("ul.fiches")] if gros else []
    for li in [x for x in main.select("li.c") if x.find_parent("li") is None]:
        habiller(li)
    ancres = set()
    for h in main.select("h3[data-mois]"):
        nom, an = h.get_text().split()
        mo = MOIS_LONG.index(nom) + 1
        ancres.add((int(an), mo))
        h["id"] = f"m-{an}-{mo:02d}"
        ici, bas = fins.count((int(an), mo)) - fins_gros.count((int(an), mo)), fins_gros.count((int(an), mo))
        h.append(morceau(f'<small>{ici} contrat{"s" if ici > 1 else ""}{f" et {bas} en gros marchés, plus bas" if bas else ""}</small>'))
    metier, dep = re.match(r"(.+?) : contrats publics à renouveler — (.+)", main.h1.get_text()).groups()
    main.h1.clear()
    main.h1.append(morceau(f"{metier} — <i>{dep}</i><span>Contrats publics à renouveler</span>"))
    lead = main.select_one(".lead")
    vers = next((a for a in lead.select("a") if re.fullmatch(r"\d+ appels? d'offres", a.get_text())), None)
    n = len(fiches)
    avec_frise = n >= MIN_FRISE and len(set(fins)) > 1       # tout finit le même mois : une seule barre n'apprend rien
    listes = f'<nav class="listes" aria-label="Les deux listes"><span aria-current="page"><b>{n}</b>à renouveler</span>'
    if vers:
        k = vers.get_text().split()[0]
        listes += f'<a href="{vers["href"]}"><b>{k}</b>appel{"s" if int(k) > 1 else ""} d\'offres</a>'
        texte = re.sub(r" Pour répondre dès maintenant, à d'autres travaux : <a [^>]*>[^<]*</a>\.", "", lead.decode_contents())
        assert texte != lead.decode_contents(), "lien vers les appels d'offres"
        lead.clear()
        lead.append(morceau(texte))
    # le nombre d'acheteurs et les gros marchés sont dits par la frise et les titres de mois
    if avec_frise:
        texte = re.sub(r" chez \d+ acheteurs publics", "", lead.decode_contents())
        texte = re.sub(r" Parmi eux, .*?en bas de page</a>\.", "", texte)
        lead.clear()
        lead.append(morceau(texte))
    lead.insert_after(morceau(listes + "</nav>"))
    preuve = main.select_one(".preuve").extract()
    preuve.string = f"Gratuit, sans inscription. Données de l'État, {re.search(r'[0-9/]{10}', preuve.get_text()).group(0)}."
    preuve.append(BeautifulSoup(QUI + (RAPPEL_HAUT if main.select_one("#rappel") else ""), "html.parser"))
    lead.insert_after(preuve)
    if case := main.select_one(".outil.petits label span"):
        k = re.search(r"\((\d+) sur (\d+)\)", case.get_text())
        seuil = re.search(r"moins de ([\d\s]+€) par an", case.get_text()).group(1)
        reste = case.small.extract()
        case.clear()
        case.append(morceau(f"<b>Moins de {seuil} par an</b> ({k.group(1)} sur {k.group(2)})"))
        case.append(reste)
    if avec_frise:
        main.select_one(".listes").insert_after(morceau(frise(fins, ancres, len(fins_gros))))


# Pages métier : la carte de France, avec les vrais contours (carte_france.py). Jusqu'au 30/12/2026 c'était une grille de carreaux :
# Hugo ne reconnaissait pas la France. Paris et sa couronne, trop petits pour le doigt, sont redessinés en grand sous la carte.
OUTRE_MER = ["971", "972", "973", "974", "976"]
PALIERS = [(1, 2), (3, 5), (6, 10), (11, None)]

CSS_CARTE = """
.carte{--p1:#ded8c9;--p2:#a59b84;--p3:#57524a;--p4:#161513;max-width:600px;margin:14px 0 0}
.carte svg{display:block;width:100%;height:auto}
.carte path{fill:var(--p);stroke:var(--papier);stroke-width:3;stroke-linejoin:round}.carte .p0 path{fill:var(--papier);stroke:var(--gris);stroke-width:2}
.carte text{font:700 32px/1 "Barlow Condensed",sans-serif;text-anchor:middle;dominant-baseline:central;fill:currentColor;pointer-events:none;stroke:var(--p);stroke-width:7;stroke-linejoin:round;paint-order:stroke}.carte .p0 text{stroke:var(--papier)}
.carte svg a{background:none;cursor:pointer}.carte svg a:hover path{fill:var(--jaune);stroke:var(--encre)}.carte svg a:hover text{fill:#161513;stroke:var(--jaune)}
.zoom{display:flex;gap:18px;align-items:flex-end;margin-top:10px}.zoom>div:first-child{flex:none;width:132px}.zoom p{margin:0 0 6px;font-size:14px;line-height:1.25;color:var(--gris)}
.mer{display:flex;flex-wrap:wrap;gap:4px}
.mer a{width:44px;height:44px;display:flex;align-items:center;justify-content:center;font:700 19px/1 "Barlow Condensed",sans-serif;text-decoration:none;border:2px solid var(--p)}
.p0{--p:var(--gris);color:var(--gris);border-width:1px!important}
.p1{--p:var(--p1);background:var(--p);color:var(--encre)}.p2{--p:var(--p2);background:var(--p);color:var(--encre)}
.p3{--p:var(--p3);background:var(--p);color:var(--papier)}.p4{--p:var(--p4);background:var(--p);color:var(--papier)}
@media(prefers-color-scheme:dark){.carte,.paliers{--p1:#4a463d!important;--p2:#726b5e!important;--p3:#b3ad9f!important;--p4:#F4F1EA!important}}
.mer a:hover{background:var(--jaune);color:#161513;border-color:var(--encre)}
/* une recherche tapée remplace la carte par ses résultats, juste dessous */
main:has(#q:not(:placeholder-shown)) .bloc-carte{display:none}
/* recherche sans résultat : la note « Aucun contrat » dessous se lisait comme sa réponse (regard extérieur du 30/12) */
#rien:not([hidden])~.aide{display:none}main:has(#q:not(:placeholder-shown)):not(:has(.deps .vide:not([hidden]))) .deps~.aide:not(#rien){display:none}
.paliers{--p1:#ded8c9;--p2:#a59b84;--p3:#57524a;--p4:#161513;display:flex;flex-wrap:wrap;gap:2px 14px;font-size:14px;color:var(--gris);margin:10px 0 0}
.paliers i{display:inline-block;width:14px;height:14px;margin-right:6px;vertical-align:-2px;border:1px solid var(--gris)}
.outil input[type=search]{width:100%;height:auto;border:var(--trait);border-radius:0;background:none;color:inherit;font:400 17px/1.3 Barlow,sans-serif;padding:11px 12px;-webkit-appearance:none;appearance:none}
.outil input::placeholder{color:var(--gris);opacity:1}
.outil label.saut{border:0;padding:0}
.deps{list-style:none;margin:12px 0 0;padding:0;border-top:var(--trait);columns:2;column-gap:28px}
.deps li{break-inside:avoid;border-bottom:1px solid var(--gris)}
.deps a{display:flex;justify-content:space-between;align-items:baseline;gap:10px;padding:9px 0;text-decoration:none}.deps a:hover{background:var(--jaune);color:#161513}
.deps b{display:inline-block;min-width:38px;font:700 21px/1 "Barlow Condensed",sans-serif}
.deps span{display:flex;align-items:baseline;flex:1 1 auto;white-space:nowrap}.deps b{flex:none}.deps em{font-style:normal;font-size:15px;line-height:1.25;color:var(--gris);text-align:right;flex:0 1 auto;max-width:58%}.deps a:hover em{color:#161513}.deps em i{font-style:normal;white-space:nowrap}
@media(max-width:560px){.deps{columns:1}.carte text{font-size:34px}}
@media(max-width:360px){.deps span{white-space:normal;min-width:0}}
@media print{.carte,.paliers{display:none}}
"""


def palier(n: int) -> int:
    return next((i for i, (bas, haut) in enumerate(PALIERS, 1) if n >= bas and (haut is None or n <= haut)), 0)


def transformer_metier(page: str) -> str:
    """La page d'un métier (choix du département) → la même, avec la carte. Lève une erreur si un repère manque."""
    s = morceau(page)
    main = s.main
    liste = main.select_one("ul.deps")
    liens = {}
    for li in liste.select("li"):
        code = li.b.get_text()
        assert code not in liens, f"département {code} écrit deux fois"
        liens[code] = (li.a["href"], 0 if li.get("class") else int(li.em.get_text().split()[0]), li.span.get_text()[len(code):], li.em.get_text())

    def lien(code: str, dedans: str) -> str:
        href, n, nom, texte = liens[code]
        return f'<a class="p{palier(n)}" href="{href}" tabindex="-1"><title>{html.escape(nom)} : {texte}</title>{dedans}</a>'

    def case(code: str) -> str:
        href, n, nom, texte = liens[code]
        return f'<a class="p{palier(n)}" href="{href}" tabindex="-1" title="{html.escape(nom)} : {texte}">{code}</a>'

    def trace(contours: dict, haut: int, large: int, muets: tuple = ()) -> str:
        # les départements sans contrat en dernier : leur trait fin passe par-dessus celui des voisins
        ordre = sorted(contours, key=lambda c: palier(liens[c][1]) == 0)
        # sur la grande carte, Paris et sa couronne mènent au dessin agrandi : le doigt tombait sur le voisin (regard extérieur du 30/12)
        grand = lambda c: f'<a class="p{palier(liens[c][1])}" href="#couronne" tabindex="-1"><title>Voir Paris et sa couronne en grand</title><path d="{contours[c][0]}"/></a>'
        return (f'<svg viewBox="-3 -3 {large + 6} {haut + 6}">' + "".join(
            grand(c) if c in muets else lien(c, f'<path d="{contours[c][0]}"/><text x="{contours[c][1]}" y="{contours[c][2]}">{c}</text>')
            for c in ordre) + "</svg>")

    assert set(FRANCE) <= set(liens), sorted(set(FRANCE) - set(liens))
    mer = OUTRE_MER + sorted(c for c, l in liens.items() if re.search(r"\d", l[3]) and c not in FRANCE and c not in OUTRE_MER)
    mot = "contrat" if "à renouveler" in main.h1.get_text() else "marché"
    legende = "".join(f'<span><i class="p{i}"></i>{bas}{f" à {haut}" if haut else " et plus"}</span>' for i, (bas, haut) in enumerate(PALIERS, 1))
    # la liste dessous dit la même chose au clavier et aux lecteurs d'écran : la carte ne les fait pas passer deux fois
    carte = (f'<div class="bloc-carte" aria-hidden="true"><p class="paliers"><span>Nombre de {mot}s :</span><span><i></i>aucun</span>{legende}</p>'
             f'<div class="carte">{trace(FRANCE, HAUTEUR, 1000, tuple(PARIS))}<div class="zoom"><div class="paris" id="couronne"><p>Paris et sa couronne</p>'
             f'{trace(PARIS, HAUTEUR_PARIS, 235)}</div><div><p>Outre-mer</p><div class="mer">{"".join(map(case, mer))}</div></div></div></div></div>')
    outil = main.select_one(".outil")
    outil.insert_after(morceau(carte))
    outil.input["placeholder"] = "Ville, code postal ou département"     # l'ancien texte était coupé à 375 px
    if (aide := main.select_one(".aide")) and "plusieurs départements" in aide.get_text():
        aide["class"] = "note"          # sous la carte : elle la repoussait vers le bas
        main.select_one(".bloc-carte").insert_after(aide.extract())

    metier, quoi = main.h1.get_text().split(" : ")
    main.h1.clear()
    main.h1.append(morceau(f"{metier}<span>{quoi[0].upper() + quoi[1:]}</span>"))
    autre = main.find_all("a", string=re.compile("voir aussi"))[-1]
    fin = mot == "contrat"
    ici = '<span aria-current="page">Contrats à renouveler</span>' if fin else '<span aria-current="page">Appels d\'offres ouverts</span>'
    la = f'<a href="{autre["href"]}">{"Appels d" + chr(39) + "offres ouverts" if fin else "Contrats à renouveler"}</a>'
    n_ici, n_la = re.match(r"\d[\d\s]*", main.select_one(".lead").get_text()).group(0).strip(), autre["data-n"]
    ici, la = ici.replace(">", f"><b>{n_ici}</b>", 1), la.replace(">", f"><b>{n_la}</b>", 1)
    if fin:         # regard extérieur du 29/12 (profil 4) : « à renouveler par qui ? », rien ne disait à quoi sert la page
        main.select_one(".lead").string = ("Ces contrats d'entretien sont tenus par d'autres entreprises et finissent dans les 12 mois. "
                                           "Présentez-vous avant que l'annonce paraisse. Choisissez votre département.")
    autre.find_parent("p").decompose()
    maj = re.search(r"Dernière mise à jour : ([0-9/]{10})", s.footer.get_text()).group(1)
    main.select_one(".lead").insert_after(morceau(
        f'<p class="preuve">Gratuit, sans inscription. Mis à jour le {maj}.{QUI}</p><nav class="listes" aria-label="Les deux listes">{ici + la if fin else la + ici}</nav>'))
    s.select_one("a.brand").replace_with(morceau('<a class="logo t" href="./"><i></i>Lotavis</a>'))
    s.style.string = CSS + CSS_CARTE
    return str(s)


# L'accueil et les pages de texte (29/12/2026).
DESSINS = {     # traits droits, sans émoji : ampoule en éclair, radiateur, toit, rouleau, porte
    "electricite": "M18 3 7 18h8l-2 11 12-16h-8z",
    "cvc": "M4 7h24v17H4zM10 7v17M16 7v17M22 7v17M8 24v5M24 24v5",
    "couverture": "M2 17 16 5l14 12M7 14v14h18V14M22 10V4h4v9",
    "peinture": "M4 4h19v8H4zM23 8h5v8H14v4M11 20h6v9h-6z",
    "menuiserie": "M7 3h18v26H7zM3 29h26M20 15v5M12 8h8v4h-8z",
}

CSS_ACCUEIL = """
.choix{display:grid;grid-template-columns:1fr 1fr auto;gap:10px;align-items:end;border:var(--trait);padding:14px;margin:16px 0 8px}
.choix label{display:block;font-weight:600;font-size:15px;margin-bottom:4px}
.choix select{width:100%;border:var(--trait);border-radius:0;background:var(--papier);color:var(--encre);font:400 17px/1.3 Barlow,sans-serif;padding:10px 34px 10px 10px;min-height:46px;-webkit-appearance:none;appearance:none;background-image:linear-gradient(45deg,transparent 50%,var(--encre) 50%),linear-gradient(135deg,var(--encre) 50%,transparent 50%);background-size:7px 7px;background-position:right 18px center,right 11px center;background-repeat:no-repeat}
main h1{margin-top:16px}
.choix .btn,.suite .btn{font-family:Barlow,sans-serif;border-color:var(--encre);background:var(--jaune);color:#161513;font-size:17px;padding:11px 18px;border-radius:0;cursor:pointer}
.choix .btn:hover,.suite .btn:hover{background:var(--encre);color:var(--papier)}
select:focus-visible{outline:3px solid var(--jaune);outline-offset:2px;box-shadow:0 0 0 2px var(--encre)}
.metiers{list-style:none;margin:12px 0 0;padding:0;border-top:var(--trait)}
.metiers a{display:flex;align-items:center;gap:14px;padding:10px 0;border-bottom:1px solid var(--gris);text-decoration:none}
.metiers a:hover{background:var(--jaune);color:#161513}.metiers a:hover span{color:#161513}
.metiers svg{width:30px;height:30px;flex:none;fill:none;stroke:currentColor;stroke-width:2.4;stroke-linejoin:miter}
.metiers b{font:700 24px/1.05 "Barlow Condensed",sans-serif;text-transform:uppercase;flex:1}.metiers span{font-size:16px;color:var(--gris);white-space:nowrap}
.pays .frise>*{height:124px}
@media(max-width:560px){.choix{grid-template-columns:1fr;padding:12px}.metiers b{font-size:22px}.pays .frise>*{height:96px}.pays .frise .mois{font-size:12px}.metiers a{gap:11px}}
@media print{.choix{display:none}}
"""
CSS_TEXTE = """
main p,main li{max-width:68ch}main h1{max-width:22ch}
h2{display:flex;gap:12px;align-items:baseline;scroll-margin-top:10px;margin-top:32px}
h2 .no{flex:none;background:var(--jaune);color:#161513;border:var(--trait);min-width:38px;text-align:center;padding:3px 4px 1px;line-height:1}
main ul:not(.liens){padding-left:20px}main li{margin-bottom:6px}li::marker{color:var(--gris)}
main .btn{margin-top:6px}.fil li{margin:0}
"""


def haut(s) -> None:
    s.select_one("a.brand").replace_with(morceau('<a class="logo t" href="./"><i></i>Lotavis</a>'))


def transformer_accueil(page: str) -> str:
    """L'accueil : le choix, les mois à venir dans tout le pays, deux vraies fiches, les métiers. Lève une erreur si un repère manque."""
    s = morceau(page)
    main = s.main
    for li in [x for x in main.select("li.c") if x.find_parent("li") is None]:
        habiller(li)
    for a in main.select(".metiers a"):
        cle = re.fullmatch(r"(?:fin|ouverts)-(\w+)\.html", a["href"]).group(1)
        a.i.replace_with(morceau(f'<svg viewBox="0 0 32 32" aria-hidden="true"><path d="{DESSINS[cle]}"/></svg>'))
    pays = main.select_one("[data-mois]")
    mois = {tuple(map(int, x.split(":")[0].split("-"))): int(x.split(":")[1]) for x in pays["data-mois"].split(",")}
    total = int(re.search(r"\(([\d\s]+)\)", main.select_one("#renouveler").get_text()).group(1).replace("\u202f", ""))
    assert sum(mois.values()) == total, "la frise et le total ne disent pas le même nombre"
    par_rang, t, maxi, cases = {rang(*m): n for m, n in mois.items()}, date.today(), max(mois.values()), []
    for i in range(min(par_rang), max(par_rang) + 1):
        an, mo, n = t.year + (t.month - 1 + i) // 12, (t.month - 1 + i) % 12 + 1, par_rang.get(i, 0)
        cases.append(f'<span class="{classe(i)}"><span class="tot t">{n}</span><span class="barre" style="height:{round(4 + 44 * n / maxi)}px"></span>'
                     f'<span class="mois t">{MOIS_COURT[mo - 1]}<span class="an">{an}</span></span></span>')
    dit = ", ".join(f"{MOIS_LONG[m - 1]} {a} : {n}" for (a, m), n in sorted(mois.items()))
    couleurs = {classe(i) for i, n in par_rang.items() if n}
    legende = "".join(f'<span class="k {c}">{x}</span>' for cl, c, x in (("urgent", "r", "moins de 3 mois"), ("proche", "j", "moins de 6 mois"),
                                                                        ("", "n", "6 mois et plus")) if cl in couleurs)
    main.select_one("#go").find_next_sibling("p").insert_after(morceau(
        f'<h2>Le planning des contrats qui finissent</h2><div class="pays"><div class="frise" role="img" aria-label="Contrats qui se terminent, par mois. {dit}.">'
        f'{"".join(cases)}</div><p class="legende"><span>Nombre de contrats d\'entretien par mois de fin, toute la France, cinq métiers. Ceux qui finissent dans moins de deux mois n\'y sont pas : l\'appel d\'offres est en général déjà paru.</span>{legende}</p></div>'))
    del pays["data-mois"]
    main.select_one("p > a.btn").parent["class"] = "suite"
    haut(s)
    s.style.string = CSS + CSS_ACCUEIL
    return str(s)


def transformer_texte(page: str) -> str:
    """Guide, réponse, à propos, page introuvable : le même texte ; les étapes numérotées portent leur numéro en étiquette."""
    s = morceau(page.replace("« ", "«\u00a0").replace(" »", "\u00a0»"))
    for h in s.main.select("h2"):
        if n := re.match(r"(\d+)\. ", h.get_text()):
            h.contents[0].replace_with(h.contents[0][n.end():])
            h.insert(0, morceau(f'<span class="no">{n.group(1)}</span> '))
    haut(s)
    s.style.string = CSS + CSS_TEXTE
    return str(s)
