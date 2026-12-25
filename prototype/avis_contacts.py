#!/usr/bin/env python3
"""Lotavis — téléphone et e-mail de service écrits par l'acheteur dans ses propres appels d'offres.

Regard extérieur du 25/12/2026 (Drôme) : « un message prêt et personne à qui l'envoyer ». 189 acheteurs, 512 fiches sur
928 n'avaient ni téléphone ni e-mail dans l'annuaire de l'administration : offices HLM, hôpitaux, caisses, préfectures.
On cherche leurs avis du BOAMP par leur SIRET, sur deux ans, et on garde le contact le plus souvent écrit.
Les avis d'attribution sont laissés de côté : l'adresse y est parfois celle de l'entreprise retenue ou du tribunal.

Ce script n'est pas lancé chaque jour : il écrit contacts_avis.json, relu ligne par ligne avant l'envoi.
Usage : python3 avis_contacts.py
"""
from __future__ import annotations

import collections
import json
import re
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import fetch
import site_gen

ICI = Path(__file__).parent
DEPUIS = "2025-01-01"
# Lus le 25/12/2026 : le SIRET est cité dans l'avis d'un autre, ou l'acheteur a un service des marchés par site.
ECARTES = {
    "27140002000027",  # Caen la Mer Habitat : avis du GIP EPAU
    "31086359200013",  # SIDR (Réunion) : avis d'Habitat Dauphinois
    "71635013700031",  # SEMDAS : agit pour d'autres, un numéro par chantier
    "16000017000037",  # C2RMF : numéro du ministère de la Culture
    "26750045201928",  # AP-HP : un service par hôpital
    "18007003901803",  # INRAE : un service par centre
    "13002622200013",  # Institut Agro : quatre sites
    "13001235400010",  # DRIEAT : quatre numéros
    "90878042200014",  # société de l'Eurométropole de Metz : avis de Troyes Aube Habitat
    "18008904700070",  # Inria : un service par centre, l'avis de Grenoble donne l'e-mail de Bordeaux
}
# Un seul numéro à garder quand le plus fréquent n'est pas le bon : Erilia, 04 93 27 65 20 est à Nice, le siège à Marseille
TEL_LU = {"05881167000015": "04 91 18 45 44"}
# E-mail d'un autre organisme ou d'une entreprise, écrit dans l'avis à la place du bon
MELS_FAUX = {"dreets-hdf.direction@dreets.gouv.fr", "contactmarche@auvergnerhonealpes.fr", "contact@felixguilloux.fr"}


# Mots entiers : « march » seul prenait Mme Marchand pour un service (relecture du 25/12/2026)
SERVICE = re.compile(r"(?i)\b(?:achats?|march[ée]s?|commandes?|services?|directions?|d[ée]partements?|dpt|p[ôo]les?|cellules?|bureaux?|"
                     r"secr[ée]tariat|accueil|unit[ée]s?|plateforme|pfra|dacp|conservation|dstte|maire|pr[ée]sidente?|d[ée]l[ée]gu[ée]e? r\w+)\b"
                     r"|\bd\.n\.a|@|https?:|\d")


def noms_du_numero(avis: list, tel: str) -> list:
    """Noms écrits à côté de ce numéro dans les avis de l'acheteur, un par avis."""
    fin, vus = re.sub(r"\D", "", tel)[-9:], []

    def lire(o, a):
        if isinstance(o, dict):
            for nom, num in (("nomContact", "telContact"), ("contact", "tel"), ("correspondant", "tel"), ("cbc:Name", "cbc:Telephone")):
                n = re.sub(r"\D", "", re.sub(r"\(0\)", "", site_gen._texte(o.get(num)) or ""))
                if n[-9:] == fin and (x := (site_gen._texte(o.get(nom)) or "").strip()):
                    vus.append((a["idweb"], x))
            for v in o.values():
                lire(v, a)
        elif isinstance(o, list):
            for v in o:
                lire(v, a)

    for a in avis:
        lire(json.loads(a["donnees"]) if isinstance(a["donnees"], str) else a["donnees"], a)
    return [x for _, x in sorted(set(vus))]


