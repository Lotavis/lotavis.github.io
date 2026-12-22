"""Nom lisible des acheteurs qui signent leurs avis d'un sigle (« UG 02 », « 63 CHU », « SGCD53 », « ANSM. »).

Contrôle n° 26 (22/12/2026) : un artisan ne reconnaît pas « UG 02 » ; c'est l'UGECAM d'Aquitaine. Environ 95 avis
sur 471 signent d'un sigle. On lit le nom au répertoire SIRENE (API publique recherche-entreprises, gratuite),
à partir du SIRET écrit dans l'avis. Pièges vus sur 8 avis avant d'écrire ce fichier :
- nom abrégé par SIRENE (« UNION GEST ETS CAISSE ASSUR MALAD AQUITA ») : le sigle long (« UGECAM D'AQUITAINE ») est meilleur ;
- nom sans lieu (« CENTRE HOSPITALIER UNIVERSITAIRE (CHU) ») : on ajoute la commune de l'établissement ;
- SIRET de facturation (« SERVICES DE L'ETAT POUR LA FACTURATION ELECTRONIQUE ») : ce n'est pas l'acheteur, on garde le sigle.
Sortie : out/noms_acheteurs.json {siret: {"nom": str|None, "verifie_le": date}}. Un SIRET vu il y a moins de 30 jours
n'est pas redemandé.
"""
from __future__ import annotations

import glob
import json
import re
import time
import urllib.request
from datetime import date, timedelta
from pathlib import Path

ICI = Path(__file__).parent
SORTIE = ICI / "out" / "noms_acheteurs.json"
API = "https://recherche-entreprises.api.gouv.fr/search?q={}"
GENERIQUES = re.compile(r"^(CENTRE HOSPITALIER( UNIVERSITAIRE| REGIONAL( UNIVERSITAIRE)?| INTERCOMMUNAL)?|CHU|CHR|CHRU|"
                        r"CENTRE COMMUNAL D'ACTION SOCIALE|COMMUNE|MAIRIE|OFFICE PUBLIC DE L'HABITAT|UNIVERSITE)$")
PAS_ACHETEUR = re.compile(r"FACTURATION|CHORUS")


def sigle_seul(nom: str) -> bool:
    """« UG 02 », « SDIS 29 », « 63 CHU », « ANSM. », « SCB.. » : six lettres au plus, ou un point final."""
    nom = (nom or "").strip()
    # contrôle n° 29 : « DI Bordeaux » (ministère de la Justice), « CPAM AM », « SID Nord-Ouest » : un sigle en tête,
    # trois mots au plus.
    return bool(nom) and (len(re.sub(r"[^A-Za-zÀ-ÿ]", "", nom)) <= 6 or nom.endswith(".")
                          or _sigle_et_lieu(nom))


_CONNUS = {"CHU", "CHR", "CHD", "CH", "CCI", "CMA", "EFS", "GIP", "SPL", "SEM", "SCI", "EPD", "IMT", "DIR", "DISP",
           "CNRS", "SDIS", "ENSA", "ENSTA", "CROUS", "GRAND", "VILLE", "SGAMI", "EHPAD", "SAEM", "RATP", "CHRU", "DIRM",
           "CPAM", "CGSS", "ASNR"}


def _sigle_et_lieu(nom: str) -> bool:
    """Deux mots : un sigle peu connu suivi d'un lieu (« DI Bordeaux », « SID Nord-Ouest »), ou deux sigles
    (« CPAM AM »). « VILLE DE NANTES », « CHU ANGERS » se lisent déjà : on n'y touche pas."""
    m = re.fullmatch(r"([A-Z]{2,4})\s+(\S+)", nom)
    if not m:
        return False
    return m.group(1) not in _CONNUS or bool(re.fullmatch(r"[A-Z]{1,3}", m.group(2)))


def siret_avis(donnees, feuilles) -> str | None:
    for chemin, v in feuilles(donnees):
        v = (v or "").replace(" ", "")
        if re.search(r"(organisme/codeIdentificationNational|organisme/siret|PartyLegalEntity/cbc:CompanyID(/#text)?)$",
                     chemin) and re.fullmatch(r"\d{14}", v):
            return v
    return None


def nom_sirene(siret: str) -> str | None:
    req = urllib.request.Request(API.format(siret), headers={"User-Agent": "Mozilla/5.0 (verification de noms)"})
    for essai in range(3):
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                res = json.load(r).get("results") or []
            break
        except Exception:
            time.sleep(2 + 3 * essai)
    else:
        raise RuntimeError("API indisponible")
    u = next((x for x in res if x.get("siren") == siret[:9]), None)
    if not u:
        return None
    complet = (u.get("nom_complet") or "").strip()
    if PAS_ACHETEUR.search(complet):
        return None
    sigle = (u.get("sigle") or "").strip()
    nom = sigle if len(sigle.split()) >= 2 and len(re.sub(r"[^A-Z]", "", sigle)) >= 8 \
        else re.sub(r"\s*\([^)]*\)\s*$", "", complet)
    etab = next((e for e in u.get("matching_etablissements") or [] if e.get("siret") == siret), None) or {}
    commune = (etab.get("libelle_commune") or "").strip()
    if commune and GENERIQUES.match(nom):
        nom = f"{nom} DE {commune}"
    return nom or None


def main() -> None:
    import sys
    sys.path.insert(0, str(ICI))
    from site_gen import _feuilles
    connus = json.loads(SORTIE.read_text()) if SORTIE.exists() else {}
    limite = (date.today() - timedelta(days=30)).isoformat()
    a_voir = {}
    for f in sorted(glob.glob(str(ICI / "out" / "*-20??-??-??.json"))):
        try:
            avis = json.load(open(f))
        except ValueError:
            continue
        for a in avis if isinstance(avis, list) else []:
            if not isinstance(a, dict) or not sigle_seul(a.get("nomacheteur") or ""):
                continue
            d = a.get("donnees")
            try:
                d = json.loads(d) if isinstance(d, str) else (d or {})
            except ValueError:
                continue
            s = siret_avis(d, _feuilles)
            if s and (s not in connus or connus[s]["verifie_le"] < limite):
                a_voir[s] = a.get("nomacheteur")
    for s in sorted(a_voir):
        try:
            connus[s] = {"nom": nom_sirene(s), "verifie_le": date.today().isoformat()}
        except RuntimeError:
            continue
        time.sleep(0.25)
    SORTIE.write_text(json.dumps(connus, ensure_ascii=False, indent=1, sort_keys=True))
    print(f"{len(a_voir)} SIRET demandés, {len(connus)} connus -> {SORTIE}")


if __name__ == "__main__":
    main()