def d_une_personne(noms: list, acheteur: str) -> bool:
    """Contrôle n° 58 : le numéro n'est écrit qu'à côté du nom d'une seule personne, jamais d'un service ni de l'organisme.
    Deux personnes différentes au même numéro : c'est celui d'un service."""
    plat = lambda t: set(re.findall(r"[a-z]{3,}", site_gen.sans_accent(t).lower()))
    if not noms or any(SERVICE.search(n) or (plat(n) and plat(n) <= plat(acheteur)) for n in noms):
        return False
    noms = [n for n in noms if plat(n)]      # « M. Ly » : trop court pour comparer, mais c'est une personne
    return not noms or bool(set.intersection(*(plat(n) for n in noms)))      # un mot commun à tous : la même personne


def chercher(siret: str) -> tuple:
    q = {"where": f'search(donnees,"{siret}") and dateparution>=date\'{DEPUIS}\' and nature="APPEL_OFFRE"',
         "order_by": "dateparution desc", "limit": 20, "select": "idweb,nomacheteur,dateparution,donnees"}
    return siret, fetch.lire(urllib.parse.urlencode(q))["results"]


def choisir(siret: str, avis: list) -> dict | None:
    lus = [(a, site_gen.contact_avis(a)) for a in avis]
    lus = [(a, c) for a, c in lus if c]
    if not lus:
        return None
    siens = {t for t in {c[0] for _, c in lus if c[0]} if d_une_personne(noms_du_numero(avis, t), avis[0]["nomacheteur"])}
    for t in sorted(siens):
        print(f"  numéro d'une personne écarté : {siret} {avis[0]['nomacheteur'][:40]} {sorted(set(noms_du_numero(avis, t)))}")
    lus = [(a, ("" if c[0] in siens else c[0], c[1])) for a, c in lus]
    lus = [(a, c) for a, c in lus if c[0] or c[1]]
    if not lus:
        return None
    tels = collections.Counter(c[0] for _, c in lus if c[0])      # à égalité, le plus récent : les avis arrivent triés
    mels = collections.Counter(c[1] for _, c in lus if c[1] and c[1] not in MELS_FAUX)
    tel = TEL_LU.get(siret) or (tels.most_common(1)[0][0] if tels else "")
    mel = mels.most_common(1)[0][0] if mels else ""
    # numéro et e-mail sortent du même avis, celui qui est cité : 13 e-mails venaient d'un autre (25/12/2026)
    avec = [(a, c) for a, c in lus if c[1] == mel] if mel else []
    choix = next((x for x in avec if x[1][0] == tel), None) or next((x for x in avec if x[1][0]), None) \
        or next((x for x in lus if (x[1][0] == tel if tel else mel and x[1][1] == mel)), None)
    if not choix:       # numéro de TEL_LU sorti des derniers avis, ou seul e-mail écarté
        print(f"  à relire : {siret}, aucun avis lu ne porte le contact retenu ({tel or 'aucun numéro'})")
        return None
    a, c = choix
    tel, mel = (c[0] or ""), (c[1] if c[1] not in MELS_FAUX else "")
    return {"telephone": tel or None, "courriel": mel or None, "idweb": a["idweb"], "paru": a["dateparution"],
            "nom": a["nomacheteur"], "vus": tels[tel] if tel else mels[mel]}


def main() -> None:
    noms = {}
    for c in json.loads((ICI / "out" / "echeances.json").read_text()):
        siret = c.get("acheteur_siret") or ""
        co = site_gen.coordonnees_annuaire(c) or {}
        if len(siret) == 14 and siret not in ECARTES and not co.get("telephone") and not co.get("courriel"):
            noms[siret] = c["acheteur"]
    with ThreadPoolExecutor(4) as x:
        trouves = {s: r for s, avis in x.map(chercher, sorted(noms)) if (r := choisir(s, avis))}
    (ICI / "contacts_avis.json").write_text(json.dumps(trouves, ensure_ascii=False, indent=1, sort_keys=True))
    for s, r in sorted(trouves.items()):
        print(f"{s} {noms[s][:48]} | {r['nom'][:40]} | {r['telephone']} {r['courriel']} ({r['vus']}×, {r['idweb']})")
    print(f"{len(noms)} acheteurs sans contact dans l'annuaire, {len(trouves)} trouvés dans un avis -> contacts_avis.json")


if __name__ == "__main__":
    main()
