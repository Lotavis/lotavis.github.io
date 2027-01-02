#!/usr/bin/env python3
"""Lotavis — repère les contrats publics d'entretien qui vont se terminer (donc être relancés).

Source : « Données essentielles de la commande publique consolidées (format tabulaire) »,
data.gouv.fr, Licence Ouverte 2.0. Lu à distance avec DuckDB (pas de téléchargement complet).

Usage : python echeances.py            → out/echeances.json
Dépendance : duckdb  (local : `uv run --with duckdb python echeances.py`)

Limites connues :
- la date de fin est une ESTIMATION (date de notification + durée déclarée) ;
- on ne garde que les contrats récurrents (entretien, maintenance, accords-cadres) :
  un chantier ponctuel n'est pas relancé ;
- le nom du titulaire n'est pas publié (certains sont des personnes physiques).
"""
from __future__ import annotations

import gzip
import html
import json
import re
import unicodedata
from collections import Counter
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path

import duckdb

from lieux import dep_cp

DEPS_CONNUS = set(json.loads((Path(__file__).parent / "deps.json").read_text()))
from metiers import controle_seul, MOTS_METIER, du_metier, hors_metier, plat as _plat

# Relances lues à la main sur boamp.fr, que le rapprochement automatique ne voit pas (titre codé, autre format).
# Chaque ligne : avis lu en entier, même acheteur (SIRET), même prestation, même zone.
RELANCES_LUES = {
    # SDIS de l'Hérault, douze lots de 2023 ramenés à 24 mois (avenant du 03/03/2025), puis réattribués en deux secteurs
    **{r_: ("202525M037", "2025-05-20", "Exploitation des installations de chauffage, ventilation, climatisation […] SDIS 34, lot 2 : secteur Est")
       for r_ in ("168853891073500", "168853891087400")},
    # contrôle n° 33 : lot 7 « Maintenance des groupes électrogènes - Régional » (SGAR ARA, 2023). Avis d'attribution
    # 26-75659 du 30/07/2026, « AC_GROUPES_ELEC_ARA_2026 », SIRET 17690000900034 : maintenance préventive et corrective
    # des groupes électrogènes des services de l'État en Auvergne-Rhône-Alpes, attribué le 01/06/2026. Lu le 22/12/2026.
    "20232023S2039900": ("26-75659", "2026-06-01",
                         "Maintenance préventive et corrective des groupes électrogènes des services de l'État "
                         "en Auvergne-Rhône-Alpes (AC_GROUPES_ELEC_ARA_2026)"),
    # Mesure du 22/12/2026 : 2 976 avis d'attribution (400 jours) croisés par SIREN de l'acheteur et mots de la
    # prestation, 37 rapprochements, lus un par un (lots et zones). 6 retenus ; écartés : autre zone (GHT 44 Ouest,
    # FILIERIS Ardèche-Gard-Hérault, Alsace secteur Nord), autre lot (CD 06 courants forts / courants faibles), même
    # contrat (Pitié 13A), Hôtel d'Alsace du Haut-Rhin dans « secteur Sud » : douteux, gardé.
    # 26-78477 : GHT 44 partie EST, 14 lots dont « Chauffage Ventilation Climatisation (Lot 502) » et « Peinture (lot 9) ».
    "20232023T3053600": ("26-78477", "2026-08-07", "Accords-cadres de travaux d'entretien et d'améliorations courantes "
                         "des hôpitaux et immeubles du GHT 44 pour sa partie EST, lot 502 CVC"),
    "20232023T3053500": ("26-78477", "2026-08-07", "Accords-cadres de travaux d'entretien et d'améliorations courantes "
                         "des hôpitaux et immeubles du GHT 44 pour sa partie EST, lot 9 Peinture"),
    # 26-52432 : même titre mot pour mot, même SEM, Dalkia, « débutera le 01/08/2026 jusqu'au 31 juillet 2027 ».
    "2023iM4hh2OIvT00": ("26-52432", "2026-05-29", "Contrat d'exploitation des installations de chauffage et d'eau "
                         "chaude sanitaire collectives et travaux annexes"),
    # 26-107797 : exploitation CVC, ECS, traitement d'eau et groupe électrogène de tout le SDIS 30 (« plusieurs lieux »),
    # qui reprend les deux groupements territoriaux de 2021.
    "202121F400000000": ("26-107797", "2026-11-07", "Marché d'exploitation et maintenance des installations ECS / "
                         "CVC, traitement d'eau et groupe électrogène pour le SDIS 30"),
    "202121F410000000": ("26-107797", "2026-11-07", "Marché d'exploitation et maintenance des installations ECS / "
                         "CVC, traitement d'eau et groupe électrogène pour le SDIS 30"),
    # Codes larges, avis lus le 24/12/2026.
    ("213401540", "202221030"): ("26-97275", "2026-10-09", "Contrat P2 de maintenance et d'exploitation et suivi sanitaire des "
                  "installations CVC et production d'ECS de la commune de Mauguio Carnon"),
    # la référence « 2023S00051 » désigne 53 acheteurs : elle retirait aussi France Télévisions, La Réunion (contrôle n° 65)
    ("200067981", "2023S00051"): ("26-109472", "2026-11-12", "Maintenance et exploitation des installations techniques des piscines "
                   "de Guingamp-Paimpol Agglomération"),
    "2023O4375A": ("26-98818", "2026-10-14", "Maintenance et exploitation d'installations techniques du Palais "
                   "Saint-Pierre (CVC, CFO, GTC)"),
}

# Contrat déjà réattribué, vu dans les DECP (contrôle n° 38 : Castelnaudary, SDIS 34). Le rapprochement automatique
# demande 70 % de mots communs ; un titre réécrit lui échappe. 222 fiches ayant un contrat plus récent du même acheteur
# et du même métier ont été lues une par une le 23/12/2026. {(SIREN, référence, signature): (nouveau, signé le, note)} :
# la date est dans la clé, « 20230 » désigne deux contrats différents à Rouen.
REATTRIBUES_LUS = {
    # Contrôle n° 54 : nouveau contrat « maintenance chauffage et climatisation », 60 mois, classé par la source sous le code
    # de l'électricité (09310000), que notre recherche de relances ne lit pas. Gardé avec doute : l'avis groupé
    # (26-34005, lot 5 Pyrénées-Atlantiques) ne nomme pas la commune.
    ("216401323", "2023S00002", "2023-08-02"): ("202642L01", "2026-07-07", "Bizanos, chauffage : 60 mois, autre entreprise"),
    # Contrôle n° 48 (24/12/2026)
    ("256300120", "2023PRESTAELEC00", "2023-09-25"): ("2026", "2026-03-10", "Transports clermontois, entretien électrique : avis 25-137317, même montant de 4 000 000 € sur 48 mois"),
    ("217806405", "20232023088", "2023-06-13"): ("20252024503", "2025-04-22", "Vélizy, électricité : 24-145135 et 25-45600, même relance que les lots 3 et 7 (contrôle n° 74)"),
    ("219505047", "2024004", "2023-12-22"): ("2024013", "2024-09-16", "Presles, installations électriques : même entreprise, 100 000 € (24-74215)"),
    ("225700012", "2023SA009500000", "2023-09-21"): ("2025A010", "2025-12-23", "Moselle, postes à haute tension (25-85228, 25-142874)"),
    ("273000018", "20235065XX", "2023-11-02"): ("2026546001XXXXXX", "2026-10-26", "Habitat du Gard, pompes à chaleur : 3 lots par agence, 48 mois"),
    ("260600309", "20232023-20", "2023-10-25"): ("20262026-14", "2026-11-02", "Cannes CCAS, climatisation : 48 mois, autre entreprise"),
    ("341246122", "2023XTuFZtL5T700", "2023-09-14"): ("20257WhUPGoAdf00", "2025-12-15", "CPRP, plomberie : reprise dans « CVC et plomberie » (25-95356)"),
    ("211100763", "170359569504900", "2023-12-22"): ("176848777043800", "2026-01-05", "Castelnaudary, toitures et chéneaux : 240 000 €, 48 mois, autre entreprise"),
    ("265703546", "2023tzma60000000", "2023-04-17"): ("20250000000470", "2025-12-23", "Moselle, hôpital de Jury : lot 3 « EPSM METZ JURY »"),
    ("211702998", "2023323180000", "2023-10-27"): ("2024324", "2024-10-15", "Rochefort, chaufferie bois et réseau de chaleur : même prestation, 48 mois"),
    ("210601050", "20236dpps0000000", "2023-11-17"): ("202508", "2025-06-24", "Roquefort-les-Pins, génie climatique : 48 mois, autre entreprise"),
    ("193322393", "2121866", "2023-10-31"): ("202614328T", "2026-05-05", "École de la magistrature, sites bordelais : lots 1 plomberie et 2 électricité"),
    ("215904210", "2023T00016", "2023-12-18"): ("2026S00009", "2026-02-26", "Mouvaux, toitures : programme 2026-2027, autre entreprise"),
    ("219740099", "20232023-214-2", "2023-04-05"): ("20262025-070-0", "2026-02-06", "Saint-André, complexes sportifs NON couverts (les couverts restent)"),
    ("215602608", "2022S00089", "2022-09-29"): ("2026S09748", "2026-12-11", "Vannes, groupe électrogène du stade de la Rabine (l'éclairage reste)"),
    ("219200466", "202397233100", "2023-10-17"): ("25", "2025-11-03", "Malakoff, lot 2 climatisation-ventilation (chauffage et chaudières murales restent)"),
    ("217300151", "20230000000072", "2023-10-23"): ("20260000000038", "2026-06-17", "Les Allues, parc olympique de Méribel : lot 3, 48 mois"),
    ("244400644", "2022040413MC", "2023-03-01"): ("2024121714MVA", "2025-06-13", "Saint-Nazaire agglomération : même prestation, autre entreprise"),
    ("264400524", "2022040413MC00", "2023-03-01"): ("2024121714MVA", "2025-06-13", "Saint-Nazaire CCAS : même prestation, autre entreprise"),
    ("214401846", "2022040413MC00", "2023-03-01"): ("2024121714MVA", "2025-06-13", "Saint-Nazaire ville : même groupement que l'agglomération et le CCAS"),
    # Recherche par titre du 29/12/2026 (`outils/relances_par_titre.py`) : relances parues avant 45 % de la durée ou sous un autre nom
    ("130001761", "2023130019488400", "2023-04-29"): ("24-1009", None, "DIR Méditerranée, projet InDiD : même objet relancé le 06/01/2024 sous le nom « DIRMED », 48 mois"),
    ("783595036", "2021E0UMexxWMQ00", "2021-11-30"): ("2023VLUbvwhupu00", "2023-07-27", "Port de Dunkerque, vidéo et réseaux : même accord-cadre, 60 mois, 2 500 000 € (23-13358)"),
    ("398729004", "2019CeSU7jUfea00", "2019-05-23"): ("2023113500", "2023-09-05", "Troyes Habitat, chauffage collectif : repris depuis le 01/07/2023 par le marché de Troyes Aube Habitat (23-29998), jusqu'en 2032"),
    ("215102120", "2023202309100", "2023-06-21"): ("2026202607", "2026-06-11", "Épernay, éclairage public : exploitation-maintenance, 60 mois"),
    ("212900245", "2023-03_EP100", "2023-03-17"): ("2024S00008", "2024-08-19", "Carhaix, éclairage public : entretien et maintenance, 48 mois, autre entreprise"),
    ("130025190", "2023170012066000", "2023-06-13"): ("2531141", "2024-08-12", "Compiègne, salles nobles : même titre, 48 mois (les logements restent)"),
    ("216704742", "2023-05-01-0100", "2023-07-20"): ("2024-07-01", "2024-10-30", "Soultz-sous-Forêts, éclairage public : 48 mois"),
    ("217605401", "20230", "2023-07-19"): ("26-40931", "2026-07-27", "Rouen, lot 12 peinture/tenture : lot 5 de la nouvelle consultation"),
    ("226300010", "2020M229", "2020-11-01"): ("26-91302", None, "Puy-de-Dôme, CVC lot 4 : « Lot 4 Maintenance CVC », clos le 22/10/2026"),
    ("283400497", "168853891061700", "2023-05-03"): ("202525M036", "2025-05-20", "SDIS 34, un des 10 lots de 2023 : 2 contrats (ouest, est) pour tout le département"),
    ("283400497", "168853891065700", "2023-05-03"): ("202525M036", "2025-05-20", "SDIS 34, un des 10 lots de 2023 : 2 contrats (ouest, est) pour tout le département"),
    ("283400497", "168853891079900", "2023-05-03"): ("202525M036", "2025-05-20", "SDIS 34, un des 10 lots de 2023 : 2 contrats (ouest, est) pour tout le département"),
    ("283400497", "168853891081500", "2023-05-03"): ("202525M036", "2025-05-20", "SDIS 34, un des 10 lots de 2023 : 2 contrats (ouest, est) pour tout le département"),
    ("283400497", "168853891067400", "2023-05-03"): ("202525M036", "2025-05-20", "SDIS 34, un des 10 lots de 2023 : 2 contrats (ouest, est) pour tout le département"),
    ("283400497", "168853891069400", "2023-05-03"): ("202525M036", "2025-05-20", "SDIS 34, un des 10 lots de 2023 : 2 contrats (ouest, est) pour tout le département"),
    ("283400497", "168853891071200", "2023-05-03"): ("202525M036", "2025-05-20", "SDIS 34, un des 10 lots de 2023 : 2 contrats (ouest, est) pour tout le département"),
    ("283400497", "168853891075200", "2023-05-03"): ("202525M036", "2025-05-20", "SDIS 34, un des 10 lots de 2023 : 2 contrats (ouest, est) pour tout le département"),
    ("283400497", "168853891076900", "2023-05-03"): ("202525M036", "2025-05-20", "SDIS 34, un des 10 lots de 2023 : 2 contrats (ouest, est) pour tout le département"),
    ("283400497", "168853891078300", "2023-05-03"): ("202525M036", "2025-05-20", "SDIS 34, un des 10 lots de 2023 : 2 contrats (ouest, est) pour tout le département"),
}
# Paires lues et écartées (« SIREN|référence|nouvelle référence signature »). Une paire nouvelle est écrite « à relire ».
REATTRIBUTIONS_ECARTEES = Path(__file__).parent / "reattributions_ecartees.json"

# Un même contrat publié par deux portails sous deux références (regard extérieur du 23/12/2026 : « erreur, ou deux
# contrats ? »). Paires lues dans la source : même acheteur, même entreprise (SIREN), même date, même durée, même
# prestation. {référence retirée: référence gardée} ; rien n'est retiré si la fiche gardée n'est pas là.
DOUBLONS_LUS = {
    "202210160060000": "2022101600600",     # Nord, lot 6 : 137 467 € depuis la version de septembre 2026
    "2023270510001": "20232705100",         # Essonne, gouttières : même entreprise, même jour, même durée
    "2401": "2024240101402",                # Roanne, patinoire et Nauticum : 1 434 054 € = 4/3 de 1 075 541 € (4 ans ou 3)
    "2022556028000000": "202255602802",     # Besançon CCAS, chauffage : 104 085 € depuis l'avenant de 2024
    "20235075XXXXXX00": "20235075XX",       # Habitat du Gard, photovoltaïque : 54 545 € depuis l'avenant de 2026
    "2022DALKIA01": "2023dalkia01",         # Aurec-sur-Loire : même signature ; ici la commune est saisie comme entreprise
    # L'Étang-la-Ville, éclairage : même entreprise, même jour, même objet ; 2023MP03 porte l'avenant de 2025.
    "2023olu3XiKhFs00": "2023MP03",
    "2022S00107": "2022088",                # Pyrénées-Atlantiques, secteur Ouest : 291 900 € à la signature des deux
    "2023OcJy5mY1Jb00": "2023ACBC01101",    # Roussillon Conflent, chauffage/climatisation : 120 000 €
    "2022c-Or6PLUUl00": "2022AOBAT0",       # Cœur d'Essonne, hors piscines : 2 064 798 € à la signature des deux
    "23": "2023230074",                     # Hautes-Pyrénées, lot 1 collèges : 615 838 € à l'attribution (23-118748)
    "2023050000000000": "2023-0500",        # Colombier-Saugnieu : 153 771 € et 213 771 €, « CPV » pour « CVC »
    "20230011101": "202300111",             # Vaucresson, génie climatique P2 : 189 711 € à la signature des deux
    "202223MP050200": "2023MP0500000002",   # Biot, lot 2 plomberie : 100 000 € (par an) et 400 000 € (4 ans)
    "202223MP050300": "2023MP0500000003",   # Biot, lot 3 peinture : idem
    "20232023-12": "2023S00027",            # Haut-Bugey, chauffage : même entreprise, signés les 17 et 18/07/2023
    "2023230140001200": "202323F014001",    # Antibes, chauffage : « 23F014 » des deux côtés, 322 574 € à l'attribution (23-73494)
    "VMC2025202411": "VMC20252024",         # Grand Sud Tarn-et-Garonne : même contrat sur deux portails, 25 000 € des deux côtés
    "2023202300": "202320230066",           # Gennevilliers, éclairage de sécurité : référence coupée, même jour, même titre
    "2023uaNnyLYS8t00": "202323MF10",       # Saint-Barthélemy, éclairage public : « 23MF10 » des deux côtés
}
# Paires lues et gardées toutes les deux (23/12/2026) : lots, secteurs ou prestations distincts.
DOUBLONS_ECARTES = {frozenset(p_) for p_ in (
    # Codes larges, lus le 24/12/2026 : lots du Nord, zones du CHR d'Orléans, secteurs d'Ekidom à Poitiers.
    ("2022101600800", "202210160100000"),
    ("2022101600800", "202210160090000"),
    ("2023S18060", "20232023S1800500"),
    ("2021L50002000000", "2021L50010000000"),
    ("2021L50002000000", "2021L50014000000"),
    ("2021L50001000000", "2021L50010000000"),
    ("2021L50001000000", "2021L50014000000"),
    ("2021L50010000000", "2021L50015000000"),
    ("2021L50012000000", "2021L50017000000"),
    ("2021L50012000000", "2021L50016000000"),
    ("2021L50015000000", "2021L50014000000"),
    ("2023K23022", "2023K2302101"), ("202309ACTVX1", "2023T00009"),       # lots 1 et 2 ; menuiserie alu et bois
    ("202300112", "20230011301"), ("202300112", "20230011400"),           # Vaucresson : P3, P3O, bons de commande
    ("202316_L01", "202316_L0300"), ("202316_L01", "202316_L0400"), ("202222374", "20222237300"),         # lots 1 et 3 ; communes différentes
    ("2023S23772", "20232023S2377000"), ("2023S23772", "20232023S2375200"),   # Lille : Littoral, Bassin minier, Métropole
    ("2023230074", "23"),   # Hautes-Pyrénées : 615 838 € (lot 1) et 463 310 € (lot non écrit) : doute, gardées
    ("202323POR3400", "202323DST3300"),     # Palavas : le port (24-3693) et la ville (24-3605)
    ("2023000112", "2023000112307702"),     # Terres de Loire : référence coupée, lots à 860 000 et 594 000 € suivis à part
    *(("202401", f"2024013{n}") for n in (1, 2, 5, 7, 8)),      # Valence : lots 1 à 8 du même marché, « 202401 » est le 3
)}

# Acheteur écrit dans l'avis quand la source nomme celui qui a passé le marché pour lui. Contrôle n° 67 : l'accord-cadre 23-147237 est
# passé « par l'AP-HM pour le compte du CHPA » (SIRET du CHPA dans l'avis) ; deux lots étaient à Marseille, trois à Aix.
_CHPA = ("Centre Hospitalier D Aix en Provence Pertuis (Chapp)", "20002932000013")
ACHETEURS_LUS = {("311844997", "2023S28904"): ("Union Immobilière des Organismes de Sécurité Sociale du Haut-Rhin", "31184499700016"),   # nom collé et coupé dans la source
                 ("261300081", "20240263"): _CHPA, ("261300081", "20240267"): _CHPA}

# Lieu lu dans l'avis BOAMP quand les données essentielles ne donnent que l'adresse du siège : {(SIREN, référence):
# département}. Contrôle n° 36 : les 93 contrats à code postal particulier (CEDEX) ont été lus, un seul est faux.
LIEUX_LUS = {("268000148", "20192019F2155100"): "62",    # CHU d'Amiens pour les hôpitaux de Montreuil et d'Hesdin (regard extérieur du 29/12)
             ("183400084", "2560176"): "34",                    # sites de Montpellier et de Nîmes ; la source écrit 66, le lot de Perpignan
             ("775688229", "202323R028000028"): "38",            # Saint-Martin-d'Hères ; la source donne le siège, en Seine-et-Marne
             ("200014926", "24IRV02LOT02"): "49",       # lot 2, Maine-et-Loire (24-31920)
             
    # Valence (24-111838) : la source écrit l'adresse de l'acheteur ; les lots 2 à 8 sont des hôpitaux d'Ardèche
    ("262600133", "20240132"): "07", ("262600133", "20240133"): "07", ("262600133", "20240134"): "07",
    ("262600133", "20240135"): "07", ("262600133", "20240136"): "07", ("262600133", "20240137"): "07", ("262600133", "20240138"): "07",
    # Regard extérieur du 28/12 : « rien ne dit quels immeubles du Rhône ». La source écrit 69 pour tous les lots de la direction
    # Auvergne-Rhône-Alpes et Île-de-France ; secteurs lus dans les attributions 767524, 767329, 768319 et 767094-2023 (TED)
    ("058811670", "202319800"): "38",
    ("058811670", "2023198600"): "78",
    ("058811670", "20231981000"): "95",
    ("058811670", "2023198900"): "93",
    ("058811670", "2023198700"): "91",
    ("058811670", "2023198800"): "92",
    ("058811670", "2023200500"): "75",
    ("058811670", "20232001000"): "95",
    ("058811670", "2023200600"): "78",
    ("058811670", "2023200700"): "91",
    ("058811670", "2023200900"): "93",
    ("058811670", "2023200800"): "92",
    ("058811670", "2023199800"): "92",
    ("058811670", "2023199500"): "75",
    ("058811670", "20231991000"): "95",
    ("058811670", "2023199700"): "91",
    ("058811670", "202319900"): "78",
    ("058811670", "2023199900"): "93",
    ("058811670", "2023200100"): "38",
    ("058811670", "20232011000"): "95",
    ("058811670", "2023201600"): "78",
    ("058811670", "2023201500"): "75",
    ("058811670", "2023201700"): "91",
    ("058811670", "2023201800"): "92",
    ("058811670", "2023201900"): "93",
    ("130022478", "20232023S1367200"): "31",      # CCI Occitanie, lot 1 : toute la région sauf 12 et 48, siège à Blagnac (23-67535)
    ("130022478", "20232023S1367400"): "12",      # CCI Occitanie, lot 2 : Aveyron et Lozère, pas l'Ariège (23-67535, contrôle n° 59)
    # Contrôle n° 48 : la source écrit 56 pour quatre lots de l'accord Bretagne ; le titre nomme le département.
    ("173500018", "2023130019055000"): "22",
    ("173500018", "2023130019053100"): "29",
    ("173500018", "2023130019068100"): "35",
    ("174400002", "20232023S2480200"): "35",
    ("305918732", "2023jsj5i0000000"): "90",    # Neolia : « Territoire de Belfort et Haute-Saône », la source dit 67
    ("775615511", "20232023-03100"): "88",      # Carsat Nord-Est, lot 2 : agences d'Épinal et Saint-Dié (23-127170)
}

# Contrôle n° 37 (Sénat) : relances publiées au BOAMP que la comparaison des titres ne voit pas. 196 paires lues le
# 23/12/2026 sur le texte des avis : {(SIREN, référence): (avis, sûr)}. Avis clos : contrat retiré. Avis ouvert : signalé.
RELANCES_BOAMP_LUES = {
    # Ronchin, VMC et climatisations : mêmes bâtiments, mêmes lots 2 et 3, réponse avant le 05/02/2027 (lu le 31/12/2026)
    ("215905076", "2023S00017"): ("26-125670", True), ("215905076", "2023S00018"): ("26-125670", True),
    ("217604750", "2019CHAUFFAGE00"): ("26-61329", True),        # Franqueville-Saint-Pierre : tous les bâtiments, réponses closes le 23/07/2026
    # Chartres et Dreux, groupes électrogènes : même titre, publié par le GHT d'Eure-et-Loir, réponse avant le 07/01/2027 (lu le 29/12/2026)
    ("262800048", "202323113900"): ("26-113497", True),
    # Corse, électricité, arrondissement d'Ajaccio : lot 1 de 26-69549, attribué (26-120879) ; avis au nom d'un autre SIREN, 172000051
    ("172010001", "2023130018798000"): ("26-69549", True), ("172010001", "2023130018784800"): ("26-69549", True),
    # Contrôle n° 63 (28/12/2026) : relancés bien avant la moitié de leur durée. SDIS de la Marne, plomberie, lots 7 et 8 : je
    # l'avais écarté à tort, le nouveau contrat est signé (2024_S_0002). Compiègne : même objet, logements et locaux techniques.
    ("285100012", "2022_S_0019_0700"): ("24-15273", True), ("285100012", "2022_S_0019_0800"): ("24-15273", True),
    ("130025190", "2023170012075100"): ("24-38576", True), ("130025190", "2023170012066000"): ("24-68662", True),
    # Lecture d'avance du 26/12/2026 (contrats qui entrent d'ici au 09/02/2027), sur le texte entier des avis
    ("227900016", "2024240240000002"): ("26-53695", True),   # Deux-Sèvres, secteur Gâtine
    ("269710414", "2023S00712"): ("26-112415", True),   # GHT Guadeloupe, plomberie : Beauperthuy
    ("269710414", "2023S00713"): ("26-112415", True),   # Jacques Salin
    ("269710414", "2023S00714"): ("26-112415", True),   # Sainte-Marie
    ("210103131", "2025SCE_2025CV"): ("26-81764", True),   # Prévessin-Moëns, chauffage des sites communaux
    ("482741071", "2025T00526"): ("26-51335", True),   # Plaine Commune Habitat, plomberie hors logements vacants
    # Plaine Commune Habitat, peinture et sols, tout le patrimoine : les cinq déclarations des trois lots
    **{("482741071", f"2025T000{n:02}"): ("26-46073", True) for n in (8, 10, 12, 13, 14)},
    # Contrôle n° 55 : lot 13A, chauffage de la Pitié-Salpêtrière, relancé 3 mois après la signature (« 13A CVC (PSL) »). Seul
    # contrat dont la relance paraît avant le délai du code, sur 930.
    ("267500452", "2952473"): ("26-95627", True),
    # 24/12/2026, contrats dont le code contredit le titre, relances lues lot par lot
    ("213000326", "2023cohgb0000000"): ("26-23369", True),   # Beaucaire : relance du lot 5, cloisons et peinture, attribuée
    ("213304496", "2022MAPA05500"): ("24-118551", True),     # Saint-Médard-en-Jalles : lot « Électricité »
    # Contrôle n° 50 : caché par un rapprochement faux avec la piscine de Beaucaire-Tarascon (25-67770)
    ("213000326", "20235fftk0000000"): ("26-111653", True),   # Beaucaire, bâtiments communaux, clos le 17/12/2026
    # Contrôle n° 42, lus sur le texte des avis (titre qui ne nomme pas le métier, ou acheteur écrit autrement)
    ("200058782", "2022S2"): ("26-99807", True),   # Saint-Quentin-en-Yvelines : même titre
    ("200065597", "202323U24300"): ("26-107481", True),   # Caen la Mer, signalisation tricolore : même titre
    ("210600292", "202524082901"): ("26-101332", True),   # Cannes, balisage : lot 1 repris mot pour mot
    ("243100518", "230323M009600"): ("26-123061", True),   # Toulouse, réseaux secs 2027-2031
    ("130022718", "20232023T3084600"): ("26-113211", True),   # CCI Hauts-de-France, patrimoine, 35 lots
    ("130022718", "20232023T3084700"): ("26-113211", True),   # CCI Hauts-de-France, l'autre contrat du même titre
    ("264400136", "20232023T3053700"): ("26-17734", True),   # CHU de Nantes, zone Est, 14 lots, attribués (26-78477)
    ("217800291", "2022EoSvHQVDMA00"): ("26-110147", True),   # Aubergenville : même titre, « + travaux P5 »
    ("200040277", "20", "2022-06-01"): ("26-98004", True),   # Dreux, centre aquatique Agglocéane, début 01/05/2027
    ("110000015", "20232023S0344400"): ("26-119990", True),   # Assemblée nationale, accès motorisés
    ("110000015", "20232023S0344500"): ("26-119990", True),   # « l'ensemble des accès motorisés »
    ("110000015", "20232023S0344600"): ("26-119990", True),   # sécurité incendie mécanique ; rayonnages (lot 4) : non
    **{("258302744", f"202500000053{n}S"): ("26-107938", True) for n in range(5, 10)},   # Territoire d'énergie Var
    ("110000023", "2610289"): ("26-117490", True),   # Sénat : l'autre titulaire du même accord-cadre
    ("263400285", "2023C2C0008ST900"): ("26-111557", True),   # CCAS de Montpellier, lot 9
    ("267200160", "20232023T0321200"): ("26-32071", True),   # GHT 72 (Le Mans), CVC : même titre
    ("110000023", "2610299"): ("26-117490", True),   # Sénat : mêmes lieux, Palais du Luxembourg et Longpont-sur-Orge
    ("381002534", "20249Vc_N758QD00"): ("26-121731", True),   # CAF du Val-d'Oise, lot 2 plomberie
    # Ardèche, chauffage des bâtiments et 22 collèges : les six secteurs, début 01/07/2027, paru le 26/12/2026. Contrats 2023 : fin 07/2027
    **{("220700017", f"2023B0{n}"): ("26-124850", True) for n in (58, 61, 62)},
    ("130029754", "2522837"): ("26-102749", True),   # Université de Lille, lot « Campus Pont-de-Bois », début 01/11/2027
    ("130029754", "2023S23772"): ("26-102749", True),   # Lille, lot GRFRT (Gravelines, Wimereux, Outreau), début 16/10/2027
    ("130029754", "20232023S2377000"): ("26-102749", True),   # Lille, lot GRFRT (Douai, Valenciennes), début 16/10/2027
    ("130029754", "20232023S2375200"): ("26-102749", True),   # Lille, lot GRFRT (Roubaix, Tourcoing), début 16/10/2027
    # Piscine de Vernouillet (30/12/2026) : chauffage (26-98004) et traitement de l'eau (26-98209) relancés, début le 01/05/2027,
    # offres closes le 27/11 ; le contrat « multitechnique » de 2023 ne dit pas ce qu'il couvre : signalé, pas retiré
    ("200040277", "20234200"): ("26-98004", False),
    ("929939411", "202224CN-00019"): ("26-113399", False),   # Saint-Denis (Pierrefitte) : pas de lot menuiserie intérieure nommé, à vérifier
    ("219200466", "202396661200"): ("26-76739", True),   # Malakoff, lot 3 couverture
    ("219200466", "202396661300"): ("26-76739", True),   # Malakoff, lot 4 plomberie
    ("626150106", "2023c6jxd0000000"): ("26-64815", True),   # Partélios, plomberie Caen Nord, début 01/02/2027
    ("212100382", "2023S00010"): ("26-96736", True),   # Auxonne, chauffage, avis rectifié
    ("263400285", "2023C2C0008ST700"): ("26-111557", True),   # CCAS de Montpellier, lot 7
    ("263400285", "2023C2C0008ST00"): ("26-111557", True),   # CCAS de Montpellier, lot 6
    ("263400285", "2023C2C0008ST800"): ("26-111557", True),   # CCAS de Montpellier, lot 8
    ("263400285", "2023C2C0008ST300"): ("26-111557", True),   # CCAS de Montpellier, lot 3
    ("218300697", "2023CS132200"): ("26-70420", True),   # Hyères, lot 3 électricité, début 01/01/2027
    ("200058006", "2025hqmYLihfq400"): ("26-65908", True),   # Grand Paris Sud Est Avenir, lots 5 et 6
    ("453335069", "2023TVX0"): ("26-1102", True),   # Metpark, peinture des parkings
    ("219722097", "2023005020"): ("26-71539", True),   # Fort-de-France, électricité du patrimoine bâti
    ("213702814", "20214ENGIE"): ("26-101486", True),        # Vouvray : même titre, 15 bâtiments communaux (contrôle n° 38)
    # Contrôle n° 46, avis de plus de 400 jours : 550 paires listées, celles aux titres proches lues sur le texte
    ("267500452", "20232023T0522000"): ("25-85841", True),   # AP-HP Centre 2025-2029, lot 04 CCH peinture et sols
    ("267500452", "20232023T0522500"): ("24-105208", True),   # AP-HP Centre 2025-2029, lot 26 NCK plomberie, CVC
    ("267500452", "20232023T0522600"): ("24-105208", True),   # AP-HP Centre 2025-2029, lot 24 NCK menuiseries, paillasses
    ("267500452", "20232023T0522700"): ("24-105208", True),   # AP-HP Centre 2025-2029, lot 32 NCK fluides médicaux
    ("227300019", "2022022"): ("25-99315", True),   # Savoie, sites sensibles : les archives y sont nommées, début 01/01/2026
    ("213304496", "2022MAPA05300"): ("24-118551", True),   # Saint-Médard-en-Jalles : même lot, signé le 31/12/2024 (2024MAPA243)
    ("214301574", "2025V2025008"): ("26-60344", True),   # Le Puy-en-Velay, éclairage public, début 01/02/2027
    ("130027816", "2023120008619100"): ("26-96636", True),   # SGC de Guadeloupe : DEETS Jarry et Fouillole au lot 4
}
# Relances absentes de l'historique BOAMP : parues au seul journal européen, ou le jour même. Contrôle n° 81 (30/12/2026) : 71 560 avis
# français lus au TED (outils/ted_archive.py), rapprochés par outils/relances_ted.py, chaque avis retenu ouvert en entier.
# {(SIREN, référence): (avis, paru le, réponse avant, sûr, objet)}. Clos et sûr : retiré. Ouvert : signalé. Pas sûr : « peut-être ».
_TED = "https://ted.europa.eu/fr/notice/-/detail/"
RELANCES_TED_LUES = {(s, r): avis for s, refs, avis in (
    # Pas-de-Calais Habitat : l'avis de 2022 finit au plus tard le 20/06/2026 ; lots 37 à 40 « Étanchéité » signés le 02/06/2025 (14720-2026)
    ("344077672", "MC23012600000066 MC23012600000068 MC23012600000069 MC23012600000072",
     ("43192-2025", "2025-01-21", "2025-03-04", True, "Travaux d'entretien et de grosses réparations du patrimoine de Pas-de-Calais habitat")),
    ("273000018", "20235075XX 20235075XXXXXX00", ("580528-2026", "2026-08-21", "2026-09-22", True, "Entretien et maintenance des panneaux photovoltaïques")),
    ("492713912", "2023A5KxI6zmYf00 2023ZKevQtMCuE00",      # attribué le 12/08/2026 (560205-2026), mêmes deux lots
     ("364807-2026", "2026-05-28", "2026-06-29", True, "Travaux d'entretien annuel de courants faibles")),
    ("274400027", " ".join(f"20212{n}NMH00" for n in range(34, 41)),      # les sept agences sont dans les cinq lots, début 01/07/2027
     ("706901-2026", "2026-10-13", "2026-11-13", True, "Exploitation, maintenance et renouvellement des installations thermiques collectives")),
    ("413782509", " ".join(f"2019S0149LOT{n}00" for n in range(2, 7)),    # sous-stations, « tout le patrimoine », début 01/03/2027
     ("313770-2026", "2026-05-07", "2026-06-01", True, "Exploitation des installations collectives de chauffage du patrimoine de LMH")),
    ("362801011", "2022i6yp80000000 2022rp2yk0000000",      # un seul contrat signé le 19/12/2024 (516281-2025), tout le patrimoine
     ("646907-2024", "2024-10-24", "2024-11-25", True, "Maintenance des VMC sanitaires sur le patrimoine de Vivest")),
    ("217300656", "202322080800", ("532239-2026", "2026-07-31", "2026-09-21", True, "Travaux sur le parc immobilier de la ville de Chambéry")),
    # Ouverts aujourd'hui
    ("883333783", "2023202300005500 2023202300005600 2023202300005700 2023202300005800 2023202300006000",
     ("874269-2026", "2026-12-16", "2027-01-25T12:00:00+01:00", True, "Travaux d'entretien du patrimoine de Grand Dole Habitat")),
    ("780705703", "25-033-2 25-033-3",
     ("839434-2026", "2026-12-03", "2027-01-07T12:00:00+01:00", True, "Services d'astreinte de dépannages sur le patrimoine d'Inolya")),
    ("279200224", "2023-9161-01 2023-9162 2023-9163-01 2023-9164-00",
     ("26-125359", "2026-12-30", "2027-02-08T12:00:00+01:00", True, "Entretien des installations de ventilation sanitaire")),
    # Même acheteur, même travail, mais l'avis ne nomme pas les bâtiments : « peut-être »
    ("342143955", "2022M004100 2022M003800",
     ("397364-2026", "2026-06-10", "2026-07-13", False, "Exploitation des installations de chauffage, ventilation et climatisation")),
    ("380572453", "2024lvfba0000000 2024xbtfi0000000 2024pfi3s0000000",      # lots « Eau chaude solaire » par zone
     ("455631-2026", "2026-07-02", "2026-08-03", False, "Entretien courant du parc locatif de la SEMAC")),
    ("279000038", "2022Ty7_DieAT400", ("696184-2025", "2025-10-22", "2025-11-20", False, "Exploitation de chaufferies collectives de type PFI")),
    ("392456372", "2023080000000001", ("434158-2026", "2026-06-25", "2026-07-24", False, "Exploitation des installations thermiques secondaires")),
    ("413782509", "24S", ("313770-2026", "2026-05-07", "2026-06-01", False, "Exploitation des installations collectives de chauffage du patrimoine de LMH")),
) for r in refs.split()}
AVIS_ANCIENS = Path(__file__).parent / "avis_anciens.json.gz"      # avis récurrents du 28/03/2024 au 23/12/2026
# Paires lues et écartées (« SIREN|référence|avis »). Une paire absente d'ici est écrite « à relire » dans le journal.
RELANCES_BOAMP_ECARTEES = Path(__file__).parent / "relances_ecartees.json"

# Montant annuel saisi comme montant total : {(SIREN, référence): années}. Contrôle n° 37 : 803 contrats comparés aux
# avis d'attribution de la même période, 40 rapprochements lus un par un, 3 vrais (les autres : avis d'un autre marché).
MONTANTS_ANNUELS = {
    # Attributions du TED relues le 28/12 : la source porte la somme d'une année
    ("272800020", "202317cha"): 4,       # Chartres, lot 2 : « partie forfaitaire annuelle […] + partie à commande […] par an » (471026-2023)
    ("779186394", "2019037800"): 8,      # Ophis, Les Vergnes : « Le montant indiqué est un montant annuel » (618881-2019)
    ("467800561", "2023P2022S65100"): 5, ("467800561", "2023P2022S65200"): 5,   # FDI Habitat : « limite maximum annuelle de 100 000,00 EUR HT » (76942-2023)
    # Lille Métropole Habitat : l'attribution 195764-2019 écrit des euros « HT/an », tranche ferme plus tranche optionnelle ; la source
    # porte cette somme annuelle pour un contrat de 96 mois au plus (543912-2018)
    ("413782509", "2019S0149LOT600"): 8,
    ("413782509", "2019S0149LOT200"): 8,
    ("413782509", "2019S0149LOT300"): 8,
    ("413782509", "2019S0149LOT400"): 8,
    ("413782509", "2019S0149LOT500"): 8,
    # Fourmies, 40 bâtiments : 1 196 910 € déclarés, 5 984 550 € attribués (22-171768), du 02/01/2023 au 31/12/2027 (22-129740)
    ("215902495", "20225vxhm0000000"): 5,
    ("200056463", "2023FCS00700"): 4,    # Auneau-Bleury : 50 000 € déclarés, 200 000 € estimés sur 4 ans (23-73739)
    ("213301195", "2023T00009"): 4,      # Cenon, lot 4 : « Montant maxi annuel 90 000 euro HT » (23-92383)
    ("213301195", "202309ACTVX1"): 4,    # Cenon, lot 3 : « Montant maxi annuel 160 000 euro HT » (23-92383)
    ("213301195", "2023T00008"): 4,      # le même lot 3 de Cenon, déclaré une seconde fois
    ("200011203", "2023S00612"): 4,      # Nevers : 142 107,60 € sur 4 ans à l'attribution (23-173804)
    ("216301242", "2023018100"): 4,      # Cournon-d'Auvergne, menuiserie : « maximum annuel », 1 an + 3 (23-35707)
    ("216301242", "2023018200"): 4,      # Cournon-d'Auvergne, peinture ; la plomberie, elle, est saisie pour 4 ans
    ("216301242", "2023018400"): 4,      # Cournon-d'Auvergne, électricité
    # 784 contrats cherchés dans les avis de leurs acheteurs (407 acheteurs, 49 lectures en échec) : 45 sortis, 4 sûrs
    ("211300777", "2023TRA19000"): 4,    # Port-de-Bouc, électricité : « maximum annuel : 100 000 » (23-90375)
    # Beaucaire, menuiseries aluminium : retiré le 24/12. Les 5 600 000 € de l'avis 23-175766 sont ceux du gros œuvre ; le lot
    # alu vaut 350 000 € par an, soit 1 400 000 €, déjà le montant de la source.
    ("210600045", "202424F149001"): 3,   # Antibes, signalisation : 1 000 000 € par an, maximum 3 000 000 € (24-145353)
    ("211101456", "2023-10100"): 4,      # Fleury, lot 1 : 2 000 000 € dans l'avis (23-50645), comme le lot 2
    # Grand Sud Tarn-et-Garonne : « 25 000 euros H.T maximum par an » pour les réparations ; le forfait n'est pas publié (24-71081)
    ("200066652", "VMC20252024"): 3,
    ("217103100", "2025S00005"): 2,      # Montchanin, éclairage : « maximum annuel de 100 000 euro(s) HT », 1 an + 1 (25-17697)
    # Rouen, lot 7 plomberie-chauffage : « maximum annuel : 1 300 000 » (22-155014) ; « 20230 » désigne plusieurs contrats
    ("217605401", "20230", "2023-03-29"): 4,
    ("213803828", "202322CT2300"): 4,    # Saint-Égrève, CVC : 173 534,28 € attribués (23-154099)
    ("217804236", "202323B020100"): 4,   # lot 1 peinture : « seuil annuel […] maximum de 200 000 € » (23-111040)
    ("217804236", "202323B020200"): 4,   # Montigny-le-Bretonneux, lot 2 : seuil annuel, maximum 200 000 € (23-111040)
}

# Montant et durée de la version à jour, quand la source garde deux copies d'un même contrat et que la moins bonne passe
# nos filtres : {(SIREN, référence, signature): (montant, mois)}. Contrôle n° 40, chaque paire lue.
CONTRATS_LUS = {
    ("218707503", "2023A01", "2023-06-16"): (800000, 48),      # Isle, éclairage : 200 000 € par an, « identiques pour chaque période de reconduction » (23-85125) ; la source varie
    # Joué-lès-Tours (contrôle n° 68) : 347 490 € pour 83 mois dans l'attribution 20-96852 ; la source compte 8 années au lieu de 7
    ("213701220", "2020jQD4jPj6Ko00", "2020-07-07"): (347490, 83),
    # Promocil : total du lot pour toutes ses entreprises (202137-2024) ; la source porte la part de chacune
    **{("445520398", r, "2023-12-04"): (m, 48) for r, m in {
        "241011718": 2048000, "241009586": 432000, "2410095538": 484800, "24100955611": 1292808, "24100956116": 48000,
        "24-1009568-23": 228000, "24100956924": 144000}.items()},
    # Orne Habitat (contrôle n° 66) : du 02/04/2024 au 31/12/2027, « durée maximale de 45 mois » pour tous les lots ; la source en donne 43 et 12
    ("495176158", "2023186", "2024-04-02"): (200000, 45), ("495176158", "202318600", "2024-04-02"): (200000, 45),
    ("495176158", "2023178", "2024-03-14"): (416000, 45), ("495176158", "202317800", "2024-03-14"): (416000, 45),
    # Attributions du TED relues le 28/12
    ("272800020", "202316ch", "2023-07-31"): (1369940, 48),         # Chartres, lot 1 : 342 485,12 € par an (471026-2023) ; 649 838 € après avenant, inexpliqué
    ("392456372", "2023080000000001", "2023-07-24"): (743980, 48),  # Pôle Habitat Colmar : 743 979,79 € à l'attribution (461083-2023), la source arrondit à 800 000
    # Saint-Nazaire, lots 5, 7 et 13 : retirés le 30/12/2026 (contrôle n° 79). 144 000, 172 000 et 316 000 € sont le maximum de tout le
    # groupement (ville, agglomération, sept communes et CCAS, 23-124993) ; la source donne la part de chaque acheteur.
    ("273000018", "20235075XX", "2023-12-14"): (224104, 48),        # Habitat du Gard : forfait et maximum, « toutes reconductions comprises » (767781-2023)
    ("211403332", "2023M2023060100", "2023-08-04"): (214999, 48),   # Honfleur (contrôle n° 67) : 214 999 € HT dans l'avis 23-55408, la source porte le TTC (x 1,2)
    ("215701608", "2022XW2201100", "2022-12-22"): (340951, 60),     # Creutzwald : 340 950,55 € HT (727289-2022), la source porte environ ce prix TTC
    # Erilia : un an reconduit trois fois, maximum annuel écrit par lot (406444, 409812, 406657 et 407187-2023, TED) ; la source
    # porte deux années de maximum pour un contrat de quatre
    ("058811670", "2023198400", "2023-11-20"): (384000, 48),
    ("058811670", "202319800", "2023-11-20"): (48000, 48),
    ("058811670", "2023198300", "2023-11-20"): (640000, 48),
    ("058811670", "2023198600", "2023-11-20"): (72000, 48),
    ("058811670", "20231981000", "2023-11-20"): (80000, 48),
    ("058811670", "2023198900", "2023-11-20"): (168000, 48),
    ("058811670", "2023198700", "2023-11-20"): (176000, 48),
    ("058811670", "2023198800", "2023-11-20"): (176000, 48),
    ("058811670", "2023200500", "2023-11-17"): (21600, 48),
    ("058811670", "2023200400", "2023-11-17"): (216000, 48),
    ("058811670", "20232001000", "2023-11-17"): (25600, 48),
    ("058811670", "2023200600", "2023-11-17"): (28000, 48),
    ("058811670", "2023200300", "2023-11-17"): (336000, 48),
    ("058811670", "2023200700", "2023-11-17"): (56000, 48),
    ("058811670", "2023200900", "2023-11-17"): (64000, 48),
    ("058811670", "2023200800", "2023-11-17"): (136000, 48),
    ("058811670", "2023199800", "2023-11-20"): (208000, 48),
    ("058811670", "2023199400", "2023-11-20"): (248000, 48),
    ("058811670", "2023199300", "2023-11-20"): (352000, 48),
    ("058811670", "2023199500", "2023-11-20"): (37600, 48),
    ("058811670", "20231991000", "2023-11-20"): (49600, 48),
    ("058811670", "2023199700", "2023-11-20"): (80000, 48),
    ("058811670", "202319900", "2023-11-20"): (12000, 48),
    ("058811670", "2023199900", "2023-11-20"): (148000, 48),
    ("058811670", "2023200100", "2023-11-17"): (20800, 48),
    ("058811670", "20232011000", "2023-11-17"): (24000, 48),
    ("058811670", "2023201600", "2023-11-17"): (32000, 48),
    ("058811670", "2023201500", "2023-11-17"): (44800, 48),
    ("058811670", "2023201400", "2023-11-17"): (120000, 48),
    ("058811670", "2023201700", "2023-11-17"): (120000, 48),
    ("058811670", "2023201800", "2023-11-17"): (120000, 48),
    ("058811670", "2023201300", "2023-11-17"): (128000, 48),
    ("058811670", "2023201900", "2023-11-17"): (180000, 48),
    # Contrôle n° 62, Morbihan Habitat, couverture : la source porte le tiers du maximum. Avis européens 409947-2024 et
    # 660147-2024 (absents du BOAMP), lots 1 à 4, 36 mois.
    ("275600047", "2024240639000000", "2024-10-10"): (1500000, 36), ("275600047", "2024240640000000", "2024-10-10"): (1200000, 36),
    ("275600047", "2024240641000000", "2024-10-10"): (1350000, 36), ("275600047", "2024240642000000", "2024-10-10"): (1350000, 36),
    # Drancy, panneaux solaires : forfait 73 600 €, plus des commandes jusqu'à 30 000 € par an (23-157395), 120 000 € en tout
    ("219300290", "20242024046", "2024-04-10"): (193600, 45),
    # Contrôle n° 59, Marseille, Vieille Charité : la source porte le « cadre d'offre » (51 656 € et 32 980 €). L'attribution
    # 23-105722 donne le maximum : 400 000 € (lot 1) et 600 000 € (lot 2) sur 48 mois.
    ("211300553", "2023S10000", "2023-07-19"): (400000, 48), ("211300553", "2023S10001", "2023-07-19"): (600000, 48),
    # Miribel, éclairage : 2 ans reconduits une fois 2 ans, 200 000 € en tout (25-110953) ; la copie 2025S00001 dit 49 mois
    ("210102497", "2025_020", "2025-12-15"): (200000, 48),
    ("200071884", "2024CC06", "2024-09-02"): (41694, 36),      # Grand Charolais : les avenants n'enregistrent qu'une année, 13 898 €
    # Contrôle n° 58, CPCAM de Marseille : la source met le total des deux lots (267 741 €) sur chacun. Attribution 23-57651 :
    # lot 1 entretien 61 284 €, lot 2 étanchéité 206 457 €. Le code 45261900 (réparation et entretien) est celui du lot 1.
    ("782885735", "20232023T0960600", "2023-04-17"): (61284, 48), ("782885735", "20232023T0960700", "2023-04-17"): (206457, 48),
    # Contrôle n° 56, éclairage des routes d'Île-de-France, secteur Ouest : 16 000 000 € dans l'attribution (23-177036), soit le
    # maximum de 4 000 000 € par an de l'appel d'offres (23-36842) ; la source a perdu un zéro
    ("130012354", "2023130018963500", "2023-11-28"): (16000000, 48),
    # Contrôle n° 55, Université de Lille : « sans montant minimum mais avec un montant maximum de … sur toute la durée du
    # marché », lot par lot (23-102959, repris dans l'attribution 23-146735). La source porte 56 395, 46 151 et 20 682 €.
    ("130029754", "20232023S2375200", "2023-10-16"): (180000, 48), ("130029754", "20232023S2377000", "2023-10-16"): (157500, 48),
    ("130029754", "20232023S2377200", "2023-10-16"): (112500, 48), ("130029754", "2023S23772", "2023-10-16"): (112500, 48),
    # Vannes et EPSM du Morbihan, ventilation : maximum par an, du 01/07/2023 au 30/06/2027 (23-52207)
    ("265613372", "20232023S1732100", "2023-09-11"): (632000, 48), ("265613372", "20232023S1732200", "2023-09-11"): (120000, 48),
    # Contrôle n° 55 : « ne peut pas excéder quarante-huit (48) MOIS à compter de sa date de notification » (23-80977), 49 à la source
    ("174400002", "20232023S1741400", "2023-09-08"): (2600000, 48),
    # Contrôle n° 51. Ekidom : montant publié plus tard (03/2022, 08 et 09/2024) sur une ligne que la source ne marque pas courante
    ("397758459", "2021L50001000000", "2021-12-20"): (703468, 72),
    ("397758459", "2021L50002000000", "2021-12-20"): (938204, 72),
    ("397758459", "2021L50003000000", "2021-12-20"): (324821, 72),
    ("397758459", "2021L50010000000", "2021-12-20"): (231300, 72),
    ("397758459", "2021L50011000000", "2021-12-20"): (430098, 72),
    ("397758459", "2021L50012000000", "2021-12-20"): (491555, 72),
    ("397758459", "2021L50014000000", "2021-12-20"): (116013, 72),
    ("397758459", "2021L50015000000", "2021-12-20"): (350015, 72),
    # Assemblée nationale : avis d'attribution 23-31729, forfait et commandes réunis
    ("110000015", "20232023S0344400", "2023-02-28"): (465878, 48),
    ("110000015", "20232023S0344500", "2023-02-28"): (324516, 48),
    ("110000015", "20232023S0344600", "2023-02-28"): (128217, 48),
    ("110000015", "20232023S0344700", "2023-03-02"): (91191, 48),
    # Verdun, lot 2 : 702 906 € par an (déduit : au même avis 20-2562, le lot 1 vaut 191 531 €, corrigé ensuite en 1 525 128 €
    # pour 95 mois, soit douze mois multipliés par 95/12)
    ("200039782", "202019165000", "2019-11-25"): (5564672, 95),
    # Université de Caen : maximum de 1 000 000 € (23-76112, 23-76076), que la source partage entre 2 et 3 entreprises
    ("191414085", "20232023S1035000", "2023-05-25"): (1000000, 48),
    ("191414085", "20232023S1035100", "2023-06-02"): (1000000, 48),
    ("191414085", "20232023S1035200", "2023-05-25"): (1000000, 48),
    ("191414085", "20232023S1035300", "2023-06-01"): (1000000, 48),
    ("191414085", "20232023S1035400", "2023-05-25"): (1000000, 48),
    ("130023385", "20232023S1015400", "2023-06-26"): (400000, 48),    # Sorbonne, toitures gonflables : maximum, 23-89806
    ("311844997", "2023S28904", "2023-09-05"): (40855, 48),           # Mulhouse, lot 5, 23-139396
    ("219200763", "202300112", "2023-06-29"): (417465, 48),        # Vaucresson : P2 + P3 + travaux, dernières versions DECP
    ("200094332", "2023S00554", "2023-07-26"): (720000, 48),       # Alsace, Eurométropole : 16 500 € déclarés (23-111501)
    ("200094332", "2023S00555", "2023-07-25"): (320000, 50),       # Alsace, Haguenau : 80 000 € déclarés (23-111501)
    # Contrôle n° 50. Nord, chauffage : montant de chaque lot dans l'avis d'attribution 22-136531 (la source en garde un
    # tiers environ, sans dire de quoi il s'agit).
    ("225900018", "2022101600100", "2022-10-05"): (1496163, 60),
    ("225900018", "2022101600200", "2022-10-05"): (1093276, 60),
    ("225900018", "2022101600300", "2022-10-05"): (705840, 60),
    ("225900018", "2022101600400", "2022-10-04"): (529635, 60),
    ("225900018", "2022101600500", "2022-10-04"): (627755, 60),
    ("225900018", "2022101600600", "2022-10-04"): (329093, 60),
    ("225900018", "2022101600700", "2022-10-04"): (888748, 60),
    ("225900018", "2022101600800", "2022-10-04"): (576552, 60),
    ("225900018", "202210160090000", "2022-10-04"): (571945, 60),
    ("225900018", "202210160100000", "2022-10-04"): (867270, 60),
    ("200040277", "20234200", "2023-07-18"): (167883, 48),        # Piscine de Vernouillet : la source garde un an (23-102238)
    # Contrôle n° 49 : la source n'enregistre que la période ferme ; durée de l'avis, renouvellements compris. 420 contrats
    # sur 954 comparés à un avis de leur acheteur, puis recherche par titre pour les contrats de moins de 48 mois.
    ("180089013", "2712094", "2025-04-07"): (101464, 48),          # CNRS Nantes : 24 mois + 2 renouvellements (24-122712)
    ("229200506", "2024", "2025-11-06"): (601510, 48),             # Musée Albert-Kahn : 2 ans, « une fois pour 2 ans » (25-36622)
    ("253003347", "2026202502401", "2025-09-17"): (210312, 48),    # Piscine Beaucaire-Tarascon : « durée totale de 4 années » (25-106145)
    ("214202236", "2024202424_020", "2024-08-12"): (48736, 72),    # Saint-Genest-Lerpt : « ne pourra excéder 6 ans » (24-46275)
    ("200035731", "2024240101402", "2024-10-08"): (1075541, 48),   # Roannais : 3 ans fermes + 1 an (24-52366)
    ("200035731", "2024240101401", "2024-10-08"): (74625, 48),
    ("200035731", "2401", "2024-10-08"): (1434054, 48),            # copie des deux précédents, sous une seule référence
    ("228300018", "202420231448", "2024-01-15"): (240000, 48),     # Var : 1 an renouvelable 3 fois (24-7162)
    ("228300018", "202320230105", "2023-08-28"): (1000000, 48),    # Var : idem (23-121465)
    ("210600045", "202424F109001", "2024-11-20"): (120000, 37),    # Antibes : maximum 120 000 € (24-132421), « ne puisse excéder le 31 décembre 2027 » (24-82072)
    ("261400931", "20222022S0833600", "2022-06-13"): (548339, 60), # Argentan : fin au 31/05/2027 (22-25778)
    # Montant du dernier avenant affiché à la place de celui du contrat.
    ("264500091", "2023S18060", "2023-09-06"): (340200, 48),       # CHU d'Orléans : 340 200 € (23-126417), début au 01/11/2023 (23-64303)
    ("279200224", "2023-9164-00", "2023-05-03"): (1647132, 48),    # Hauts-de-Seine Habitat, lot 4 : signature ; 95 658 €/an + commandes (23-61339)
    ("279200224", "2023-9161-01", "2023-05-03"): (1982632, 48),    # lot 1 : signature
    ("279200224", "2023-9162", "2023-05-03"): (1998574, 48), ("279200224", "2023-9163-01", "2023-05-03"): (1649074, 48),    # lots 2 et 3 : idem
    ("214501694", "20240140", "2024-10-16"): (450000, 36),         # Ingré : de 150 000 à 450 000 € pour toute la durée (24-121057) ; 190 395 € était l'offre
    # CPAM de Bourgogne-Franche-Comté : « soit le 31 décembre 2027 » (23-72768), signature en octobre 2023
    ("778600114", "20232023S2143400", "2023-10-23"): (146871, 48),
    ("778600114", "20232023S2017500", "2023-10-23"): (42413, 48),
    # Saint-Barthélemy, climatiseurs : copies 202424MF09LT01 à LT07, modifiées en 2026 ; plafonds de l'avis 24-110862.
    ("219711231", "2024w2zrm0000000", "2024-09-23"): (456156, 36),
    ("219711231", "2024u24z80000000", "2024-09-23"): (161004, 36),
    ("219711231", "2024q5wga0000000", "2024-09-23"): (152280, 36),
    ("219711231", "2024nzxv20000000", "2024-09-23"): (437296, 36),
    ("219711231", "2024krqv20000000", "2024-09-23"): (186516, 36),
    ("219711231", "2024y8qkj0000000", "2024-09-23"): (208464, 36),
    ("219711231", "2024hgb2t0000000", "2024-09-23"): (109296, 36),
    # Assemblia : « 202 » tronqué couvre deux contrats, lot 1 (100 000 €, 2025) et un autre de 2026 (200 000 €, n° 42).
    ("860200310", "202", "2025-05-16"): (100000, 24),
    # Rungis : le texte dit « années 2026, 2027, 2028 et 2029 » et 2 500 000 € au plus ; les champs, 48 000 € et 24 mois.
    ("662012491", "2025T13645", "2025-12-18"): (2500000, 48),
    # AP-HP, Hôpital marin de Hendaye : la source porte le minimum garanti (60 000 € et 40 000 €), les avis 23-106928 et
    # 23-110391 donnent le maximum sur 4 ans (contrôle n° 43 ; seuls cas trouvés en cherchant les 791 montants dans les avis).
    ("267500452", "20232023T1883300", "2023-09-25"): (1140000, 48),
    ("267500452", "20232023T1883500", "2023-09-25"): (672000, 48),
    # Charnay-lès-Mâcon : montant annuel dans une copie, total des 3 ans dans l'autre (2024T00002 à 2024T00007).
    ("217101054", "Y7P2024T0000208", "2024-04-02"): (390000, 36),
    ("217101054", "Y7P2024T0000308", "2024-04-02"): (390000, 36),
    ("217101054", "Y7P2024T0000508", "2024-04-02"): (360000, 36),
    ("217101054", "Y7P2024T0000608", "2024-04-02"): (360000, 36),
    ("217101054", "Y7P2024T0000708", "2024-04-02"): (330000, 36),
    ("242900694", "2024S00076", "2024-11-06"): (656370, 36),       # Quimperlé : 20242024-32, modifié le 28/09/2026
    ("211101456", "2023-10200", "2023-06-07"): (2000000, 48),      # Fleury : 2023-102, et l'avis 23-50645
    ("213301195", "2023T00009", "2023-06-28"): (450000, 48),       # Cenon, lot 4 : 202309ACTVX2, 5 avenants
    ("215904566", "2024_ALARMES00", "2023-10-04"): (104420, 48),   # Pecquencourt : 2024_ALARMES, 2 avenants
    # Orvault, lot 1 : l'avenant du 29/07/2026 n'enregistre que la rallonge (12 500 €) ; attribué 540 280 € (22-99130).
    ("214401143", "2022-877855-00", "2022-07-13"): (540280, 60),
    # Contrôle n° 45 : date de fin écrite dans l'avis, plus tardive que signature + durée. 791 contrats cherchés dans les
    # avis de leurs acheteurs, 4 écarts. Université d'Amiens (23-167169) : « se terminera le 31/12/2028 », trois lots.
    ("198013443", "2023202033000000", "2023-11-29"): (1489939, 61),
    ("198013443", "2023232032000000", "2023-11-29"): (1403214, 61),
    ("198013443", "2023232031000000", "2023-11-29"): (1705373, 61),
    ("198013443", "2023232031", "2023-11-29"): (1705373, 61),
    # Tremblay-en-France, piscine (20-96635) : 94 mois à compter du 01/10/2020, « soit jusqu'au 31 juillet 2028 »
    ("219300738", "2020JqmlxemIov00", "2020-11-02"): (1209102, 93),
    # 24/12 : 774 contrats comparés aux avis de leurs acheteurs, 309 avis retrouvés. Deux dates de fin écrites :
    # Caluire (20-149282), « prend fin le 31/07/27, la durée est ferme », trois lots ;
    ("216900340", "202120200270100", "2021-04-26"): (468058, 75),
    ("216900340", "202120200270200", "2021-04-26"): (1221566, 75),
    ("216900340", "202120200270400", "2021-04-26"): (89311, 75),
    # Gennevilliers, éclairage de sécurité : 655 000 € par an ; copie 20230066 à jour au 22/11/2024, avis 23-108751
    ("219200367", "202320230066", "2023-11-29"): (2622000, 48),
    # Lyon, portiques : « 2 ans ferme reconductible de manière tacite 1 fois 2 ans », 4 000 000 € (25-128664). La source
    # n'enregistre que la période ferme : le contrat court jusqu'en novembre 2029, il sort de la fenêtre.
    ("200046977", "2025", "2025-11-20"): (4000000, 48),
    # Antibes, chauffage (23-22147), « sans que ce délai ne puisse excéder le 31 mars 2027 ».
    ("210600045", "202323F014001", "2023-05-22"): (320000, 46),
}

# Lieu ajouté au titre une fois toutes les comparaisons faites : ajouté avant, « Hendaye » faisait passer les menuiseries en
# aluminium pour relancées par un lot de menuiseries en bois du même hôpital (contrôle n° 43).
LIEU_AU_TITRE = {("267500452", r): " (Hôpital marin de Hendaye)" for r in ("20232023T1883300", "20232023T1883500")}

# Deux durées pour le même contrat dans la source, sans avis pour trancher : la fiche dit les deux (contrôle n° 45,
# Baugé-en-Anjou : 36 mois dans une copie, 48 dans l'autre, 3 lots).
DUREES_DOUTEUSES = {("200052702", r): 48 for r in ("202409STT08001", "202409STT08002", "202409STT08003")}
# 24/12 : la durée écrite dans l'avis n'est pas celle du contrat signé, et rien ne dit laquelle s'applique.
DUREES_DOUTEUSES |= {
    ("231300021", "2023231963"): 44, ("231300021", "2023231964"): 44,      # Région PACA : 44 mois dans l'avis 23-121171, 45 signés
    ("200083228", "20230322090000"): 58,    # Ancenis : 01/10/2023 au 30/06/2028 dans l'avis 23-39411, 49 mois signés
    ("213700503", "202424026VOI"): 48,      # Chambray-lès-Tours, éclairage : 48 mois dans l'avis 24-98048, 35 signés
    # Contrôle n° 70, contrats remis le 29/12
    ("219400413", "2022S05539"): 60,        # Ivry-sur-Seine : 60 mois dans les avis 22-44391 et 22-94539, 66 dans la source
    ("248900334", "20240920231"): 36,       # Grand Sénonais : 36 mois dans l'avis 23-173568, 40 dans la source
    ("215904095", "2024T00002"): 48,        # Monchecourt, éclairage : « 2024-2028 » (2024130), même entreprise, signé 17 jours après
    ("214401093", "2022F00051"): 48,        # Nantes, postes haute tension : 48 mois dans l'avis 22-39797, 60 dans la source
    ("218300192", "20242023-29"): 48,       # Bormes-les-Mimosas, climatisation : 48 mois dans l'avis 24-7934, 36 signés
}
# Montant peut-être annuel, sans avis pour trancher : la fiche le dit et ne divise pas (contrôle n° 58). SIS du Haut-Rhin : les
# 5 lots de 2023 font 47 932 € déclarés sur 48 mois ; le contrat d'avant, les mêmes 5 lots, 39 853 € sur 12 mois (2022S00006).
MONTANTS_FLOUS = {("286800230", f"2023S0008{n}") for n in range(2, 7)}
MONTANTS_FLOUS |= {("215702218", "201967400200")}  # Florange (contrôle n° 68) : 182 433 € pour 8 ans, gaz compris, de tous les bâtiments communaux
MONTANTS_FLOUS |= {("200056943", "2025_-EP")}      # Petit-Caux, éclairage : 45 000 € à la signature, 1 045 000 € en octobre 2025, sans avis
MONTANTS_FLOUS |= {("213805625", "2023_010")}      # Vizille : 34 389 € à la signature, le double dans la version de 2025
# Deux montants publiés pour le même contrat, sans rien pour trancher : (autre montant, avis). Région PACA, lycées d'Allauch et
# de Châteaurenard : 401 569 € et 220 031 € dans la source, 42 672 € et 16 043 € dans l'attribution 24-6998 (contrôle n° 58).
MONTANTS_DOUBLES = {("231300021", "2023231963"): (42672, "24-6998"), ("231300021", "2023231964"): (16043, "24-6998"),
                    ("130023385", "20232023S2105800"): (336691, "23-74687"),        # Sorbonne, toitures : même jour, même titulaire (contrôle n° 84)
                    # Saint-Avertin et Artois Mobilités : seuls restants des 54 écarts avec les attributions BOAMP lus le 30/12/2026
                    ("213702087", "202020201801"): (520378, "20-106168"), ("256204165", "2023SM0300"): (3803074, "23-80931"),
                    ("130006513", "20232023S2773100"): (172958, "23-130456")}       # Fontainebleau (contrôle n° 85)
# Titre coupé et commun à tous les lots : le nom du lot vient du code de prestation officiel (contrôle n° 58, Grand Est).
# Ajouté après les comparaisons, comme LIEU_AU_TITRE.
TITRE_GRAND_EST = "ACCORD-CADRE RELATIF AUX TRAVAUX D’ENTRETIEN COURANT, DE MAINTENANCE, DE MISE EN CONFORMITE ET D’AME"
LOTS_GRAND_EST = {"45330000": "plomberie", "45331000": "chauffage, ventilation et climatisation"}
# Contrats lus qui ne reviendront pas. Paris 2026T01870 : le chantier du 200 rue Saint-Maur (copie 2026T018700000), sous le
# titre de l'accord-cadre et rangé dans l'Oise (contrôle n° 42).
RETIRES_LUS = {
    # GHT Grand Paris Nord-Est, « fournitures d'ateliers » : vente de quincaillerie par Foussier, aucun entretien (lu le 30/12/2026 ;
    # première fiche de fin-cvc-93, le regard extérieur la disait hors sujet)
    ("200018034", "20230189"), ("200018034", "2023018900"), ("200018034", "2023018901"),
               # EPDEF (29/12/2026) : lots non reconduits après un an, remis en concurrence (23-178743) et réattribués le 15/04/2024 (24-133667)
               ("200047165", "202393529400"), ("200047165", "202393529500"),
               # Lille Métropole Habitat (29/12/2026) : lots réattribués depuis à d'autres entreprises, même métier et même secteur. Menuiserie et
               # électricité par la quatrième relance (1633-2026), plomberie par la deuxième puis la troisième (321870-2024, 35462-2025).
               *(("413782509", r + z) for z in ("", "00") for r in (
                   "23S0063LOT3 23S0063LOT6 23S0063LOT8 23S0099LOT2x1 23S0099LOT3x1 23S0099LOT5x1 23S0099LOT8x1 "
                   "23S0099LOT6x1 23S0099LOT4x6 23S0099LOT7x6 23S0140LOT3 23S0140LOT4 23S0140LOT5").split()),
               # Valence : copie du lot 3 (20240133) sous une référence tronquée que trente marchés partagent, d'où la date
               ("262600133", "202401", "2024-10-02"),
               # Koungou, lot 9 électricité : un seul accord-cadre, trois entreprises ; 2023_CK_142 reste (27/12/2026)
               ("200008811", "2023_CK_143"), ("200008811", "2024_CK_51"),
               # Lecture d'avance des contrats qui entrent entre le 27/12/2026 et le 09/02/2027 (26/12/2026)
               ("217701119", "2023380000000001"),     # Chessy : même contrat que 2023_3300, déclaré deux fois
               ("210700191", "20242WrufSTfMD00"),     # Aubenas : 10 107 €, une année du contrat 2024M23_011 (40 428 € sur 4 ans)
               ("200036465", "2025S00006"), ("200036465", "2025S00007"),   # Thann-Cernay : lots 1 et 2, déjà réunis sous 202409TEP0025
               ("282900463", "2024S00010"),           # Musées du Finistère : même jour, même entreprise, même objet que 2024250CHAUF
               ("219300290", "20242024046-1"),        # Drancy : la partie à bons de commande du contrat 20242024046 (23-157395)
               ("219740115", "2026M260094"),          # Saint-Denis de La Réunion : plantations, rangées en couverture par leur code
               ("217500016", "2026T00311"),           # Paris : travaux d'une seule école, pas un contrat à renouveler
               # Montataire : électricité (lots 1 et 2) réattribuée le 22/12/2025, 2025T71__ et 2025T72__ ; la peinture reste
               *(("216004101", r_) for r_ in ("2024T01__", "2024T02__", "2024T00000000001", "2024T00000000002")),
               # Code 50324 (« maintenance préventive », rangé en informatique), lu le 25/12/2026 : pas un travail de nos métiers
               ("193113842", "2023okBH7b1zaq00"),     # Université de Toulouse : machines des ateliers
               ("243100518", "2025M"), ("243100518", "2025M09"),                # Stadium de Toulouse : toile tendue
               ("215905076", "2023S00016"),           # Ronchin : hottes de cuisine
               ("110014016", "2023120008672000"),     # Intérieur : matériels des sites radars
               # déjà remis en concurrence, ou trop douteux pour être affiché
               ("750475360", "2021bnyIg4Oxqo01"),     # CARSAT Alsace-Moselle : ventilation du restaurant, sites repris par 26-23120
               ("176701209", "2024130019459100"),     # Prisons Grand Est : Bas-Rhin réattribué en janvier 2026 (lots 9 et 23)
               ("256701152", "2023S0374MPAOC"), ("256701152", "2023S0374MPAOC00"),       # Même objet réattribué en avril 2026 (2026S0114MPAOC)
               ("397758459", "2023Q00056000000"),     # Ekidom, Poitiers : réattribué le 16/10/2026 (2026Q00496000000)
               ("397758459", "2023Q00057000000"),     # Ekidom, Poitiers : réattribué le 19/10/2026 (2026Q00497000000)
               ("261400931", "20250079001000"),       # EPSM de Caen : 268 254 €, le même contrat que 2812937 (63 713 €, comme le précédent)
               ("218300911", "2024"), ("218300911", "202408"),   # Pierrefeu : 19 563 € par an, le même contrat que 20240801 (3 ans)
              ("217500016", "2026T01870"),
               # Dreux : 250 000 € est le lot 1, « diagnostic et renouvellement des bornes », un chantier unique ; l'entretien est le
               # lot 2, 50 000 €, absent de la source (23-67748, contrôle n° 54)
               ("212801344", "2023mpa230600"),
               # CAF du Nord : copie du contrat 2623709 codée « menuiserie », au titre sans « accord-cadre » ; elle le remplaçait
               ("534175179", "2023xg0_0rX1xy00"),
               # Behren-lès-Forbach : 36 mois dans la dernière consultation avant la signature (22-168838), 48 déclarés ;
               # à 36 mois le contrat est fini depuis 02/2026 (contrôle n° 52)
               ("215700584", "2022-2200"),
               # Copies de contrats dont la fiche est corrigée à la main (contrôle n° 50) : sous un autre titre ou un autre
               # montant, elles ne fusionnent plus avec elle. Nord, Eure.
               *(("225900018", r) for r in (
                   "202210160010000 202210160010001 202210160020000 202210160020001 202210160020002 "
                   "202210160030000 202210160030001 202210160040000 202210160040001 202210160040002 "
                   "202210160040003 202210160050000 202210160050001 202210160050002 202210160060000 "
                   "202210160060001 202210160060002 202210160060003 202210160070000 202210160070001 "
                   "202210160070002 202210160070003 202210160080000 202210160080001 202210160090001 "
                   "202210160100002 202210160100003 202210160100004 ").split()),
               *(("252701974", f"2023SMEP{n}") for n in range(1, 7)),
               # Vaucresson : un seul contrat déclaré en quatre parts (P2, P3, travaux, bons de commande), une seule fiche
               *(("219200763", r) for r in ("202300111 20230011100 20230011101 20230011200 20230011201 202300113 20230011300 "
                                            "20230011301 202300114 20230011400 2023S06187").split()),
               # Saint-Denis : illuminations de Noël, écartées partout ailleurs ; une coquille (« illuminutions ») les sauvait
               ("219300662", "202323-00159"), ("219300662", "202323-0015900"),
               # Université de Rouen : onduleurs Galaxy et logiciels APC, tenus par leur fabricant, seul à répondre (22-103303)
               ("197619042", "2022Z09nFIe2yw00"),
               # Collèges du Nord, programme de travaux « au titre de l'année 2022 », « aucune reconduction » (23-29834, 23-29835)
               ("225900018", "202304380280000"), ("225900018", "2023032501700"),
               # Givors : 24 mois et 3 renouvellements de durée non précisée (25-44282) : fin réelle inconnue
               ("216900910", "2025A"), ("216900910", "2025AO0"),
               ("219400413", "2025S01926"),       # Ivry : location de décors de fête
               ("446320285", "202289982800"),      # L'Avesnoise : même contrat que 26-1146627 (Promocil, qui l'a absorbée)
               # Parts de la police, de la gendarmerie et des finances dans les accords régionaux Auvergne-Rhône-Alpes :
               # mêmes numéros de lots (D3, E4, 7-1B) que les fiches de la préfecture de région, seule à relancer.
               ("157000340", "2024130019260800"),
               ("130020332", "2023130019170100"),
               ("130020332", "2023130019176000"),
               ("157000340", "2024130019278100"),
               ("130020332", "2023130019177000"),
               ("157000340", "2024130019278200"),
               ("130020332", "2023130019175200"),
               ("157000340", "2024130019265900"),
               ("157000340", "2024130019272300"),
               ("130020332", "2023120009056000"),
               ("130020332", "2023120009151000"),
               ("130020332", "2023120009054200"),
               ("130020332", "2023120009049200"),
               ("130020332", "2023120009051300"),
               ("130020332", "2023130019173100"),
               ("130020332", "2023130019174000"),
               ("130020332", "2023130019176100"),
               ("130020332", "2023130019175100"),
               ("130010119", "2023170012549000"),
               ("130010119", "2023170012537100"),
               # Part de la police (06, 83) et de la gendarmerie (83) dans le lot 4 de l'accord régional Provence-Alpes-Côte d'Azur
               # (23-121922, même titulaire), lu le 28/12/2026
               ("130020357", "2023130019009500"), ("130020357", "2024130019130000"), ("130020357", "2024130019131000"),
               ("263400160", "20232023S0779600"),  # CHU de Montpellier : révision de pompes et moteurs
               # Part d'un service dans un accord-cadre régional de l'État : même entreprise que le lot régional, déjà
               # affiché, et rien à gagner seul (1 050 € sur 4 ans à Montbard). Lu dans la source le 24/12/2026.
               ("157000340", "2023120008803500"), ("157000340", "2023120008813300"), ("157000340", "2023120008937300"), ("157000340", "2023120008813400"),
               ("110000288", "2023120008930400"),
               ("130027568", "2023180007514100"),
               ("130026883", "2024130019379100"),
               ("176902310", "2023130018480200"), ("176902310", "2023130018470400"),
               ("110010014", "2023120008991300"), ("110010014", "2023120008987700"), ("110010014", "2023120008996100"),
               # Fleury : copies à 500 000 € des lots 1 et 2, déjà affichés à 2 000 000 € (23-50645)
               ("211101456", "2023-10101"), ("211101456", "2023-10201"), ("211101456", "2023-10202"),
               ("212801344", "20222022m1600")}   # Dreux, tribune du parc des expositions : pas un travail d'électricien

# Chiffres pris dans une version remplacée ou dans le texte de l'objet : aucune copie en vigueur ne les porte, c'est normal.
# Accords-cadres à bons de commande selon leur avis, que la source n'indique pas (contrôle n° 49, avis lus un par un).
ACCORDS_LUS = {(s, r) for s, refs in {
    "219400413": "2022S05539",                      # Ivry-sur-Seine, 22-94539 : 3 000 000 € de commandes au plus sur 4 679 300 €
    "213701220": "202406TX-2024200 202406TX2",      # 23-178980, accord-cadre
    "445520398": "241009586", "446320285": "249947653 249947708 2499477210 2499477311 2499477916 2499478521 2499478723 2499478824",    # 202137-2024, 419778-2024
    # Domanys : le même montant, 180 000 €, pour cinq lots et trois entreprises : un maximum de commandes
    # avis européens 476581-2023 (Domanys) et 714391-2022 (Grand Dole Habitat), lus le 28/12/2026 (outils/ted_accords.py)
    "883333783": "2026-2026070238 2026-2026070329 2026-2026070330 2026-2026070331 2026-2026070332 "
                 "2023202300041700 2023202300041800 2023202300040900 2023202300041000 2023202300041100 2023202300041200 "
                 "2023202300040000 2023202300040100 2023202300040200 202398560700 2023202300039300 "
                 "2023202300005500 2023202300006000 2023202300005600 2023202300005700",
    "223700014": "2023219",                                          # Indre-et-Loire, lot 6 (54668-2024)
    "278300017": "20237ryiYCNLC700",                                # Toulon Habitat Méditerranée : « montant maximum sur 4 ans » (585251-2023)
    "467800561": "2023P2022S65100 2023P2022S65200",                 # FDI Habitat : forfait et commandes, 100 000 € par an au plus par lot (76942-2023)
    # Case « accord-cadre » de l'avis BOAMP, lue le 30/12/2026 (outils/accords_boamp.py) ; Velaux et la Somme : pour les dépannages seulement
    "218707503": "2023A01",                                         # Commune D Isle (Mairie) (23-52550)
    "211301122": "2024ENTRCHAUFF",                                  # Commune de Velaux (Mairie) (24-33115)
    "210600045": "2024231180001200",                                # Commune d'Antibes (Mairie) (23-117160)
    "200039865": "202323517A",                                      # Euro-Métropole de Metz (23-61888)
    "228000014": "2023S00369",                                      # Département de la Somme (23-128256)
    "215903683": "2024T00024",                                      # Commune de la Madeleine (Mairie) (23-12322)
    "213500499": "2023202300002",                                   # Commune de Cancale (Mairie) (23-9525)
    "219505005": "202323M002L100",                                  # Commune de Pontoise (Mairie) (23-72274)
    "130006513": "20232023S2773100",                                # Établissement Public du Chateau de Fontainebl (23-130456)
    "219200730": "202323CP000007",                                  # Commune de Suresnes (Mairie) (23-2976)
    "214401846": "2023031409MVG 2023031409MVE 2023031409MVM",        # Saint-Nazaire : bons de commande, minimum et maximum par lot (548806-2023)
    "223800012": "2023065",                                          # Isère : exécuté par bons de commande (444422-2023)
    "212201131": "20232023000106",                                   # Lannion, lot 6 (365190-2023)
    "219200763": "20230013",                                         # Vaucresson, éclairage public (386161-2023)
    "130029754": "20232023S2375200 20232023S2377000 20232023S2377200 2023S23772",
    "130029796": "2023oqNcljJfwD00",
    "227300019": "2023041 2023039",
    "262600133": "2023008800 20240131 20240132 20240133 20240134 20240135 20240136 20240137 20240138",
    "225005024": "202302",
    "266900257": "20230179 20230150",
    "220600019": "202323A0025L01 202323A0025L02",
    "244500468": "2023M23164GR 2023M23168GR 2023M23166GR 2023M23170GR 2023M23171GR 2023M23174GR",
    "214502346": "2023V23173GR 2023V23174GR",
    "214500688": "20",
    "200067205": "2023K23022",
    "200063345": "2024AO-01-G3 2024AO-01-G012",
    "265613372": "20232023S2707900",
    "217401736": "202323_117",
    "219740156": "2023147",
    "211301106": "2023222000 2023222200",
    "228300018": "202320230105 202320230106",
    "218300507": "1782726279d4lqr4ti9b6t",
    "783169196": "2023PA36XiqLcr00",
    # contrôle n° 50, avis lus : 23-93222, 23-109104, 24-88303, 24-42043, 24-121057, 23-93117, 23-66645, 22-167642, 23-740,
    # 22-128593, 20-115244, 23-56882. Les marchés mixtes (forfait et bons de commande) n'y sont pas : le forfait est sûr.
    "264400136": "20232023T3058400 20232023T3056600 20232023T3056900",
    "229501275": "2023T07109 2023T07110",
    "272800046": "2024_82700000000",
    "214400459": "24-1026275",
    "214501694": "20240140",
    "217402882": "2023002023320100",
    "180090045": "20232023S1831500",
    "280600511": "2023_033",
    "219711231": "202323MF02",
    "200089456": "202322109ADPL",
    "266201938": "202020560300",
    "219300662": "202323-00159",
    "263700288": "202323_08",
    "213301195": "202309ACTVX1 202309ACTVX4 202309ACTVX6",
}.items() for r in refs.split()}

# Nombre d'entreprises ayant répondu : la source donne souvent le total de la consultation, tous lots réunis (contrôle n° 50 :
# 16 fiches contredites par leur avis d'attribution sur 70 comparées). Il n'est affiché que si l'avis le confirme.
OFFRES_LUES = {(s, r) for s, refs in {
    "198013443": "202524198000",
    "200023414": "2023M2306600",
    "200040277": "20234200",
    "200042935": "2023S00027",
    "213400575": "2022S00039",
    "213401292": "202525SC06",
    "213702814": "20214ENGIE",
    "213803828": "202322CT2300",
    "214400368": "2019201910",
    "214501694": "20240140",
    "216902569": "202316_L01 202508_L2",
    "217605401": "20230",
    "219102019": "2022DC2212",
    "219200763": "202300112",
    "219300662": "202323-00159",
    "219711231": "202525MF05",
    "219733029": "202424DCV001",
    "225005024": "202302",
    "225900018": "2022101600100 2022101600200 2022101600300 2022101600400 2022101600500 2022101600600 2022101600700 2022101600800 202210160090000 202210160100000",
    "226500015": "2023230074",
    "229102280": "20232705100",
    "247100589": "2023S00021",
    "262600133": "20240131 20240132 20240133 20240134 20240136 20240137",
    "279200224": "2023-9161-01 2023-9164-00 2023-9162 2023-9163-01",
}.items() for r in refs.split()}

# Contrats que la source rattache à un accord-cadre qui n'existe pas chez cet acheteur : le filtre des commandes les cachait
# (29/12/2026, 664 lignes sur 764). Chacun est lu dans son avis ; les autres restent cachés : vraies commandes, copies, travaux, relances.
SANS_ACCORD_PARENT = {(siren, r) for siren, refs in {
    "413782509": "23S0063LOT2 23S0063LOT4 24S 24S0082LO 24S0082LOT1 24S0082LOT2 24S0082LOT3 24S0082LOT4 24S0082LOT5",    # LMH ; Vallon Vert 410551-2025
    "495176158": "2023170",                                                                    # Orne Habitat, plomberie, lot 1
    "630802262": "2023202302005 2023202302006 2023202302007 2023202302008",                    # Altéal, chauffage (465832-2023, 54687-2024)
    "780705703": "24-177-00 24-179-00 24-182-00 24-187-00",                                              # Inolya, une fiche par métier (758229-2024)
    # Promocil (202137-2024) et L'Avesnoise (419778-2024) : une fiche par lot, la source en a une par entreprise
    "445520398": "241009586 2410095538 24100955611 24100956116 24100956621 24-1009568-23 24100956924",
    "446320285": "249947653 249947708 2499477210 2499477311 2499477916 2499478521 2499478723 2499478824",
    "200029320": "20240262 20240264 20240266", "261300081": "20240263 20240267",               # hôpitaux d'Aix et de Pertuis (23-147237)
    "200047165": "24-1053782-1",                                                               # EPDEF, plomberie (23-178743)
    "200057438": "2024PA0050000000", "212309603": "202402", "215903782": "24-1038011",         # 24-53469, 24-83251, 24-57434
    "261300073": "2404", "276200037": "2024202300018",                                         # 24-6601, 780087-2023
    "278000013": "2024071000000000",                                                           # Baie de Somme Habitat (24-47584)
    # Baie de Somme 2024052 (couverture) reste caché : aucun avis, et la même entreprise y a depuis 03/2024 le même contrat, même
    # montant, jusqu'en 03/2028 (2024018). Contrôle n° 67.
    "200014926": "24IRV02LOT1 24IRV02LOT02", "245701362": "2024CA137 2024GC149",               # 24-31920, 24-94897 et 24-91007
}.items() for r in refs.split()}

# Contrats d'entretien dont le titre ne contient aucun mot d'entretien, lus dans leur avis. Joué-lès-Tours (regard extérieur du
# 29/12/2026) : la fiche du lot 1 portait le nom des deux lots, et le lot 2, tenu par une autre entreprise, n'était nulle part (23-178980).
TITRES_SANS_MOT = {("213701220", "202406TX2")}

# Contrats dont la source juge le montant « suspect » (il est seulement élevé), comparés à leur avis d'attribution le 29/12/2026.
# Les autres restent écartés, mais listés dans out/montants_suspects.json : jusque-là, ils disparaissaient sans trace.
MONTANTS_CONFIRMES = {
    ("248900334", "20240920231"),        # Grand Sénonais, 24-22405 : 854 396,40 € TTC de forfait + 4 000 000 € HT de maximum
    ("217701697", "168976884400400"),    # Émerainville, 23-102698 : 1 250 000 € par an au maximum
    ("213000326", "2023qbhev0000000"),   # Beaucaire, 23-175766, lot 2
    ("216202507", "2022S00006"),         # Courrières, 22-106727 : 2 315 227 € à la signature
    ("219200466", "202396661600"),       # Malakoff, 23-147520, lot 7
    ("219400678", "2021ZtCB91QD2F00"),   # Saint-Mandé, 21-105101 : 3 590 949 € sur 6 ans à la signature
    ("195112966", "20192019S1683000"),   # Université de Reims, 19-129867, lot 2
    ("219400413", "2022S05539"),         # Ivry-sur-Seine, 22-94539
}
# Lus et laissés dehors : Évreux (relancé, 26-79249, début le 01/07/2027), Malakoff lot 9 (relancé, 26-76739), Carhaix (relancé
# en 2024 au TED, 87878-2024), EPDAHAA (relancé, 23-178743), Louvroil (déjà affiché sous 20215600).
# Nombre d'entreprises d'un lot, écrit dans l'avis d'attribution, quand la source fait une ligne par entreprise.
TITULAIRES_LUS = {
    ("445520398", "241011718"): 8, ("445520398", "241009586"): 4, ("445520398", "2410095538"): 5, ("445520398", "24100955611"): 6,
    ("445520398", "24100956116"): 2, ("445520398", "24-1009568-23"): 2, ("445520398", "24100956924"): 2,
    ("780705703", "24-182-00"): 6,
}

# Date de fin écrite dans l'avis, quand elle tombe un autre mois que signature + durée (contrôle n° 50 : le contrat commence
# souvent après la signature). 420 contrats comparés à leur avis.
FINS_LUES = {
    # Fort de Romainville, aux Lilas (TED 296844-2019) : début le 01/10/2019, 93 mois (contrôle n° 93)
    ("582008728", "2019pjNlt5OJ6H00"): "2027-06-30",
    # Ardèche, chauffage : « au maximum le 30/06/2027 » (23-52659, contrôle n° 92) ; le suivant commence le 01/07/2027 (26-124850)
    **{("220700017", f"2023B0{n}"): "2027-06-30" for n in (58, 61, 62)},
    ("212400378", "2023MA230071"): "2027-06-30",         # Bergerac : 3 ans et 9 mois à compter du 1er octobre 2023 (23-55029, contrôle n° 86)
    ("362801011", "2022umvpp0000000"): "2027-12-31",     # Vivest : 3 ans fermes « à compter du 1er janvier 2023 », puis 2 ans (471714-2022, contrôle n° 84)
    ("413782509", "24S"): "2027-06-30",                  # Vallon Vert (626112-2024)
    ("495176158", "2023170"): "2027-12-31",
    **{("630802262", f"202320230{2000 + n}"): "2027-12-31" for n in (5, 6, 7, 8)},
    ("276200037", "2024202300018"): "2027-12-31",        # Terre d'Opale Habitat (780087-2023)
    ("245701362", "2024CA137"): "2027-06-30", ("245701362", "2024GC149"): "2027-05-31",        # Thionville
    ("278000013", "2024071000000000"): "2027-06-01",
    ("413782509", "23S0063LOT2"): "2027-11-14", ("413782509", "23S0063LOT4"): "2027-11-14",      # signés le 14/11/2023 ; la source porte la date d'un avenant
    **{("413782509", f"24S0082{x}"): "2027-12-31" for x in "LO LOT1 LOT2 LOT3 LOT4 LOT5 LOT6".split()},     # LMH : « jusqu'au 31.12.2025 et reconduction tacite de 24 mois »
    # Orne Habitat : les marchés signés le 02/04/2024 finissent le 31/12/2027 comme les autres (128928-2024)
    **{("495176158", r): "2027-12-31" for r in ("2023186", "202318600", "2023188", "202318800")},
    ("216902569", "202316_L0400"): "2027-06-30",         # Vaulx-en-Velin, lot 4 : même accord-cadre que les lots 1 et 3
    # Contrôle n° 65 : dates écrites dans l'avis d'origine, le contrat commence après la signature (5 943 avis comparés)
    ("215104217", "2022S00015"): "2027-06-30",           # Reims, froid : 01/07/2022 au 30/06/2027 (22-11940)
    ("195112966", "20192019S1669900"): "2027-09-30", ("195112966", "20192019S1683000"): "2027-09-30", ("195112966", "20192019S1683300"): "2027-09-30",      # 19-45526
    ("261300024", "2022130500"): "2027-09-01",           # Aubagne, hôpital (22-74489)
    ("212800510", "20232022MABO31"): "2027-10-30",       # Bonneval (22-80641)
    ("598201325", "202072531200"): "2027-06-30",         # Evolea : « se terminera le 30 juin 2027 » (20-61686)
    ("215901604", "20222022-03L01"): "2027-06-30",       # Crespin (22-97320)
    ("274900034", "202323005400"): "2027-04-02",         # Meldomys : du 03/04/2023 au 02/04/2027 (22-169784)
    ("216900340", "202120200270100"): "2027-07-31",
    ("216900340", "202120200270200"): "2027-07-31",
    ("216900340", "202120200270400"): "2027-07-31",      # Caluire : « prend fin le 31.7.27 » (220523-2021)
    # Comparaison du 28/12 : le titre dit « 01-12-24 … au 30-11-27 max », la fiche octobre 2027. Seul écart sur les 3 titres à date précise
    ("200036895", "2024_03_L01"): "2027-11-30",
    ("263400111", "2024240013"): "2028-03-31",      # GHT Ouest Hérault : du 01/04/2024, reconduit 3 fois un an (23-152294)
    ("219200763", "20230013"): "2027-06-30",      # Vaucresson : 4 ans à compter du 01/07/2023 (23-39785)
    ("220800049", "20250000163291"): "2027-11-01",      # Ardennes, onduleurs : reconduit au 02/11/2025 et au 02/11/2026 (25-63461)
    # Haute-Saône, chauffage : jusqu'au 30/06/2024, puis 3 reconductions d'un an (23-110927)
    **{("227000015", f"20231{n}00"): "2027-06-30" for n in (22, 23, 24, 25)},
    ("200023414", "2023M2306600"): "2027-09-30",      # Rouen, « Début d'exécution : octobre 2023 », 48 mois (23-50328)
    ("265613372", "20232023S1732100"): "2027-06-30", ("265613372", "20232023S1732200"): "2027-06-30",      # 23-52207
    # Contrôle n° 55 : la durée est celle de l'avis, la fin aussi ; le contrat commence après (ou avant) la signature.
    ("264500091", "2023S18060"): "2027-10-31", ("261400931", "20222022S0833600"): "2027-05-31",
    ("778600114", "20232023S2143400"): "2027-12-31", ("778600114", "20232023S2017500"): "2027-12-31",
    ("224100016", "2025AO431028"): "2027-05-31", ("224100016", "2025AO431029"): "2027-05-31",    # Loir-et-Cher, 24-141140
    # SIEDA (Aveyron), éclairage public : « DATE_DEBUT 2024-01-01, DATE_FIN 2027-12-31 » (23-110756 et 23-156353)
    # … et leurs copies d'origine, au suffixe « 00 »
    **{("200052090", f"2024EEP24LOT{n}{z}"): "2027-12-31" for n in ("1", "1B", "2", "2B", *range(3, 13)) for z in ("", "00")},
    ("252701974", "2023SMEP100"): "2027-06-30", ("252701974", "2023SMEP200"): "2027-06-30",      # 23-29198
    ("252701974", "2023SMEP300"): "2027-06-30", ("252701974", "2023SMEP400"): "2027-06-30",
    ("252701974", "2023SMEP500"): "2027-06-30", ("252701974", "2023SMEP600"): "2027-06-30",
    ("110000023", "2610299"): "2027-01-31", ("110000023", "2610289"): "2027-01-31",             # Sénat, 22-134433
    ("200042935", "2023S00027"): "2027-09-30",          # Haut-Bugey, début au 01/10/2023 (23-35936)
    ("261400931", "2740758"): "2027-04-30",             # CHU de Caen, 25-31736
    ("200089456", "202322109ADPL"): "2026-12-31",       # Seine-Eure, 22-128593
    ("130029754", "2522837"): "2027-10-31",             # Université de Lille, 24-42624
    ("216902569", "202316_L01"): "2027-06-30", ("216902569", "202316_L0300"): "2027-06-30",      # Vaulx-en-Velin, 23-142686
    ("216902569", "202508_L2"): "2027-06-30",           # Vaulx-en-Velin, 25-87725
    ("218902633", "2023S00004"): "2027-06-30",          # Monéteau, 23-78407
    ("200057859", "2022AOBAT0"): "2027-08-31",          # Cœur d'Essonne, 22-40865
    ("349338111", "2023000112312600"): "2027-12-31", ("349338111", "2023000112312700"): "2027-12-31",      # 23-93785
    ("349338111", "2023000112312800"): "2027-12-31",
    ("267200517", "202323A04501"): "2027-06-30",        # CCAS, appels malades, 23-103940
    ("217701119", "2023_3300"): "2028-01-04", ("217701119", "2023380000000001"): "2028-01-04",   # Chessy, 23-128046
    ("392456372", "2023080000000001"): "2027-08-31",            # Pôle Habitat Colmar, du 01/09/2023 au 31/08/2027 (280275-2023)
    ("218300507", "1782726279d4lqr4ti9b6t"): "2027-10-16",      # Draguignan, 26-64005
}

CHIFFRES_DU_TEXTE = {("211403332", "2023M2023060100"),     # Honfleur, montant HT de l'avis
                     *(("445520398", r) for r in "241011718 241009586 2410095538 24100955611 24100956116 24-1009568-23 24100956924".split()),      # Promocil
                     ("214501694", "20240140"), ("272800020", "202316ch"), ("392456372", "2023080000000001"),
                     ("273000018", "20235075XX"), ("215701608", "2022XW2201100"),
                     *(("058811670", r) for r in (   # Erilia, voir CONTRATS_LUS
                         "2023198400", "202319800", "2023198300", "2023198600", "20231981000", "2023198900", "2023198700",
                         "2023198800", "2023200500", "2023200400", "20232001000", "2023200600", "2023200300", "2023200700",
                         "2023200900", "2023200800", "2023199800", "2023199400", "2023199300", "2023199500", "20231991000",
                         "2023199700", "202319900", "2023199900", "2023200100", "20232011000", "2023201600", "2023201500",
                         "2023201400", "2023201700", "2023201800", "2023201300", "2023201900",
                     )),
                     ("219300290", "20242024046"), ("228300018", "202420231448"),
                     ("211300553", "2023S10000"), ("211300553", "2023S10001"), ("200071884", "2024CC06"), ("782885735", "20232023T0960600"), ("782885735", "20232023T0960700"),
                     ("778600114", "20232023S2017500"), ("397758459", "2021L50001000000"), ("397758459", "2021L50002000000"), ("397758459", "2021L50003000000"),
                     ("275600047", "2024240639000000"), ("275600047", "2024240640000000"), ("275600047", "2024240641000000"), ("275600047", "2024240642000000"),
                     ("397758459", "2021L50010000000"), ("397758459", "2021L50011000000"), ("397758459", "2021L50012000000"),
                     ("397758459", "2021L50014000000"), ("397758459", "2021L50015000000"), ("110000015", "20232023S0344400"),
                     ("110000015", "20232023S0344500"), ("110000015", "20232023S0344600"), ("110000015", "20232023S0344700"),
                     ("200039782", "202019165000"), *(("191414085", f"20232023S1035{n}00") for n in range(5)),
                     ("130023385", "20232023S1015400"), ("311844997", "2023S28904"), ("200040277", "20234200"), ("219200763", "202300112"), ("200094332", "2023S00554"),
                     ("200094332", "2023S00555"), *(("225900018", r) for r in (
                         "2022101600100", "2022101600200", "2022101600300", "2022101600400",
                         "2022101600500", "2022101600600", "2022101600700", "2022101600800",
                         "202210160090000", "202210160100000")),
                     ("228300018", "202320230105"), ("210600045", "202424F109001"), ("261400931", "20222022S0833600"),
                     *(("130029754", r) for r in ("20232023S2375200", "20232023S2377000", "20232023S2377200", "2023S23772")),
                     ("265613372", "20232023S1732100"), ("265613372", "20232023S1732200"), ("130012354", "2023130018963500"),
                     ("264500091", "2023S18060"), ("279200224", "2023-9164-00"), ("279200224", "2023-9161-01"), ("279200224", "2023-9162"), ("279200224", "2023-9163-01"),
                     ("778600114", "20232023S2143400"), ("198013443", "2023202033000000"), ("198013443", "2023232032000000"), ("198013443", "2023232031000000"),
                     ("198013443", "2023232031"), ("219300738", "2020JqmlxemIov00"),
                     ("860200310", "202"), ("662012491", "2025T13645"),
                     *(("216900340", f"202120200270{n}00") for n in (1, 2, 4)), ("210600045", "202323F014001"),
                     ("219200367", "202320230066"),
                     ("267500452", "20232023T1883300"), ("267500452", "20232023T1883500")}

# Les bonnes copies de Saint-Barthélemy ne disent pas « entretien » dans leur titre : fusionnées avec la fiche, elles la
# faisaient retirer. Leurs chiffres sont déjà repris ci-dessus.
COPIES_REPRISES = {("200003200", "20230013"),     # Haras Lupin : le contrat commun avec Vaucresson, déjà affiché
                   ("200039782", "201919164900"),     # Bar-le-Duc : copie au montant d'une année (contrôle n° 51)
                   *(("219711231", f"202424MF09LT0{n}") for n in range(1, 8))}

# Semitan, quais provisoires : un accord-cadre pour Nantes Métropole, un pour elle-même (21-17908 et 21-18141)
DISTINCTS_LUS = {("314684960", "202121M8900600"), ("314684960", "202121SEB200500"),
                 ("262600133", "20240135"), ("262600133", "20240136")}      # Valence, lots 5 et 6 : même prix, deux hôpitaux
# Objet coupé par la source, complété après lecture des déclarations voisines : {(SIREN, référence): objet}.
OBJETS_LUS = {
    # Contrôle n° 93 : noms écrits en entier dans les avis TED 296844-2019 et BOAMP 23-9569
    ("582008728", "2019pjNlt5OJ6H00"): "Contrat d’exploitation de chauffage collectif pour l’ensemble immobilier Fort de Romainville, situé aux Lilas",
    ("219740156", "2023147"): "Réparation et gros entretien des installations électriques des établissements communaux de Saint-Paul",
    # Contrôle n° 88 (31/12) : sigle expliqué par l'avis 23-304 (« Pôle Technique De Toulon Ouest ») ; phrase à tirets répétée trois fois
    ("228300018", "202320221707"): "Maintenance des installations de contrôle d’accès des bâtiments, pôle technique de Toulon Ouest (lot 2)",
    ("219400819", "2026T08683"): "Entretien préventif et correctif, réfection des toitures terrasses, des chêneaux et des lignes de vie des bâtiments",
    # Vouvray : « DE CHAUFFAGE, D.E C S, DE VENTILATION DE TRAITEMENT DE L’AIR ET CONNEXES … TYPE PF/ P2 ET PF AVEC GARANTIE TOTALE/P3 » (30/12)
    ("213702814", "20214ENGIE"): "Contrat d’exploitation des installations de chauffage, d’eau chaude sanitaire, de ventilation et de traitement "
                                 "de l’air des bâtiments communaux - P2 et P3 avec garantie totale",
    ("214601023", "20242024010027"): "Accord-cadre de travaux sur les toitures des bâtiments communaux",        # « TOITURES BAT CNX »
    ("796950038", "2022EXPLCHAUFF200"): "Exploitation, entretien et maintenance des chaufferies collectives, avec ou sans production d’eau chaude "
                                        "sanitaire - Lot 2 : chaufferies au fioul domestique",      # « CPI CHAUFFERIE FIOUL D\\'ORIGINE DOMESTIQUE »
    ("796950038", "2022EXPLCHAUFF100"): "Exploitation, entretien et maintenance des chaufferies collectives, avec ou sans production d’eau chaude "
                                        "sanitaire - Lot 1 : réseau de chaleur urbain",
    ("211301106", "2023222000"): "Travaux courants d’entretien, de grosses réparations et d’investissement dans les bâtiments et sites divers de la commune de "
                                 "Trets - Lot 4 : serrureries, volets roulants, menuiseries intérieures et extérieures, vitrerie, miroiterie",      # 22-137986
    # Habitat Eurélien : « patrimoineLot Agglo / Lot Sud-Ouest: Lot 1: Lot Agglomération »
    ("434059192", "202394921200"): "Accord cadre à bons de commande pour des travaux de vérification des installations de plomberie des logements et parties communes sur le patrimoine - Lot 1 : Agglomération",
    ("434059192", "202394921300"): "Accord cadre à bons de commande pour des travaux de vérification des installations de plomberie des logements et parties communes sur le patrimoine - Lot 2 : Sud Ouest",
    # Valence : huit lots sous le même titre, un par hôpital, lus dans l'attribution 24-111838 (références et montants identiques)
    ("262600133", "20240131"): "Maintenance des équipements de distribution d'électricité HT/BT - Lot 1 : le groupement hospitalier Portes de Provence",
    ("262600133", "20240132"): "Maintenance des équipements de distribution d'électricité HT/BT - Lot 2 : le centre hospitalier d'Ardèche Méridionale",
    ("262600133", "20240133"): "Maintenance des équipements de distribution d'électricité HT/BT - Lot 3 : le centre hospitalier de Privas",
    ("262600133", "20240134"): "Maintenance des équipements de distribution d'électricité HT/BT - Lot 4 : le centre hospitalier des Cévennes Ardéchoises",
    ("262600133", "20240135"): "Maintenance des équipements de distribution d'électricité HT/BT - Lot 5 : l'hôpital de Rocher-Largentière",
    ("262600133", "20240136"): "Maintenance des équipements de distribution d'électricité HT/BT - Lot 6 : l'hôpital de Vallon-Pont-d'Arc",
    ("262600133", "20240137"): "Maintenance des équipements de distribution d'électricité HT/BT - Lot 7 : l'hôpital de Villeneuve-de-Berg",
    ("262600133", "20240138"): "Maintenance des équipements de distribution d'électricité HT/BT - Lot 8 : l'hôpital de Bourg-Saint-Andéol - Viviers",
    # CHU de Martinique : lots de 23-33290, reconnus à leur montant
    ("200034528", "20232023S0375000"): "Maintenance préventive et curative des installations de traitement d'air et de ventilation des hôpitaux du CHU de Martinique - Lot 1",
    ("200034528", "20232023S0375100"): "Maintenance préventive et curative des chambres froides et de la ventilation des cuisines des hôpitaux du CHU de Martinique - Lot 2",
    # contrôle n° 64 : deux accords-cadres distincts, même titre, même jour, même montant (21-17908 et 21-18141)
    ("314684960", "202121M8900600"): "Accord-cadre de travaux de pose, dépose et fourniture de quais provisoires en bois, pour le compte de Nantes Métropole",
    ("314684960", "202121SEB200500"): "Accord-cadre de travaux de pose, dépose et fourniture de quais provisoires en bois, pour la Semitan elle-même",
    ("780872743", "2023MGVlv3u2YE00"): "Entretien des chaudières et chauffe-eau individuels au gaz, ramonage et systèmes de ventilation (VMC et naturelle)",
    # deux lots sous le même titre (76942-2023)
    ("467800561", "2023P2022S65100"): "Maintenance et entretien courant des chaufferies collectives de FDI Habitat - Lot 1 : prestations P1, P2 et P3",
    ("467800561", "2023P2022S65200"): "Maintenance et entretien courant des chaufferies collectives de FDI Habitat - Lot 2 : prestations P2 et P3",
    ("272800020", "202316ch"): "Entretien et dépannage des appareils individuels de chauffage et d’eau chaude - Lot 1 : équipements gaz",      # 471026-2023
    ("272800020", "202317cha"): "Entretien et dépannage des appareils individuels de chauffage et d’eau chaude - Lot 2 : équipements électriques et fioul",
    # Lots nommés dans les attributions du TED, reconnus par le montant : Nantes 531038-2021, Lille 195764-2019, Ophis 14468-2024
    ("274400027", "2021234NMH00"): "Exploitation des installations de chauffage et d’eau chaude collectifs - Lot 1 : agence Goudy et antenne Malakoff, 2 552 logements",
    ("274400027", "2021235NMH00"): "Exploitation des installations de chauffage et d’eau chaude collectifs - Lot 2 : agence Bottière, 3 689 logements",
    ("274400027", "2021236NMH00"): "Exploitation des installations de chauffage et d’eau chaude collectifs - Lot 3 : agence Cartier, 3 582 logements",
    ("274400027", "2021237NMH00"): "Exploitation des installations de chauffage et d’eau chaude collectifs - Lot 4 : agence Jamet, 2 975 logements",
    ("274400027", "2021238NMH00"): "Exploitation des installations de chauffage et d’eau chaude collectifs - Lot 5 : agence Watteau, 2 969 logements",
    ("274400027", "2021239NMH00"): "Exploitation des installations de chauffage et d’eau chaude collectifs - Lot 6 : agence Feyder, 1 721 logements",
    ("274400027", "2021240NMH00"): "Exploitation des installations de chauffage et d’eau chaude collectifs - Lot 7 : résidences pour personnes âgées, 758 logements",
    ("413782509", "2019S0149LOT600"): "Exploitation des installations de chauffage et d’eau chaude avec garantie totale, sous-stations de chauffage urbain - Lot 1 : Lille Porte des Postes",
    ("413782509", "2019S0149LOT200"): "Exploitation des installations de chauffage et d’eau chaude avec garantie totale, sous-stations de chauffage urbain - Lot 2 : Lille Mouchonnière et Croisette",
    ("413782509", "2019S0149LOT300"): "Exploitation des installations de chauffage et d’eau chaude avec garantie totale, sous-stations de chauffage urbain - Lot 3 : Lille Euracentre",
    ("413782509", "2019S0149LOT400"): "Exploitation des installations de chauffage et d’eau chaude avec garantie totale, sous-stations de chauffage urbain - Lot 4 : Roubaix Est",
    ("413782509", "2019S0149LOT500"): "Exploitation des installations de chauffage et d’eau chaude avec garantie totale, sous-stations de chauffage urbain - Lot 5 : Roubaix Nations Unies et Villeneuve-d’Ascq",
    ("779186394", "202403900"): "Plâtrerie, peinture, revêtements muraux et sols : restauration, entretien courant et gros entretien des logements - Lot 1 : agence Clermont Sud",
    ("779186394", "202404000"): "Plâtrerie, peinture, revêtements muraux et sols : restauration, entretien courant et gros entretien des logements - Lot 2 : agence Clermont Nord",
    ("779186394", "202404100"): "Plâtrerie, peinture, revêtements muraux et sols : restauration, entretien courant et gros entretien des logements - Lot 3 : agence de Riom, secteur 1",
    ("779186394", "202404200"): "Plâtrerie, peinture, revêtements muraux et sols : restauration, entretien courant et gros entretien des logements - Lot 4 : agence de Riom, secteur 2",
    ("779186394", "202404300"): "Plâtrerie, peinture, revêtements muraux et sols : restauration, entretien courant et gros entretien des logements - Lot 5 : agence de Cournon",
    ("779186394", "202404400"): "Plâtrerie, peinture, revêtements muraux et sols : restauration, entretien courant et gros entretien des logements - Lot 6 : agence de Thiers",
    ("779186394", "202404500"): "Plâtrerie, peinture, revêtements muraux et sols : restauration, entretien courant et gros entretien des logements - Lot 7 : agence d’Issoire",
    ("058811670", "2023198400"): "Travaux d’entretien courant dans les logements d’Erilia : plomberie - Lot 4 : Lyon et l’Ouest lyonnais",
    ("058811670", "202319800"): "Travaux d’entretien courant dans les logements d’Erilia : plomberie - Lot 1 : Grenoble",
    ("058811670", "2023198300"): "Travaux d’entretien courant dans les logements d’Erilia : plomberie - Lot 3 : Villeurbanne, Rillieux-la-Pape, Caluire-et-Cuire, Vaulx-en-Velin et Décines-Charpieu",
    ("058811670", "2023198600"): "Travaux d’entretien courant dans les logements d’Erilia : plomberie - Lot 6 : Montesson, La Celle-Saint-Cloud, Le Chesnay et Verneuil-sur-Seine",
    ("058811670", "20231981000"): "Travaux d’entretien courant dans les logements d’Erilia : plomberie - Lot 10 : Franconville, Montmagny et Soisy-sous-Montmorency",
    ("058811670", "2023198900"): "Travaux d’entretien courant dans les logements d’Erilia : plomberie - Lot 9 : Montreuil, Noisy-le-Sec, Livry-Gargan, Vaujours, Pantin, Les Pavillons-sous-Bois et Villemomble",
    ("058811670", "2023198700"): "Travaux d’entretien courant dans les logements d’Erilia : plomberie - Lot 7 : Massy, Verrières-le-Buisson, Brétigny-sur-Orge, Brunoy, Bures-sur-Yvette, Villabé, Crosne et Ollainville",
    ("058811670", "2023198800"): "Travaux d’entretien courant dans les logements d’Erilia : plomberie - Lot 8 : Neuilly-sur-Seine, Boulogne-Billancourt, Ville-d’Avray, Clichy, Montrouge et Asnières-sur-Seine",
    ("058811670", "2023200500"): "Travaux d’entretien courant dans les logements d’Erilia : électricité, courant fort et courant faible - Lot 5 : Paris 2e, 10e, 18e, 20e et Villejuif (94)",
    ("058811670", "2023200400"): "Travaux d’entretien courant dans les logements d’Erilia : électricité, courant fort et courant faible - Lot 4 : Lyon et l’Ouest lyonnais",
    ("058811670", "20232001000"): "Travaux d’entretien courant dans les logements d’Erilia : électricité, courant fort et courant faible - Lot 10 : Franconville, Montmagny et Soisy-sous-Montmorency",
    ("058811670", "2023200600"): "Travaux d’entretien courant dans les logements d’Erilia : électricité, courant fort et courant faible - Lot 6 : Montesson, La Celle-Saint-Cloud, Le Chesnay et Verneuil-sur-Seine",
    ("058811670", "2023200300"): "Travaux d’entretien courant dans les logements d’Erilia : électricité, courant fort et courant faible - Lot 3 : Villeurbanne, Rillieux-la-Pape, Caluire-et-Cuire, Vaulx-en-Velin et Décines-Charpieu",
    ("058811670", "2023200700"): "Travaux d’entretien courant dans les logements d’Erilia : électricité, courant fort et courant faible - Lot 7 : Massy, Verrières-le-Buisson, Brétigny-sur-Orge, Brunoy, Bures-sur-Yvette, Villabé, Crosne et Ollainville",
    ("058811670", "2023200900"): "Travaux d’entretien courant dans les logements d’Erilia : électricité, courant fort et courant faible - Lot 9 : Montreuil, Noisy-le-Sec, Livry-Gargan, Vaujours, Pantin, Les Pavillons-sous-Bois et Villemomble",
    ("058811670", "2023200800"): "Travaux d’entretien courant dans les logements d’Erilia : électricité, courant fort et courant faible - Lot 8 : Neuilly-sur-Seine, Boulogne-Billancourt, Ville-d’Avray, Clichy, Montrouge et Asnières-sur-Seine",
    ("058811670", "2023199800"): "Travaux d’entretien courant dans les logements d’Erilia : menuiserie, serrurerie, ferronnerie - Lot 8 : Neuilly-sur-Seine, Boulogne-Billancourt, Ville-d’Avray, Clichy, Montrouge et Asnières-sur-Seine",
    ("058811670", "2023199400"): "Travaux d’entretien courant dans les logements d’Erilia : menuiserie, serrurerie, ferronnerie - Lot 4 : Lyon et l’Ouest lyonnais",
    ("058811670", "2023199300"): "Travaux d’entretien courant dans les logements d’Erilia : menuiserie, serrurerie, ferronnerie - Lot 3 : Villeurbanne, Rillieux-la-Pape, Caluire-et-Cuire, Vaulx-en-Velin et Décines-Charpieu",
    ("058811670", "2023199500"): "Travaux d’entretien courant dans les logements d’Erilia : menuiserie, serrurerie, ferronnerie - Lot 5 : Paris 2e, 10e, 18e, 20e et Villejuif (94)",
    ("058811670", "20231991000"): "Travaux d’entretien courant dans les logements d’Erilia : menuiserie, serrurerie, ferronnerie - Lot 10 : Franconville, Montmagny et Soisy-sous-Montmorency",
    ("058811670", "2023199700"): "Travaux d’entretien courant dans les logements d’Erilia : menuiserie, serrurerie, ferronnerie - Lot 7 : Massy, Verrières-le-Buisson, Brétigny-sur-Orge, Brunoy, Bures-sur-Yvette, Villabé, Crosne et Ollainville",
    ("058811670", "202319900"): "Travaux d’entretien courant dans les logements d’Erilia : menuiserie, serrurerie, ferronnerie - Lot 6 : Montesson, La Celle-Saint-Cloud, Le Chesnay et Verneuil-sur-Seine",
    ("058811670", "2023199900"): "Travaux d’entretien courant dans les logements d’Erilia : menuiserie, serrurerie, ferronnerie - Lot 9 : Montreuil, Noisy-le-Sec, Livry-Gargan, Vaujours, Pantin, Les Pavillons-sous-Bois et Villemomble",
    ("058811670", "2023200100"): "Travaux d’entretien courant dans les logements d’Erilia : peinture et revêtement de sols - Lot 1 : Grenoble",
    ("058811670", "20232011000"): "Travaux d’entretien courant dans les logements d’Erilia : peinture et revêtement de sols - Lot 10 : Franconville, Montmagny et Soisy-sous-Montmorency",
    ("058811670", "2023201600"): "Travaux d’entretien courant dans les logements d’Erilia : peinture et revêtement de sols - Lot 6 : Montesson, La Celle-Saint-Cloud, Le Chesnay et Verneuil-sur-Seine",
    ("058811670", "2023201500"): "Travaux d’entretien courant dans les logements d’Erilia : peinture et revêtement de sols - Lot 5 : Paris 2e, 10e, 18e, 20e et Villejuif (94)",
    ("058811670", "2023201400"): "Travaux d’entretien courant dans les logements d’Erilia : peinture et revêtement de sols - Lot 4 : Lyon et l’Ouest lyonnais",
    ("058811670", "2023201700"): "Travaux d’entretien courant dans les logements d’Erilia : peinture et revêtement de sols - Lot 7 : Massy, Verrières-le-Buisson, Brétigny-sur-Orge, Brunoy, Bures-sur-Yvette, Villabé, Crosne et Ollainville",
    ("058811670", "2023201800"): "Travaux d’entretien courant dans les logements d’Erilia : peinture et revêtement de sols - Lot 8 : Neuilly-sur-Seine, Boulogne-Billancourt, Ville-d’Avray, Clichy, Montrouge et Asnières-sur-Seine",
    ("058811670", "2023201300"): "Travaux d’entretien courant dans les logements d’Erilia : peinture et revêtement de sols - Lot 3 : Villeurbanne, Rillieux-la-Pape, Caluire-et-Cuire, Vaulx-en-Velin et Décines-Charpieu",
    ("058811670", "2023201900"): "Travaux d’entretien courant dans les logements d’Erilia : peinture et revêtement de sols - Lot 9 : Montreuil, Noisy-le-Sec, Livry-Gargan, Vaujours, Pantin, Les Pavillons-sous-Bois et Villemomble",
    # Caluire : 220523-2021 (TED)
    ("216900340", "202120200270100"): "Exploitation, entretien et maintenance des installations thermiques avec garantie totale - Lot 1 : Piscine municipale Isabelle Jouffroy",
    ("216900340", "202120200270200"): "Exploitation, entretien et maintenance des installations thermiques avec garantie totale - Lot 2 : Chaufferies collectives, ventilation et traitement de l’air",
    ("216900340", "202120200270400"): "Exploitation, entretien et maintenance des installations thermiques avec garantie totale - Lot 4 : Climatisation (hors groupe froid)",
    ("200036895", "2024_03_L01"): "Maintenance et entretien de l’éclairage public, des feux tricolores, des bornes de recharge (IRVE) et des armoires de fibre numérique - Lot 1",
    # Contrôle n° 63 : un titre commun à tous les lots ; leurs noms sont dans 22-155492 (Marne) et 23-87386 (Savoie)
    ("285100012", "2022_S_0019_0400"): "Travaux d’amélioration et d’entretien du patrimoine du SDIS de la Marne - Lot 4 : Menuiserie, plâtrerie, secteur Sud",
    ("227300019", "2023039"): "Petits travaux d’entretien, travaux de maintenance et travaux urgents dans les collèges et bâtiments départementaux - Lot 3 : Menuiserie bois, territoires de Chambéry et Deux Lacs",
    ("227300019", "2023041"): "Petits travaux d’entretien, travaux de maintenance et travaux urgents dans les collèges et bâtiments départementaux - Lot 5 : Couverture, zinguerie, charpente",
    # Indre-et-Loire : un titre commun à 14 contrats, trois lots de couverture fondus en une fiche ; contrats dans 24-8735,
    # numéros des lots dans 23-128823
    **{("223700014", r): "Patrimoine départemental, travaux d’entretien et de grosses réparations 2024-2027 - Lot " + lot
       for n, lot in ((216, "2 : Serrurerie, menuiserie aluminium"), (219, "6 : Couverture, secteur Nord"), (220, "7 : Couverture, secteur Sud"),
                      (221, "8 : Couverture, patrimoine ancien"), (227, "14 : Plomberie, secteur Sud"), (228, "15 : Plomberie, secteur Nord"))
       for r in (f"2023{n}", f"2023{n}00")},
    ("130022478", "20232023S1367200"): "Maintenance des installations de chauffage, ventilation et climatisation de l’ensemble des CCI de l’Occitanie, hors Aveyron et Lozère",
    ("130022478", "20232023S1367400"): "Maintenance et entretien des installations de chauffage, ventilation et climatisation des CCI de l’Aveyron et de la Lozère",
    # Haute-Saône : un titre commun aux 4 lots ; leurs noms sont dans l'avis 23-110927
    ("227000015", "202312200"): "Maintenance des installations de chauffage des bâtiments du Département de la Haute-Saône - Lot 1 : sites vésuliens",
    ("227000015", "202312300"): "Maintenance des installations de chauffage des bâtiments du Département de la Haute-Saône - Lot 2 : sites de l’est du département",
    ("227000015", "202312400"): "Maintenance des installations de chauffage des bâtiments du Département de la Haute-Saône - Lot 3 : sites de l’ouest du département",
    ("227000015", "202312500"): "Maintenance des installations de climatisation des bâtiments du Département de la Haute-Saône - Lot 4",
    ("784971301", "20232023T1720300"): "Réalisation de travaux neufs, d’entretien et de maintenance d’électricité, d’éclairage et courants fort et faible sur l’ensemble du patrimoine immobilier de la Caisse Primaire d’Assurance Maladie de Seine-et-Marne - Secteur sud",
    # regard extérieur du 25/12 (électricien de Melun) : « secteur nord de… nord de quoi ? » La source coupe après « nord de la »
    ("784971301", "20232023T1720400"): "Réalisation de travaux neufs, d’entretien et de maintenance d’électricité, d’éclairage et courants fort et faible sur l’ensemble du patrimoine immobilier de la Caisse Primaire d’Assurance Maladie de Seine-et-Marne - Secteur nord",
    # contrôle n° 58 : la fourniture du bois n'est que dans le lot 1 (23-121171, 24-6998)
    ("231300021", "2023231963"): "Maintenance et exploitation des installations de chauffage et de ventilation, avec fourniture du bois combustible, du lycée Monte-Cristo à Allauch, contrat de type P1 MCI P2 P3 - Lot 1",
    ("231300021", "2023231964"): "Maintenance et exploitation des installations de chauffage et de ventilation du lycée Jean d’Ormesson à Châteaurenard, contrat de type P2 P3 avec intéressement - Lot 2",
    # contrôle n° 58 : un titre commun aux deux lots ; le nom de chacun est dans l'attribution 23-57651
    ("782885735", "20232023T0960600"): "Accord-cadre d'entretien des toits terrasses et des toitures des immeubles de la CPCAM des Bouches-du-Rhône - Lot 1",
    ("782885735", "20232023T0960700"): "Accord-cadre de travaux d'étanchéité sur les toitures des immeubles de la CPCAM des Bouches-du-Rhône - Lot 2",
    # contrôle n° 55 : fin coupée par la source, nom du lot complet dans l'avis 23-80977
    **{("174400002", ref): "Exploitation et maintenance des installations de chauffage-ventilation-climatisation des services et des établissements publics de l’État en régions Bretagne et Pays de la Loire. - " + lot
       for ref, lot in (("20232023S1740800", "Lot 1A Loire-Atlantique (44) Métropole nantaise, installations collectives tertiaires"),
                        ("20232023S1741000", "Lot 2A Loire-Atlantique (44) hors Métropole nantaise, installations collectives tertiaires"),
                        ("20232023S1741100", "Lot 2.B Loire-Atlantique (44) hors Métropole nantaise, installations pour logements individuels"))},
    # contrôle n° 54 : la source a échangé le nom de deux lots ; numéro de marché, entreprise et montant sont ceux de l'autre
    # lot dans l'avis d'attribution (23-179752 ; 22-71400). Mesuré sur 131 groupes de lots : ces deux cas.
    ("224900019", "170359933312200"): "Exploitation et maintenance des installations de chauffage, ventilation, eau chaude sanitaire et "
                                      "climatisation des bâtiments départementaux de Maine-et-Loire - Secteur Saumur",
    ("224900019", "170359933314700"): "Exploitation et maintenance des installations de chauffage, ventilation, eau chaude sanitaire et "
                                      "climatisation des bâtiments départementaux de Maine-et-Loire - Secteur Cholet",
    **{("200033579", r_): "Exploitation du chauffage de la piscine Desbin, 2022-2027"
       for r_ in ("202210774", "20221077400", "20221077401", "20221077402")},
    **{("200033579", r_): "Exploitation du chauffage de la piscine Daullé, 2022-2027"
       for r_ in ("202210775", "20221077500", "20221077501", "20221077502")},
    # contrôle n° 52 : titres à deux numéros de lots, caractères abîmés, sigle du bailleur
    ("219733029", "202424DCV001"): "Entretien et maintenance de la signalisation lumineuse tricolore de la ville de Cayenne",
    ("130006513", "20232023S2773100"): "Maintenance des installations de chauffage, ventilation, climatisation et relevage des eaux "
                                       "du château de Fontainebleau",
    ("349338111", "2023000112307702"): "Entretien avec garantie totale des installations gaz individuelles (chauffage, eau chaude, VMC gaz "
                                       "collectives) et à énergie renouvelable du patrimoine de Terres de Loire Habitat",
    ("883333783", "2026-2026070238"): "Travaux d'entretien du patrimoine locatif et administratif de DOMANYS : menuiseries bois, secteur Yonne Nord",
    ("883333783", "2026-2026070329"): "Travaux d'entretien du patrimoine locatif et administratif de DOMANYS : menuiseries PVC, agence d'Auxerre",
    ("883333783", "2026-2026070330"): "Travaux d'entretien du patrimoine locatif et administratif de DOMANYS : menuiseries PVC, agence d'Avallon",
    ("883333783", "2026-2026070331"): "Travaux d'entretien du patrimoine locatif et administratif de DOMANYS : menuiseries PVC, agence de Joigny",
    ("883333783", "2026-2026070332"): "Travaux d'entretien du patrimoine locatif et administratif de DOMANYS : menuiseries PVC, agence de Sens",
    # La Réunion, SEMAC : le texte des trois lots était collé à chaque titre (contrôle n° 51)
    ("380572453", "2024lvfba0000000"): "Entretien et maintenance des installations d'eau chaude sanitaire du patrimoine de la SEMAC, "
                                       "lot 1 : Saint-Benoît, Sainte-Anne, Sainte-Rose, Plaine-des-Palmistes",
    ("380572453", "2024xbtfi0000000"): "Entretien et maintenance des installations d'eau chaude sanitaire du patrimoine de la SEMAC, "
                                       "lot 2 : Saint-André, Sainte-Suzanne, Bras-Panon, Sainte-Marie, Saint-Denis",
    ("380572453", "2024pfi3s0000000"): "Entretien et maintenance des installations d'eau chaude sanitaire du patrimoine de la SEMAC, "
                                       "lot 3 : Saint-Joseph, Saint-Pierre, Le Tampon, La Possession, La Saline, Petite-Île",
    # nom du titulaire au milieu du titre (24/12/2026) : tout le fichier comparé aux titulaires, deux cas
    ("200052264", "20230105500"): "Accord-cadre relatif aux travaux d'entretien courant, de maintenance et de mise en conformité, lot 11",
    ("200052264", "202301055"): "Accord-cadre relatif aux travaux d'entretien courant, de maintenance et de mise en conformité, lot 11",
    ("271400020", "202392770800"): "Accord-cadre à bons de commande, travaux de remise en état des logements après les états des "
                                   "lieux de sortie, lot 5",
    ("219200763", "202300112"): "Exploitation et maintenance des équipements de génie climatique des bâtiments communaux, avec "
                                "garantie totale",
    # contrôle n° 50 : secteurs des lots repris des avis 23-29198, 23-111501, 23-127274, 23-128953, 22-141507 et 22-136531
    ("252701974", "2023SMEP100"): "Maintenance des installations d'éclairage public de l'Eure, lot 1 : secteurs "
                                    "Verneuil d'Avre et d'Iton, Mesnils-sur-Iton et Saint-André-de-l'Eure",
    ("252701974", "2023SMEP200"): "Maintenance des installations d'éclairage public de l'Eure, lot 2 : secteurs "
                                    "Louviers, Les Andelys, Gisors et Vernon",
    ("252701974", "2023SMEP300"): "Maintenance des installations d'éclairage public de l'Eure, lot 3 : secteurs "
                                    "Le Neubourg et Brionne",
    ("252701974", "2023SMEP400"): "Maintenance des installations d'éclairage public de l'Eure, lot 4 : secteurs "
                                    "Pont-Audemer et Bourg-Achard",
    ("252701974", "2023SMEP500"): "Maintenance des installations d'éclairage public de l'Eure, lot 5 : secteurs "
                                    "Bernay et Mesnil-en-Ouche",
    ("252701974", "2023SMEP600"): "Maintenance des installations d'éclairage public de l'Eure, lot 6 : secteurs "
                                    "Évreux, Conches-en-Ouche et Pacy-sur-Eure",
    ("200094332", "2023S00554"): "Maintenance et réparation des installations de chauffage des bâtiments de la Collectivité "
                                  "européenne d'Alsace, secteur Eurométropole",
    ("200094332", "2023S00555"): "Maintenance et réparation des installations de chauffage des bâtiments de la Collectivité "
                                  "européenne d'Alsace, secteur Haguenau",
    ("200094332", "2023S00557"): "Maintenance et réparation des installations de chauffage des bâtiments de la Collectivité "
                                  "européenne d'Alsace, secteur Saverne",
    ("200094332", "2023S00558"): "Maintenance et réparation des installations de chauffage des bâtiments de la Collectivité "
                                  "européenne d'Alsace, secteur Sélestat",
    ("227605409", "202337700"): "Accord-cadre à bons de commande pour l'entretien, la réparation et le remplacement de stores, "
                                 "volets et fermetures, zones de Rouen et de Dieppe (lot 1)",
    ("227605409", "202337900"): "Accord-cadre à bons de commande pour l'entretien, la réparation et le remplacement de stores, "
                                 "volets et fermetures, zone du Havre (lot 2)",
    ("211101456", "2023-10100"): "Éclairage public de la commune de Fleury, accord-cadre 2023-2026 (lot 1)",      # 23-50645, contrôle n° 80
    ("211101456", "2023-10200"): "Éclairage public des campings de Fleury, accord-cadre 2023-2026 (lot 2)",
    ("130025810", "2177896"): "Maintenance préventive et corrective des chéneaux des bâtiments administratifs de l'académie de "
                               "Normandie. Un des deux lots : Seine-Maritime et Eure, ou Calvados (la source ne dit pas lequel)",
    ("130025810", "2177901"): "Maintenance préventive et corrective des chéneaux des bâtiments administratifs de l'académie de "
                               "Normandie. Un des deux lots : Seine-Maritime et Eure, ou Calvados (la source ne dit pas lequel)",
    # contrôle n° 49 : phrase répétée, sigle interne (« FEP »), titres coupés complétés par l'avis 22-39797
    ("177504602", "2023120008912100"): "Maintenance préventive et curative des courants forts et faibles de la basilique "
                                       "Saint-Denis - Télésurveillance et levée de doute",
    ("219502416", "2024M0004"): "Gestion, maintenance, rénovation et petites extensions des installations d'éclairage public et "
                                "sportif et de mise en lumière de Fontenay-en-Parisis",
    ("214401093", "2022F00051"): "Maintenance des postes de transformation haute tension et des batteries de condensateurs sur les "
                                 "sites de la Ville de Nantes et de Nantes Métropole",
    ("214401093", "2022F00052"): "Maintenance des groupes électrogènes sur les sites de la Ville de Nantes et de Nantes Métropole",
    ("211301106", "2023222200"): "Travaux courants d'entretien, de grosses réparations et d'investissement dans les bâtiments et "
                                 "sites divers de la commune de Trets - Lot 6 : étanchéité des toitures, terrasses",
    ("778600114", "20232023S2017500"): "Maintenance des installations de ventilation des Caisses primaires d'assurance maladie "
                                       "de Bourgogne-Franche-Comté (lot 2)",      # 42 412,80 € au lot 2 (23-150744)
    ("778600114", "20232023S2143400"): "Maintenance des installations de climatisation des Caisses primaires d'assurance maladie "
                                       "de Bourgogne-Franche-Comté (lot 3)",      # 146 870,68 € au lot 3 (23-150744)
    # Nord : dix lots aux titres codés (« DBDK _ LOT 4 _ Maintenance insta. chauffage ») ; seul Cambrai est écrit.
    ("225900018", "2022101600500"): "Entretien et exploitation du chauffage, de la ventilation et de la climatisation "
                                "des bâtiments du Département, lot 5 (Flandre intérieure)",
    ("225900018", "2022101600600"): "Entretien et exploitation du chauffage, de la ventilation et de la climatisation "
                                "des bâtiments du Département, lot 6 (Lille centre)",
    ("225900018", "2022101600400"): "Entretien et exploitation du chauffage, de la ventilation et de la climatisation "
                                "des bâtiments du Département, lot 4 (Dunkerque)",
    ("225900018", "2022101600800"): "Entretien et exploitation du chauffage, de la ventilation et de la climatisation "
                                "des bâtiments du Département, lot 8 (Lille nord)",
    ("225900018", "2022101600700"): "Entretien et exploitation du chauffage, de la ventilation et de la climatisation "
                                "des bâtiments du Département, lot 7 (Lille est)",
    ("225900018", "202210160100000"): "Entretien et exploitation du chauffage, de la ventilation et de la climatisation "
                                "des bâtiments du Département, lot 10 (Valenciennes)",
    ("225900018", "202210160090000"): "Entretien et exploitation du chauffage, de la ventilation et de la climatisation "
                                "des bâtiments du Département, lot 9 (Lille ouest)",
    ("225900018", "2022101600300"): "Entretien et exploitation du chauffage, de la ventilation et de la climatisation "
                                "des bâtiments du Département, lot 3 (Douai)",
    ("225900018", "2022101600100"): "Entretien et exploitation du chauffage, de la ventilation et de la climatisation "
                                "des bâtiments du Département, lot 1 (Avesnes)",
    ("225900018", "2022101600200"): "Entretien et exploitation du chauffage, de la ventilation et de la climatisation "
                                "des bâtiments du Département, lot 2 (Cambrai)",
    ("229102280", "20232705100"): "Entretien des gouttières et chéneaux des bâtiments départementaux (hors collèges)",
    ("305918732", "2023ht49u0000000"): "Entretien des chaudières individuelles, VMC sanitaires et gaz, installations "
                                       "électriques et énergies renouvelables des logements en Alsace",
    ("305918732", "2023jsj5i0000000"): "Entretien des chaudières individuelles, VMC sanitaires et gaz, installations "
                                       "électriques et énergies renouvelables des logements du Territoire de Belfort et de Haute-Saône",
    # Ivry-sur-Seine : le titre recopiait l'objet des trois lots ; celui-ci est le lot 1 (avis 22-163611, 4 ans).
    ("219400413", "2025S01925"): "Entretien et exploitation des installations électriques : éclairage public, feux "
                                 "tricolores, éclairage des stades et des cités HLM",
    # L'Étang-la-Ville : apostrophes perdues par la source (« DINSTALLATION ET DENTRETIEN DE LÉCLAIRAGE »).
    ("217802248", "2023MP03"): "Installation et entretien de l'éclairage extérieur des espaces publics et des terrains "
                               "sportifs, de la signalisation tricolore et des illuminations festives, enfouissement des réseaux",
    # Ivry-sur-Seine : le titre recopiait l'objet des trois lots ; celui-ci est le lot 2 (avis 22-163611), des travaux.
    ("219400413", "2025T01924"): "Travaux d'éclairage public et de signalisation lumineuse tricolore",
    # Baugé-en-Anjou : « BATIMENTS CLASSES » s'affichait « bâtiments classes » ; la copie 173330481988500 dit « classés »
    ("200052702", "202409STT08003"): "Entretien préventif et correctif des toitures des bâtiments classés - Lot 3",
    ("860200310", "202", "2025-05-16"): "Accord-cadre concernant le renouvellement des équipements d'éclairage du patrimoine "
                          "d'Assemblia - Lot n° 01 : Secteur Arverne",
    # Grand Est, Verdun : 202300349, 350 et 351 se suivent, même code 45421141, 600 000 €, 04/04/2023, 3 offres.
    ("200052264", "202300351"): "SECTEUR VERDUN - ACCORD-CADRE A MARCHES SUBSEQUENTS - LOT 05 - CLOISONS - PLATRERIE - "
                                "FAUX-PLAFONDS - DOUBLAGE - MENUISERIE INTERIEURE",
}

# Contrôle n° 66 : dix lots de même titre, un par agence, fondus en deux fiches « Tenu par 5 entreprises ». Agences et montants
# lus dans les attributions du TED (128928-2024 électricité, 123876-2024 plomberie). La source répète chaque référence avec un ou deux zéros.
_AGENCES_ORNE = ("Alençon n° 1", "Alençon n° 2", "Argentan n° 1", "Argentan n° 2", "Flers n° 1", "Flers n° 2", "L’Aigle n° 1", "L’Aigle n° 2",
                 "Mortagne-au-Perche n° 1", "Mortagne-au-Perche n° 2")
for _debut, _titre in ((2023170, "Accord-cadre de travaux de gros entretien de plomberie sanitaire dans les logements d’Orne Habitat"),
                       (2023180, "Accord-cadre de travaux d’entretien courant et de gros entretien d’électricité dans les logements et parties communes "
                                 "d’Orne Habitat")):
    for _i, _agence in enumerate(_AGENCES_ORNE):
        _r = str(_debut + _i)
        for _ref in (_r, _r + "00", f"2023{int(_r[4:]):04d}", f"2023{int(_r[4:]):04d}00"):
            OBJETS_LUS["495176158", _ref] = f"{_titre} - Lot {_i + 1} : agence de {_agence}".replace("de A", "d’A")

# Lille Métropole Habitat (29/12/2026) : un seul titre pour tous les lots. Métiers et secteurs lus au TED : 302872-2024 (23S0063), 355459-2024
# (23S0099), 321870-2024 (23S0140), 331221-2024 et 35462-2025 (24S0082), 1633-2026 (25S0021, encore absent de la source).
_LMH = "Travaux d’entretien courant des logements de Lille Métropole Habitat : "
for _refs, _lot in {
    "23S0063LOT1x5": "électricité, Bords de Lys et Weppes", "23S0063LOT2": "électricité, Tourcoing", "23S0063LOT4": "électricité, Roubaix",
    "23S0063LOT5x5": "électricité, Lille Eurasud", "23S0099LOT7x4": "électricité, régie et moyens généraux",
    "23S0099LOT1x1": "menuiserie, Bords de Lys et Weppes", "23S0099LOT4x1": "menuiserie, Roubaix",
    "23S0099LOT7x1": "menuiserie, régie et moyens généraux", "24S0082LOT6 24S0082LO": "menuiserie, Lille Filature",
    "23S0140LOT1": "plomberie, Roubaix", "23S0140LOT6": "plomberie, régie et moyens généraux", "24S0082LOT1": "plomberie, Deûle et Lys",
    "24S0082LOT2": "plomberie, Tourcoing", "24S0082LOT3": "plomberie, Villeneuve-d’Ascq", "24S0082LOT4": "plomberie, Lille Eurasud",
    "24S0082LOT5": "plomberie, Lille Filature",
}.items():
    for _ref in _refs.split():
        OBJETS_LUS["413782509", _ref] = OBJETS_LUS["413782509", _ref + "00"] = _LMH + _lot

# Contrats remis en ligne le 29/12/2026 (SANS_ACCORD_PARENT) : métier et secteur lus dans l'avis d'attribution de chaque lot
_PROMOCIL = {"241009586": "couverture, bardage, zinguerie et gouttières, secteur Sambre", "2410095538": "menuiserie, fermetures et vitrerie, secteur Sambre",
             "24100955611": "plomberie, chauffage et robinetterie, secteur Sambre", "24100956116": "couverture, bardage, zinguerie et gouttières, secteur Caudry",
             "24100956621": "menuiserie, fermetures et vitrerie, secteur Caudry", "24-1009568-23": "peinture, revêtements de sols et murs, carrelage, secteur Caudry",
             "24100956924": "plomberie, chauffage et robinetterie, secteur Caudry", "241011718": "peinture, revêtements de sols et murs, carrelage, secteur Sambre"}
_AVESNOISE = {"249947653": "couverture, bardage, zinguerie et gouttières, secteur Fourmies", "249947708": "menuiserie, fermetures et vitrerie, secteur Fourmies",
              "2499477210": "peinture, revêtements de sols et murs, carrelage, secteur Fourmies", "2499477311": "plomberie, chauffage et robinetterie, secteur Fourmies",
              "2499477916": "couverture, bardage, zinguerie et gouttières, secteur Caudry", "2499478521": "menuiserie, fermetures et vitrerie, secteur Caudry",
              "2499478723": "peinture, revêtements de sols et murs, carrelage, secteur Caudry", "2499478824": "plomberie, chauffage et robinetterie, secteur Caudry"}
_ALTEAL = "Entretien des équipements de chauffage et d’eau chaude sanitaire des logements d’Altéal"
_AIX = "Accord-cadre de travaux pour l’entretien des bâtiments des hôpitaux d’Aix-en-Provence et de Pertuis"
_IRVE = "Travaux et maintenance des bornes de recharge pour véhicules électriques"
_NIORT = "Travaux neufs, grosses réparations et entretien des bâtiments de l’hôpital de Niort"
OBJETS_LUS.update({
    # Avis 24-14841, 24-16349 et 24-27486 : les huit premiers contrats portent le même titre, et le tri en cachait quatre comme « réattribués »
    **{("267900017", f"2024500{n}" if n < 10 else f"202450{n}"): f"{_NIORT} - {t}" for n, t in {
        2: "Menuiseries extérieures aluminium et métalliques, zone sud", 3: "Menuiseries extérieures aluminium et métalliques, zone nord",
        4: "Chauffage, ventilation, climatisation et plomberie, zone sud", 5: "Chauffage, ventilation, climatisation et plomberie, zone nord",
        8: "Revêtements de sols et de murs, zone sud", 9: "Revêtements de sols et de murs, zone nord",
        10: "Peinture et tenture, zone sud", 11: "Peinture et tenture, zone nord",
        12: "Étanchéité des toitures-terrasses, zone sud", 13: "Étanchéité des toitures-terrasses, zone nord"}.items()},
    ("195112966", "20192019S1683000"): "Exploitation du chauffage, de l’eau chaude, de l’eau glacée et de la climatisation de l’Université de Reims - Lot 2 : campus Moulin de la Housse",
    ("248900334", "20240920231"): "Travaux, exploitation et maintenance de l’éclairage public et de la signalisation tricolore du Grand Sénonais",
    ("219400413", "2022S05539"): "Exploitation des installations de génie climatique des bâtiments communaux (entretien courant, gros entretien et travaux)",
    # Avis 23-74265 : lot 1 = est, lot 2 = ouest ; la source écrit « LOT 01 » pour les deux (contrôle n° 68)
    ("220600019", "202323A0010L0100"): "Accord-cadre à bons de commande pour les câblages voix, données, images (VDI) des collèges départementaux - Lot 1 : secteur est",
    ("220600019", "202323A0010L0200"): "Accord-cadre à bons de commande pour les câblages voix, données, images (VDI) des collèges départementaux - Lot 2 : secteur ouest",
    **{("445520398", r): f"Travaux d’entretien courant des logements de Promocil : {t}" for r, t in _PROMOCIL.items()},
    **{("446320285", r): f"Travaux d’entretien courant des logements de L’Avesnoise : {t}" for r, t in _AVESNOISE.items()},
    ("630802262", "2023202302005"): f"{_ALTEAL} - Lot 5 : Colomiers et nord-ouest", ("630802262", "2023202302006"): f"{_ALTEAL} - Lot 6 : Colomiers et nord-est",
    ("630802262", "2023202302007"): f"{_ALTEAL} - Lot 7 : Colomiers et sud-ouest", ("630802262", "2023202302008"): f"{_ALTEAL} - Lot 8 : Colomiers et sud-est",
    ("780705703", "24-177-00"): "Entretien courant des logements d’Inolya : électricité, trois lots par agence (Calvados)",
    ("780705703", "24-182-00"): "Entretien courant des logements d’Inolya : plomberie, cinq lots par agence (Calvados)",
    ("780705703", "24-187-00"): "Entretien courant des logements d’Inolya : robinetterie, deux lots par agence (Calvados)",
    ("200029320", "20240262"): f"{_AIX} - Lot 2 : peinture et revêtements muraux intérieurs",
    ("261300081", "20240263"): f"{_AIX} - Lot 3 : menuiserie bois et vitrerie",
    ("200029320", "20240264"): f"{_AIX} - Lot 4 : menuiserie PVC, aluminium et vitrerie",
    ("200029320", "20240266"): f"{_AIX} - Lot 6 : électricité, courants forts et faibles",
    ("200014926", "24IRV02LOT1"): f"{_IRVE} - Lot 1 : Loire-Atlantique", ("200014926", "24IRV02LOT02"): f"{_IRVE} - Lot 2 : Maine-et-Loire",
    ("261300081", "20240267"): f"{_AIX} - Lot 7 : plomberie, chauffage, ventilation et climatisation",
})

_JOUE = "Accord-cadre à bons de commande pour l’entretien et les petites réparations de toitures"
OBJETS_LUS.update({
    ("213701220", "202406TX-2024200"): f"{_JOUE} - Lot 1 : couverture ardoise, zinc et fibrociment",
    ("213701220", "202406TX2"): f"{_JOUE} - Lot 2 : étanchéité des toitures-terrasses, bardage métallique et toiture en toile",
})

# Lots au même titre, nommés d'après leur avis (29/12/2026) : 23-114898, 242296-2024, 386514-2024
_EPSM45 = "Travaux d’entretien et de réparation de l’EPSM Georges-Daumézon (hôpital psychiatrique)"     # avis 26-12521, contrôle n° 77
_VASCQ = "Travaux d’entretien des bâtiments communaux de Villeneuve-d’Ascq"
_AMSOM = "Travaux d’entretien des couvertures des logements de l’OPH de la Somme, y compris après sinistre"
_GIRONDE = "Accord-cadre de travaux de traitement des façades et parties communes des logements de Gironde Habitat"
# Un seul numéro pour plusieurs lots attribués : la lecture en gardait un par métier, avec les entreprises de tous. Cherché le
# 02/01/2027 sur tous les contrats qui finissent avant février 2028 : seul cas de nos métiers. Avis 346697-2023 (TED) : 44 lots,
# 1 000 000 € au plus chacun, 1 an renouvelable 3 fois. Le lot 3.11 n'a pas d'entreprise dans la source : il n'est pas repris.
# (SIREN, référence) : (code de prestation, lot, entreprises, département écrit par la source)
LOTS_D_UN_NUMERO = {("673720744", "2024GPAT12300000"): [
    ("45311000", "électricité, lot 1.01, Aubigny secteur Ouest", 4, "18"),
    ("45311000", "électricité, lot 1.02, Aubigny secteur Est", 4, "18"),
    ("45311000", "électricité, lot 1.11, secteur Montargois", 1, "45"),
    ("45330000", "plomberie, lot 2.01, Aubigny secteur Ouest", 2, "18"),
    ("45330000", "plomberie, lot 2.04, Bourges Turly 1", 3, "18"),
    ("45421000", "menuiserie, lot 4.01, Aubigny secteur Ouest", 2, "18"),
    ("45421000", "menuiserie, lot 4.06, Bourges Val d’Auron Ouest", 3, "18"),
    ("45421000", "menuiserie, lot 4.11, secteur Montargois", 2, "45")]}


def separer_lots(rows: list) -> list:
    """Une ligne par lot quand la source a rangé plusieurs lots sous un seul numéro (LOTS_D_UN_NUMERO)."""
    cle = lambda r: ((r[12] or "")[:9], r[11])
    out = [r for r in rows if cle(r) not in LOTS_D_UN_NUMERO]
    for k, lots in LOTS_D_UN_NUMERO.items():
        modele = next((r for r in rows if cle(r) == k), None)
        if not modele:
            print(f"  à relire : {k[1]} n'est plus dans la source, ses {len(lots)} lots ne sont plus affichés")
            continue
        for cpv, lot, n, dep in lots:
            r = list(modele)
            # rang des colonnes : celui du SELECT de `main` ; pas d'entreprise nommée, le nombre suffit
            r[0], r[3], r[9], r[10] = cpv, f"Entretien courant des logements (dépannages, états des lieux) : {lot}", dep, "Code département"
            r[14], r[16], r[19], r[20], r[21], r[23] = None, n, None, None, None, True      # r[23] : accord-cadre, écrit dans l'avis
            out.append(tuple(r))
    return out


# Petits travaux des bâtiments de l'État en Occitanie : 130 lots (13 départements, 10 corps d'état), jusqu'au 31/12/2027, avis
# 404022-2023 et 701554-2023 (TED). Le mot « rénovation » du titre les écartait tous, et la source a une ligne par entreprise, souvent
# au code « 45000000 » ou au mauvais département (02/01/2027). Une fiche par lot, rangée par le nom du lot ; les lignes de juillet 2024
# répètent une entreprise déjà déclarée, au quart du montant. Le même accord existait avant : avis 19-165137.
OCCITANIE = ("173100009", "2023PFRAOCC008")
OCCITANIE_DEPS = {"ariege": ("09", "Ariège"), "aude": ("11", "Aude"), "aveyron": ("12", "Aveyron"), "gard": ("30", "Gard"),
                  "haute-garonne": ("31", "Haute-Garonne"), "gers": ("32", "Gers"), "herault": ("34", "Hérault"), "lot": ("46", "Lot"),
                  "lozere": ("48", "Lozère"), "hautes-pyrenees": ("65", "Hautes-Pyrénées"),
                  "pyrenees-orientales": ("66", "Pyrénées-Orientales"), "tarn": ("81", "Tarn"), "tarn et garonne": ("82", "Tarn-et-Garonne")}
# début du nom du lot : (rang dans le département, code de prestation, nom lisible) ; maçonnerie, serrurerie et plâtrerie ne sont pas nos métiers ; les lots 48 et 68 (6 310 000 €) dépassent la limite de 5 M€
OCCITANIE_CORPS = {"toiture": (2, "45261000", "charpente bois et couverture"), "etanche": (3, "45261000", "étanchéité"),
                   "menuiseries bois": (4, "45421000", "menuiseries bois, intérieures et extérieures"),
                   "menuiseries alu": (5, "45421000", "menuiseries extérieures alu, acier et PVC"), "electricite": (7, "45311000", "électricité"),
                   "plomberie": (8, "45330000", "plomberie, chauffage, ventilation, climatisation"), "peinture": (10, "45442100", "peinture et sols souples")}


# Lots qui n'ont que la ligne de juillet 2024, au quart : les dix lots qui portent les deux lignes donnent le total (02/01/2027)
OCCITANIE_QUART = {25000: 100000, 40000: 150000, 80000: 310000, 120000: 460000, 230000: 920000}


def lots_occitanie(con) -> list:
    """Une ligne par lot de l'accord-cadre OCCITANIE, dans l'ordre des colonnes du SELECT de `main`."""
    lus = con.execute(f"""
        SELECT objet, montant, id, acheteur_nom, acheteur_departement_code, acheteur_id, acheteur_commune_nom, dateNotification,
               coalesce(left(titulaire_id, 9), id), dureeMois::INT
        FROM read_parquet('{URL}')
        WHERE left(acheteur_id, 9) = '{OCCITANIE[0]}' AND donneesActuelles AND dateNotification BETWEEN DATE '2023-11-01' AND DATE '2024-07-31'
          AND montant BETWEEN 1000 AND 5000000 AND lower(objet) LIKE '%corps d%état. - %' ORDER BY ALL
    """).fetchall()
    lots: dict[tuple, list] = {}
    for x in lus:
        dep, _, corps = _plat(x[0].split("tat. - ")[-1]).partition(" : ")
        cle = next((k for k in OCCITANIE_CORPS if corps.startswith(k)), None)
        if dep in OCCITANIE_DEPS and cle:
            lots.setdefault((dep, cle), []).append(x)
    out = []
    for (dep, corps), g in sorted(lots.items()):
        code, nom = OCCITANIE_DEPS[dep]
        rang, cpv, dit = OCCITANIE_CORPS[corps]
        x = min(g, key=lambda y: (y[7], y[2]))
        n = 10 * list(OCCITANIE_DEPS).index(dep) + rang
        objet = f"Petits travaux d’entretien et de rénovation des bâtiments de l’État, {nom}, lot {n} : {dit}"
        montant = max(y[1] for y in g)
        if all(f"{y[7]:%Y-%m}" >= "2024-06" for y in g):
            montant = OCCITANIE_QUART.get(round(montant), montant)
        out.append((cpv, x[3], x[4], objet, montant, x[9] or 48, x[7], date(2027, 12, 31), None, code, "Code département", OCCITANIE[1],
                    x[5], x[6], None, x[7], len({y[8] for y in g}), "ACCORD-CADRE", None, None, None, None, None, True))
    print(f"{len(out)} lots de l'accord-cadre de l'État en Occitanie" + ("" if len(out) >= 60 else " : à relire, il y en avait plus de 60"))
    return out


OBJETS_LUS.update({
    # contrôle n° 89 : objet coupé par la source après « des menuise »
    ("788214963", "202397253800"): "Accord-cadre de réparation, rénovation et réfection des bâtiments de l’Institut du Cancer - Lot 2 : menuiseries, réfection et installation",
    ("264500091", "2938323"): f"{_EPSM45} : plomberie, chauffage, ventilation", **{("264500091", x): f"{_EPSM45} : électricité, courants forts et faibles" for x in ("2938333", "2938343")},     # une ligne par entreprise
    # Secteurs lus dans l'avis 407702-2024 (TED), montants et fin confirmés par l'attribution 727426-2024
    **{("470801168", f"2024T0004{n}"): f"Menues réparations, entretien courant et dépannages des logements : {t}, secteurs d’Ivry-sur-Seine et de Morangis (agence de Gentilly)"
       for n, t in ((3, "plomberie"), (4, "menuiserie"))},
    ("215900093", "20240031"): f"{_VASCQ} - Lot 2 : plomberie et sanitaires", ("215900093", "202400031"): f"{_VASCQ} - Lot 3 : menuiserie bois, aluminium et PVC",
    ("315667410", "20242101"): f"{_AMSOM} - Lot 1 : secteur ouest", ("315667410", "20242102"): f"{_AMSOM} - Lot 2 : Amiens Métropole",
    ("315667410", "20242103"): f"{_AMSOM} - Lot 3 : secteur est",
    ("404877086", "248242Lot01"): f"{_GIRONDE} - Lot 1 : Gironde ouest (Castelnau, Le Bouscat, Le Teich, Mérignac, Pessac)",
    ("404877086", "248242Lot0100"): f"{_GIRONDE} - Lot 1 : Gironde ouest (Castelnau, Le Bouscat, Le Teich, Mérignac, Pessac)",
    **{("404877086", x): f"{_GIRONDE} - Lot 2 : Gironde est (Artigues, Bordeaux, Carbon-Blanc, Langon, Libourne)" for x in ("248242Lot02", "248242Lot0200")},
})

# Contrats d'entretien au titre muet (29/12/2026) : leur avis dit « entretien » ou « maintenance », la source n'écrit que le lot.
# Déjà relancés, donc laissés de côté : Annecy (26-118873), Annemasse (26-22541), Isère (26-57422),
# Argenteuil lots 6 à 9 et CCAS (25-117201).
# Chaque avis a été lu (numéros à droite) ; le nom de l'acheteur a été comparé en entier, la durée et le montant aussi.
ENTRETIEN_LU = set()      # l'avis lu dit que le contrat revient : « rénovation » ou « aménagement » dans son titre ne l'écarte pas


def _lots(siren, avis, lots):
    """Titre lisible des lots d'un même avis : {référence: nom du lot}."""
    ENTRETIEN_LU.update((siren, r) for r in lots)
    OBJETS_LUS.update({(siren, r): f"{avis} - {lot}" for r, lot in lots.items()})


_lots("250601879", "Travaux et maintenance de l’éclairage public", {     # 23-118023
    "2023TX1800": "Lot 1 : Riviera française et pays des Paillons"})
_lots("200047165", "Marché de travaux d’entretien, de petites et grosses réparations des bâtiments", {    # 23-178743, 24-133667
    "24-1053783-2": "Lot 2 : électricité et câblage réseau, zone 1", "24-1053784-3": "Lot 3 : électricité et câblage réseau, zone 2"})
_lots("211300637", "Entretien du patrimoine de la ville de Miramas", {   # 23-90582
    "2023T001200": "Lot 2 : étanchéité", "2023T001300": "Lot 3 : menuiserie aluminium, volets roulants, vitrerie",
    "2023T001500": "Lot 5 : menuiserie bois et PVC", "202323T001600": "Lot 6 : électricité courant fort",
    "2023T001700": "Lot 7 : plomberie, sanitaire, chauffage", "2023T001800": "Lot 8 : peinture, sols souples, faux plafonds"})
_lots("213101579", "Petits travaux de second œuvre pour l’entretien des bâtiments de la ville de Cugnaux", {   # 24-13082
    "2024-0302": "Lot 2 : électricité courant fort", "2024-0303": "Lot 3 : électricité courant faible",
    "2024-0307": "Lot 7 : menuiseries aluminium, PVC et bois", "2024-0310": "Lot 10 : stores et occultations",
    "2024-0311": "Lot 11 : plomberie, sanitaire, chauffage, ventilation", "2024-0313": "Lot 13 : vitrerie, miroiterie"})
_lots("216001750", "Travaux d’entretien divers des bâtiments communaux de Crépy-en-Valois", {     # 23-33731
    "202323T0200200": "Lot 2 : couverture et étanchéité", "202323T0200400": "Lot 4 : électricité courant fort et faible",
    "202323T0200500": "Lot 5 : plomberie, chauffage, ventilation", "202323T0200700": "Lot 7 : menuiseries"})
_lots("217801653", "Travaux d’entretien et de grosses réparations des bâtiments communaux des Clayes-sous-Bois", {   # 23-102336
    "202323MT01304": "Lot 4 : stores et volets roulants", "202323MT01305": "Lot 5 : plafonds suspendus",
    "202323MT0130600": "Lot 6 : peinture, revêtements muraux et de sols", "202323MT0130700": "Lot 7 : plomberie, chauffage, ventilation",
    "202323MT0130800": "Lot 8 : électricité"})
_lots("217806405", "Travaux de maintenance et petits aménagements des bâtiments de Vélizy-Villacoublay", {     # 23-29415, 23-89036
    "20232023082": "Lot 2 : couverture", "20232023084": "Lot 4 : menuiseries métalliques et PVC, vitrerie",
    "20232023085": "Lot 5 : menuiseries bois, agencement", "20232023086": "Lot 6 : volets roulants, stores, rideaux",
    "20232023088": "Lot 8 : électricité", "202320230810": "Lot 10 : peinture, ravalement"})
_lots("217805860", "Travaux d’entretien des bâtiments de la ville de Sartrouville", {"20230900": "Lot 1 : menuiseries extérieures"})
_lots("219103868", "Travaux d’entretien et d’aménagement des bâtiments communaux de Mennecy", {   # 23-64506
    "2023_05-261_200": "Lot 2 : électricité", "2023_05-261_400": "Lot 4 : plomberie, chauffage, ventilation, climatisation",
    "2023_05-261_500": "Lot 5 : menuiseries, peinture, serrurerie, vitrerie"})
_lots("219105210", "Travaux d’entretien des bâtiments communaux de Ris-Orangis", {      # 23-74470, 24-32865
    "2023120200": "Lot 2 : menuiseries extérieures, serrurerie", "2023120300": "Lot 3 : peinture et revêtement de sol"})
_lots("219200250", "Travaux d’entretien des bâtiments de la ville de Colombes", {       # 22-104469, 23-60981
    "2023M22202400": "Lot 4 : plomberie, zone est", "2023M22202600": "Lot 6 : électricité, zone est",
    "2023M22202700": "Lot 7 : électricité, zone ouest", "2023M22203000": "Lot 10 : menuiseries bois et PVC, zone est",
    "2023M22203100": "Lot 11 : menuiseries bois et PVC, zone ouest"})
_lots("219500188", "Entretien, aménagement et création de bâtiments d’Argenteuil", {      # 23-27510, 23-153173
    "2023230022L200": "Lot 2 : vitrerie, miroiterie, menuiserie extérieure", "2023230022L500": "Lot 5 : étanchéité",
    "2023230022L1000": "Lot 10 : plomberie, chauffage, ventilation",
    "2023230022L1100": "Lot 11 : climatisation"})
_BURES = "Travaux d’entretien et de rénovation dans les bâtiments de Bures-sur-Yvette"
_lots("219101227", _BURES, {           # 22-148405, 23-77047, 24-48449 ; le lot 8 (vitrage) de 2023 a été relancé en 2024
    "202304202202": "Lot 2 : faux plafonds", "202304202203": "Lot 3 : électricité", "202304202204": "Lot 4 : peinture",
    "202304202205": "Lot 5 : sols souples", "202304202206": "Lot 6 : menuiseries", "20230420220900": "Lot 9 : plomberie",
    "202403202402": "Lot 2 de 2024 : vitrage"})
_lots("218300986", "Travaux et entretien tous corps d’état pour la commune du Pradet", {       # 23-57420, 23-147666, 23-148157
    "20232023-21AO00": "Lot 2 : électricité courants forts et faibles", "20232023-23AO": "Lot 4 : menuiserie aluminium et acier, serrurerie",
    "20232023-24AO00": "Lot 5 : charpente bois et couverture", "20232023-25AO00": "Lot 6 : faux plafonds, sols souples et peinture",
    "20232023-26AO00": "Lot 7 : étanchéité", "20232023-27AO00": "Lot 8 : plomberie et zinguerie",
    "20232023-28AO01": "Lot 9 : chauffage, climatisation et VMC"})
_lots("200055655", "Travaux d’entretien et de maintenance des bâtiments de Roissy Pays de France", {     # 23-50240, 23-149294
    "202323022100": "Lot 4 : plomberie, sanitaire", "2023230240100": "Lot 6 : étanchéité", "2023230251": "Lot 7 : couverture"})
_lots("200059228", "Travaux d’entretien, de réparation et de rénovation des bâtiments de Grand Paris Sud", {     # 22-163425, 23-116418
    "2023M0510400": "Lot 4 : étanchéité", "2023M0510500": "Lot 5 : menuiserie métallique, vitrerie, stores",
    "2023M0510700": "Lot 7 : plomberie, sanitaires", "2023M0510800": "Lot 8 : chauffage, VMC, climatisation"})
_lots("249740101", "Travaux de maintenance corrective des bâtiments du Territoire de la Côte Ouest", {     # 23-58381, 23-155700
    "202323DTP106400": "Lot 4 : étanchéité", "202323DTP106500": "Lot 5 : menuiserie métallique, serrurerie",
    "202323DTP106600": "Lot 6 : menuiserie bois", "202323DTP106800": "Lot 8 : plomberie, sanitaire, VMC"})
_lots("269500153", "Travaux tous corps d’état pour l’hôpital Novo", {"20232023T0343600": "Lot 5 : couverture, entretien courant"})     # 23-30839
_lots("260900238", "Travaux d’entretien et travaux courants des hôpitaux des Pyrénées ariégeoises", {     # 23-55106, 24-57552
    "20240500": "Menuiseries aluminium et stores"})
_lots("216201939", "Marché d’exploitation de chauffage et de maintenance technique de la ville de Calais", {     # 19-45474
    "2019MdsmidvQNE00": "Lot 2 : équipements sportifs avec production de chaleur"})
_lots("213001555", "Gestion et maintenance de l’éclairage public de Manduel", {"2021-07-000": "Contrat de performance énergétique"})     # 21-145433
_lots("219711231", "Entretien des climatiseurs et VMC de la Collectivité de Saint-Barthélemy", {     # 23-65590, 23-127304
    "2023qLIyeb1S3P00": "Lot 1 : capitainerie", "2023x0Ho_c6tbX00": "Lot 2 : école primaire de Gustavia",
    "2023TVh1HLyakJ00": "Lot 3 : école maternelle de Gustavia et son annexe", "2023rnlrxZjr_Y00": "Lot 4 : bâtiment des droits de quai",
    "2023UzAwRNV76d00": "Lot 5 : caserne des pompiers et logement attenant", "20236znwRYtCXw00": "Lot 6 : police territoriale",
    "2023nIadXTmThz00": "Lot 7 : école de voile", "2023vGGFAxd1Nb00": "Lot 8 : piscine territoriale", "2023BT5gpRUrTF00": "Lot 9 : ancienne mairie",
    "2023cwgUHiphTa00": "Lot 10 : théâtre du Paradis", "2023Y-sDLV8DRM00": "Lot 11 : bâtiment de la trésorerie",
    "20234YJB9v9eZ_00": "Lot 12 : bâtiment du Wall House"})
_lots("218300499", "Travaux d’entretien courant et de grosses réparations dans les bâtiments de la ville de Cuers", {     # 24-131666
    "202525RL0109": "Lot 9 : menuiserie extérieure, vitrerie, stores", "202525RL0113": "Lot 13 : chauffage, ventilation, climatisation"})
_lots("217300656", "Travaux d’entretien et de maintenance des bâtiments de la ville de Chambéry", {     # 22-112543
    "202322080800": "Lot 8 : peintures intérieures et extérieures, ravalement"})
_lots("200008811", "Travaux d’entretien et de rénovation des bâtiments communaux de Koungou", {     # 23-30760
    "2023_CK_141": "Lot 8 : plomberie, ventilation, climatisation"})
_lots("492713912", "Travaux d’entretien de courants faibles (télévision, interphonie, contrôle d’accès) de Côte d’Azur Habitat", {     # 22-126121
    "2023A5KxI6zmYf00": "Lot 1 : agences d’Antibes, Carros, Saint-Augustin et Las Planas",
    "2023ZKevQtMCuE00": "Lot 2 : agences de Bon Voyage, Menton-Ariane et Le Forum"})
# Ceux que la source classe « marché » ne passent pas la requête sans cette liste.
TITRES_SANS_MOT |= {(s, r) for s, refs in {
    "200047165": "24-1053783-2 24-1053784-3", "213101579": "2024-0302 2024-0303 2024-0307 2024-0310 2024-0311 2024-0313",
    "217801653": "202323MT01304 202323MT01305", "218300986": "20232023-23AO", "200055655": "2023230251", "260900238": "20240500",
    "219101227": "202304202202 202304202203 202304202204 202304202205 202304202206 202403202402", "218300499": "202525RL0109 202525RL0113",
}.items() for r in refs.split()}
# EPDEF : la source cite le numéro de l'appel d'offres comme s'il était un accord-cadre.
SANS_ACCORD_PARENT |= {("200047165", "24-1053783-2"), ("200047165", "24-1053784-3")}
ACCORDS_LUS |= {(s, r) for s, refs in {
    "217806405": "20232023082 20232023084 20232023085 20232023086 20232023088 202320230810", "218300986": "20232023-23AO",
    "219101227": "202304202202 202304202203 202304202204 202304202205 202304202206"}.items() for r in refs.split()}
DOUBLONS_ECARTES.add(frozenset(("2023230251", "202323022100")))      # Roissy, lots 7 et 4 de la même entreprise
DOUBLONS_ECARTES |= {frozenset(("2023M08700", r)) for r in ("2023M089", "2023M099")}      # Courbevoie, lots 1, 3 et 13 de la même entreprise
# Montant d'une année saisi comme total : l'avis écrit « maximum annuel » (Miramas, Colombes), ou donne
# exactement 3 ou 4 fois la somme de la source (Cugnaux, Les Clayes-sous-Bois).
MONTANTS_ANNUELS.update({(s, r): n for s, n, refs in (
    ("211300637", 4, "2023T001200 2023T001300 2023T001500 202323T001600 2023T001700 2023T001800"),
    ("213101579", 3, "2024-0302 2024-0303 2024-0307 2024-0310 2024-0311 2024-0313"),
    ("217801653", 4, "202323MT01304 202323MT01305 202323MT0130600 202323MT0130700 202323MT0130800"),
    ("219200250", 4, "2023M22202400 2023M22202600 2023M22202700 2023M22203000 2023M22203100")) for r in refs.split()})
# Maximum du lot écrit dans l'avis, quand la source porte une autre somme.
CONTRATS_LUS.update({(s, r, d): m for s, d, mois, lots in (
    ("216001750", "2023-07-13", 45, {"202323T0200200": 600000, "202323T0200400": 400000, "202323T0200500": 480000, "202323T0200700": 800000}),
    ("218300986", "2023-10-18", 48, {"20232023-21AO00": 1600000, "20232023-23AO": 1600000, "20232023-24AO00": 1200000,
                                      "20232023-26AO00": 1000000, "20232023-27AO00": 2000000, "20232023-28AO01": 2000000}),
    ("218300986", "2023-10-20", 48, {"20232023-25AO00": 1000000}),
    ("200055655", "2023-10-23", 48, {"202323022100": 2500000, "2023230240100": 3500000, "2023230251": 4000000}),
    ("200059228", "2023-07-20", 48, {"2023M0510400": 6000000, "2023M0510500": 6000000, "2023M0510700": 7200000, "2023M0510800": 7200000}),
    ("249740101", "2023-11-02", 48, {"202323DTP106500": 700000})) for r, m in ((r, (x, mois)) for r, x in lots.items())})
CHIFFRES_DU_TEXTE |= {k[:2] for k in CONTRATS_LUS if k[0] in ("216001750", "218300986", "200055655", "200059228", "249740101", "213701220")}
FINS_LUES.update({**{("217806405", r): "2027-05-01" for r in "20232023082 20232023084 20232023085 20232023086 202320230810".split()},
                  ("214401846", "2024121714MVB"): "2027-07-01",     # Saint-Nazaire, 25-3194 : effet au 1er juillet 2025 (contrôle n° 74)
                  ("218300499", "202525RL0109"): "2027-05-25", ("218300499", "202525RL0113"): "2027-05-25"})

# Contrats qui reviennent, cachés par `ponctuel()` parce que leur titre dit aussi « rénovation », « réhabilitation » ou
# « aménagement » (02/01/2027). Sans ce filtre, 115 contrats de plus : les autres sont des chantiers, ou déjà relancés :
# Fréjus (fin au 31/12/2026, 26-98131), université Lyon 3 (nouveau contrat signé le 12/12/2025), Grand Sénonais (26-118645),
# Rouen, lot 13, couverture des monuments historiques (25-132502, lot 2).
# Montpellier : lot 22 (sonorisation) laissé de côté ; lots 9, 10, 15 et 16 au-dessus du plafond de 5 M€.
_lots("219200268", "Travaux d’entretien, de réparation et de rénovation des bâtiments de la ville de Courbevoie", {     # 23-30324
    "2023M08700": "Lot 1 : plomberie", "2023M088": "Lot 2 : peinture", "2023M08800": "Lot 2 : peinture", "2023M089": "Lot 3 : étanchéité",
    "2023M091": "Lot 5 : chauffage, ventilation, climatisation", "2023M094": "Lot 8 : vitrerie, miroiterie",
    "2023M09500": "Lot 9 : menuiserie bois", "2023M097": "Lot 11 : menuiseries aluminium et PVC", "2023M099": "Lot 13 : couverture"})
_lots("260900238", "Travaux d’entretien et travaux courants des hôpitaux des Pyrénées ariégeoises", {      # 23-55106, 23-112843
    "20233103": "Lot 3 : peinture et revêtements", "20233104": "Lot 4 : étanchéité", "20233105": "Lot 5 : menuiseries intérieures",
    "2023310500": "Lot 5 : menuiseries intérieures", "20233107": "Lot 7 : plomberie, chauffage, ventilation, climatisation",
    "20233108": "Lot 8 : électricité", "20233109": "Lot 9 : couverture"})
_lots("216201608", "Travaux d’entretien et de rénovation dans les bâtiments communaux de Boulogne-sur-Mer", {       # 25-58279
    "20254667": "Lot 1 : menuiseries aluminium et métalliques", "20254668": "Lot 2 : couverture, étanchéité",
    "20254669": "Lot 3 : électricité", "20254671": "Lot 5 : peinture et revêtements"})
_lots("219502770", "Travaux d’entretien, de grosses réparations et d’aménagement des bâtiments communaux de Gonesse", {     # 22-108839
    "2022T02-0100": "Lot 1 : étanchéité, couverture", "2022T02-0200": "Lot 2 : peinture, ravalement, revêtements",
    "2022T02-0500": "Lot 5 : menuiserie", "2022T02-0800": "Lot 8 : électricité"})
_lots("216902825", "Travaux d’entretien, de maintenance et de réhabilitation courants des bâtiments de la ville de Meyzieu", {      # 24-6276
    "20242409L02": "Lot 2 : peinture, plâtrerie", "20242409L03": "Lot 3 : électricité"})
# Toulon, 23-67104 et 23-124301 : la référence « 2320 » est partagée avec le lot 21, d'où la date
OBJETS_LUS["268300126", "2320", "2023-09-19"] = "Travaux d’aménagement, de réparation et d’entretien courant des hôpitaux du Var - " \
    "Lot 19 : chauffage, ventilation, climatisation, secteur est"
ENTRETIEN_LU.add(("268300126", "2320"))
_lots("243400017", "Travaux d’entretien, de maintenance et d’aménagement des sites de la Métropole de Montpellier", {       # 23-36582, 23-178531
    "2023M2D0043DCQ00": "Lot 17 : plomberie"})
ENTRETIEN_LU |= {
    ("214500043", "202525"),                # Amilly, éclairage public (25-27528)
    ("213000284", "2023S02000000000"),      # Bagnols-sur-Cèze, éclairage public (23-32871)
    ("212701650", "2023COM11-INVT00"),      # Conches-en-Ouche, éclairage public (23-160325)
    ("217102706", "2023M23023L00"),         # Mâcon, éclairage public (23-27589)
    ("210600797", "2023300622"),            # Mandelieu, signalisation lumineuse (23-56083, 23-117898)
    ("211300736", "202309-2023_MT00"),      # Peypin, éclairage public (23-120070)
    ("213305402", "20231100"),              # Vendays-Montalivet, éclairage public (23-121567)
    ("215904210", "2023S00021"),            # Mouvaux, éclairage public (23-153608)
    # Pas d'avis trouvé (BOAMP, TED) ; le titre dit « entretien » et la durée est de 36 ou 48 mois
    ("215705914", "2024_005"), ("217604479", "202323S00300"),
    # Versailles, 2023LQMV0pc9kh00, laissé caché : la même entreprise a signé le 05/02/2026 un contrat de menuiseries du même
    # montant et de la même durée (2026HzEu7F81tQ00) ; aucun avis ne dit s'il remplace celui-ci (contrôle n° 95)
}
OBJETS_LUS.update({
    ("217102706", "2023M23023L00"): "Entretien, réparation et extension du réseau d’éclairage public",
    ("215705914", "2024_005"): "Entretien, maintenance et réhabilitation du réseau d’éclairage public (lot 1)",
    ("213000284", "2023S02000000000"): "Gestion, maintenance et rénovation de l’éclairage public, de l’éclairage sportif, des feux tricolores et des illuminations festives",
    ("213305402", "20231100"): "Travaux de maintenance, reconstruction et modernisation de l’éclairage public",
})
# La source les classe « marché », leur avis dit accord-cadre à bons de commande.
ACCORDS_LUS |= {(s, r) for s, refs in {
    "219200268": "2023M08700 2023M088 2023M08800 2023M089 2023M091 2023M094 2023M09500 2023M097 2023M099",
    "260900238": "20233103 20233104 20233105 2023310500 20233107 20233108 20233109",
    "210600797": "2023300622", "217102706": "2023M23023L00", "268300126": "2320", "216201608": "20254667 20254668 20254669 20254671",
    "243400017": "2023M2D0043DCQ00", "216902825": "20242409L02 20242409L03"}.items() for r in refs.split()}
MONTANTS_CONFIRMES |= {("219200268", "2023M088"), ("219200268", "2023M08800")}       # lot 2 : 5 000 000 € dans l'avis 23-30324
# Une année saisie comme total. Peypin : l'avis estime 1 000 000 € pour 48 mois, la source porte 250 000 €.
MONTANTS_ANNUELS["211300736", "202309-2023_MT00"] = 4
_CACHES = {
    # Gonesse : « pour la durée totale du contrat », 2 400 000 €, 1 000 000 €, 2 000 000 €, 600 000 €
    ("219502770", "2022T02-0100", "2023-03-08"): (2400000, 48), ("219502770", "2022T02-0200", "2023-04-04"): (1000000, 47),
    ("219502770", "2022T02-0500", "2023-06-14"): (2000000, 45), ("219502770", "2022T02-0800", "2023-06-14"): (600000, 45),
    ("213000284", "2023S02000000000", "2023-07-07"): (2000000, 49),       # Bagnols : 49 mois et deux entreprises, version du 31/03/2026
    ("210600797", "2023300622", "2023-08-21"): (2400000, 48),       # Mandelieu : 600 000 € par an au plus
    ("216902825", "20242409L02", "2024-05-28"): (865529, 43), ("216902825", "20242409L03", "2024-05-28"): (990000, 43),
}
CONTRATS_LUS.update(_CACHES)
CHIFFRES_DU_TEXTE |= {k[:2] for k in _CACHES} | {("211300736", "202309-2023_MT00")}
# Gonesse : la source ramène la première année des lots 2, 5 et 8 à 11, 9 et 9 mois ; trois reconductions de 12 mois suivent. Meyzieu : « jusqu'au 31 décembre 2027 ».
# Mouvaux : du 30/04/2024 au 29/04/2025, trois reconductions.
FINS_LUES.update({**{("219502770", f"2022T02-0{n}00"): "2027-03-07" for n in (1, 2, 5, 8)},
                  ("216902825", "20242409L02"): "2027-12-31", ("216902825", "20242409L03"): "2027-12-31",
                  ("215904210", "2023S00021"): "2028-04-29"})
TITULAIRES_LUS["213000284", "2023S02000000000"] = 2
# Courbevoie, lot 5 : contrat de performance énergétique de la Ville, chauffage compris, en dialogue compétitif (lu le 02/01/2027)
RELANCES_BOAMP_LUES["219200268", "2023M091"] = ("26-105965", False)

# Rapprochements lus et écartés (22/12/2026) : (contrat, avis d'attribution). Ils ne reviennent pas dans la liste.
ATTRIBUTIONS_ECARTEES = {
    ("2023_033", "26-125967"),      # SDIS 06 : travaux d'électricité sans suite ; le contrat affiché porte sur les onduleurs
    # Lus le 28/12/2026 : extension et climatiseurs de l'IRD, pas le chauffage ; chaudières individuelles et réhabilitation, pas la ventilation
    ("20232023S1291800", "26-36403"), ("20232023S1291800", "26-108824"),
    ("2023-9162", "26-20993"), ("2023-9163-01", "26-20993"), ("2023-9163-01", "26-99442"),
    ("202323R028000028", "26-122517"), ("2505621", "26-161"),      # CSTB Nantes, pas Grenoble ; Inserm Montpellier, un chantier
    # Eure : éclairage « isolé sans tranchée », des travaux en 14 lots, pas la maintenance (26-6213)
    *((f"2023SMEP{n}00", "26-6213") for n in range(1, 7)),
    # Codes larges, lus le 24/12/2026 : hélium, second œuvre, chaudières individuelles.
    ("2023130019072200", "26-120406"),      # Bretagne : électricité, plomberie, menuiserie, peinture ; pas le chauffage
    ("20232023S1633600", "26-67444"), ("2023130019055000", "26-120406"), ("2023130019053100", "26-120406"), ("2023-9164-00", "26-20993"), ("2023-9161-01", "26-20993"),
    ("20232023T0522700", "26-123899"),      # AP-HP : restructuration Larrey à Bobigny, pas l'entretien du GHU Centre
    ("20232023T3058400", "26-78477"), ("20232023T3056600", "26-78477"), ("20232023T3056900", "26-78477"),  # GHT 44 Est
    ("2023230140001200", "26-8141"), ("2023008800", "26-28375"), ("2024-OCC041-02", "25-136067"),
    ("2023c6jxd0000000", "26-79708"), ("2771964", "26-81141"),   # FILIERIS : Ardèche, Gard, Hérault
    ("2023S00558", "26-8811"), ("2023S00558", "26-56813"), ("2023S00554", "26-8811"), ("2023S00554", "26-56813"),
    ("2023S00557", "26-8811"), ("2023S00557", "26-56813"), ("2023S00555", "26-8811"), ("2023S00555", "26-56813"),
    ("2023S00549", "26-56813"), ("2952473", "26-43683"), ("2952473", "26-54317"), ("202", "25-128485"),
    ("20232023T0321000", "26-100650"), ("2024y8qkj0000000", "26-99372"), ("2024w2zrm0000000", "26-99372"),
    ("2024q5wga0000000", "26-99372"), ("202323A0025L01", "26-84058"), ("202323A0025L02", "26-84058"),
    ("202323A0010L0100", "26-84058"), ("202323A0010L0200", "26-84058"), ("20232023S1297700", "25-131298"),
    ("20230150", "26-38892"), ("202323MF02", "26-26814"),
    ("2023S00549", "26-8811"),   # douteux : Hôtel d'Alsace du Haut-Rhin dans « secteur Sud » ? gardé
}


def a_lire_attribution(contrats: list) -> None:
    """Avis d'attribution du même acheteur (SIREN), parus après la signature, qui nomment le métier et partagent au
    moins deux mots propres avec l'objet (hors nom de l'acheteur). Liste à relire sur les lots et les zones ; rien
    n'est retiré ici. Mesure du 22/12/2026 : 37 rapprochements, 6 vraies relances."""
    f_ = Path(__file__).parent / "out" / "boamp_attributions.json"
    if not f_.exists():
        return
    par: dict = {}
    for a in json.loads(f_.read_text()):
        for s in a.get("sirens") or []:
            par.setdefault(s, []).append(a)
    a_lire = []
    for c in contrats:
        if c["reference"] in RELANCES_LUES or ((c["acheteur_siret"] or "")[:9], c["reference"]) in RELANCES_LUES:
            continue
        nos = {w for w in _jetons(c["objet"]) if not _banal(w)} - set(_jetons(c["acheteur"]))
        for a in par.get((c.get("acheteur_siret") or "")[:9], []):
            texte = a["objet"] + " " + " ".join(a.get("lots") or [])
            communs = nos & set(_jetons(texte))
            if (a["parution"] >= c["notifie_le"] and (c["reference"], a["idweb"]) not in ATTRIBUTIONS_ECARTEES
                    and du_metier(c["metier"], _plat(texte)) and len(communs) >= 2):
                a_lire.append({"reference": c["reference"], "objet": c["objet"], "avis": a["idweb"], "url": a["url"],
                               "avis_objet": a["objet"], "lots": a.get("lots"), "mots_communs": sorted(communs)})
    (Path(__file__).parent / "out" / "attributions_a_lire.json").write_text(
        json.dumps(a_lire, ensure_ascii=False, indent=1))
    print(f"{len(a_lire)} avis d'attribution à relire -> out/attributions_a_lire.json")
    for x in a_lire:   # le dossier out/ n'est pas gardé par GitHub : la liste se lit dans le journal de la mise à jour
        print(f"  à relire : contrat {x['reference']} / avis {x['avis']} {x['url']}")


def doublons_possibles(fiches: list) -> None:
    """Même acheteur, même entreprise, dates et durées voisines, mais deux portails : sans doute un seul contrat
    déclaré deux fois. Écrit « à relire » dans le journal de la mise à jour ; rien n'est retiré sans lecture.
    Une copie peut taire l'entreprise et compter un mois de plus (Antibes 23F014, 47 et 48 mois)."""
    par: dict = {}
    for f in fiches:
        par.setdefault(f["_qui"], []).append(f)
    n = 0
    for g in par.values():
        for i, a in enumerate(g):
            for b in g[i + 1:]:
                if frozenset((a["reference"], b["reference"])) in DOUBLONS_ECARTES:
                    continue
                if abs((date.fromisoformat(str(a["notifie_le"])[:10]) - date.fromisoformat(str(b["notifie_le"])[:10])).days) > 5 \
                        or abs(a["duree_mois"] - b["duree_mois"]) > 2:
                    continue
                ta, tb = a["_tits"] - {""}, b["_tits"] - {""}
                if a["_portail"] != b["_portail"] and (ta & tb or a["metier"] == b["metier"] and not (ta and tb)):
                    n += 1
                    print(f"  à relire : doublon possible {a['reference']} ({a['montant']} €) {a['objet'][:90]!r} / "
                          f"{b['reference']} ({b['montant']} €) {b['objet'][:90]!r}")
    print(f"{n} doublons possibles à relire")


_MOTS_SOCIETE = {"sarl", "sas", "sasu", "eurl", "societe", "entreprise", "etablissements", "groupe", "france",
                 "travaux", "services", "solutions", "energie", "energies", "electricite", "peinture", "batiment",
                 "maintenance", "exterieure", "exterieur", "exterieure", "infrastructures", "normandie", "agence",
                 "region", "regional", "compagnie", "construction", "chauffage", "genie", "climatique", "thermique",
                 "reseaux", "industrie", "industries", "atlantique", "business", "nord", "ouest",
                 "menuiserie", "menuiseries", "plomberie", "couverture", "charpente", "etancheite", "carrelage",
                 "electrique", "metallerie", "serrurerie", "toiture", "toitures", "climatisation", "ventilation",
                 "platrerie", "maconnerie", "fermetures", "revetements", "decoration", "elec", "energy"}


def meme_entreprise(nom: str, autres: list) -> bool:
    """Contrôle n° 35 : « C.A.P.R (Travaux de Peinture Extérieure) » arrivé par avenant à côté de « LUC Depetris
    (C.A.P.R) », « Ineo Infrastructures IDF Normandie (Equans) » à côté de « Ineo Normandie (Engie Solutions) » :
    la même entreprise sous un autre SIREN, pas un 2e titulaire. Un mot distinctif commun (hors formes juridiques,
    métiers et régions) suffit ; « Pierre Goncalves » à côté de « SARL Jourdas » reste un cotraitant."""
    # Mot commun seul trop large (contrôle avant publication : « Menuiserie Lefevre » et « Steiner Menuiserie »,
    # « Eiffage … Loire Océan » et « Cegelec Loire Océan ») : il faut que le PREMIER mot distinctif d'un des deux
    # noms se retrouve dans l'autre (« C.A.P.R » dans « LUC Depetris (C.A.P.R) », « Ineo » dans « Ineo … »).
    def mots(n):
        return [w for w in re.findall(r"[a-z0-9]+", _plat(re.sub(r"\.", "", n or "")))
                if len(w) >= 4 and w not in _MOTS_SOCIETE]
    m = mots(nom)
    for a in autres:
        ma = mots(a)
        if m and ma and (m[0] in ma or ma[0] in m):
            return True
    return False

URL = "https://www.data.gouv.fr/api/1/datasets/r/11cea8e8-df3e-4ed1-932b-781e2635e432"

# Codes CPV par métier (préfixes).
CPV = {
    "electricite": ["4531", "50711", "50232"],  # installations électriques, maintenance élec, éclairage public
    "cvc": ["4533", "5072", "5073"],             # plomberie/chauffage, maintenance chauffage, froid/clim
    "couverture": ["45261"],                     # charpente, couverture, étanchéité
    "peinture": ["4544"],                        # peinture, vitrerie
    "menuiserie": ["4542"],                      # menuiserie, charpenterie
}
# Codes d'entretien trop larges pour dire le métier (« réparation et entretien », « d'installations de bâtiments »).
# Mesuré le 24/12/2026 : 679 lignes nomment un de nos métiers sous ces codes et n'étaient pas lues. Le métier vient alors
# de l'objet, avec des mots stricts : le premier métier nommé l'emporte, et ce qui n'est pas un travail d'artisan sort.
CPV_LARGES = ("5000", "50324", "5070", "50710", "50712", "50760", "5080")
OBJET_METIER = {
    "cvc": r"chauffage|chaufferies?\b|chaudieres?\b|\bcvc|climatisation|climatiseurs?|genie climatique|plomberie|\bvmc\b"
           r"|ventilations?\b|pompes? a chaleur|installations? thermiques?|eau chaude sanitaire|traitement d.air",
    "electricite": r"electricite|(?:installations?|equipements?|reseaux?|armoires?) electriques?|eclairages?\b|haute tension"
                   r"|\bhta?\b|basse tension|onduleurs?|groupes? electrogenes?|courants? (?:forts?|faibles?)|photovoltaique",
    "couverture": r"toitures?\b|couvertures?\b|etancheites?\b|gouttieres?|cheneaux|zinguerie",
    "menuiserie": r"menuiseries?\b|volets? roulants?|huisseries?",
    "peinture": r"peintures?\b",
}
PAS_ARTISAN = re.compile(
    r"medica|echograph|endoscop|monitorage|anesthes|biomedic|imagerie|extincteur|ascenseur|elevateur"
    r"|portes? (?:automatique|de garage|de parking|coupe|section)|cabines? sanitaire|mobilier urbain|vehicules?|engins?"
    r"|carrosserie|informatique|serveurs?|telephoni|video|detection gaz|gaz echappement|\bfontaines?\b"
    r"|signalisation horizontale|navires?|aeronef|electromenager|horloge|cloches?|hydroelectri|deratisation"
    r"|desinsectisation|chloration|guillotines?|stands? de tir")
# Ces mots n'écartent le contrat que s'ils viennent AVANT le métier : « dégraissage des hottes et VMC » sort, « chauffage,
# ventilation et traitement d'eau » reste. Exclus partout, ils retiraient 35 bons contrats sur 66 (liste lue le 24/12/2026 :
# logements CDC Habitat, toitures de Sorbonne Université, chauffage du Passage-d'Agen).
A_COTE = re.compile(
    r"laboratoire|sorbonne|hottes?\b|cuisine|degraissage|incendie|\bssi\b|desenfumage|barrieres?|portails?|piscine|patinoire"
    r"|traitement d.eau|assainissement|relevage|sanitaires? (?:public|automat)|robinetterie|adoucisseurs?")


def metier_objet(objet: str | None) -> str | None:
    """Métier nommé en premier dans l'objet d'un contrat au code large, ou None."""
    o = _plat(objet)
    if PAS_ARTISAN.search(o):
        return None
    trouves = [(m.start(), k) for k, r in OBJET_METIER.items() if (m := re.search(r, o))]
    if not trouves or ((a := A_COTE.search(o)) and a.start() < min(trouves)[0]):
        return None
    return min(trouves)[1]


# Métier lu dans l'avis quand le code de la source est faux.
# Peinture codée « revêtements de sols » (4543), absente du site jusqu'au 02/01/2027 : 33 lignes trouvées (outils/peinture_codee_sols.py).
# Écartés : Saint-Brieuc (un chantier), Cenon (déjà là, 202309ACTVX4), Nièvre Habitat (contrat de 2021, relancé par 364646-2024).
PEINTURE_SOUS_SOLS = {(siren, r) for siren, refs in {
    "200053098": "20232023T2178000 20232023T2178100 20232023T2178200",        # hôpital d'Agen, lot 5 (271288-2023)
    "219505823": "202425_02900",                                             # Sannois, lot 2 (192222-2024)
    "883333783": "2023202300005800",                                         # Grand Dole Habitat, lot 6 (714391-2022)
    "780705703": "24-179-00",                                                # Inolya, lots 2.1 à 2.3 (758229-2024)
    "788214963": "202397254300", "775722879": "20232023T1266900",            # Institut du Cancer, lot 6 ; ONERA : pas d'avis trouvé
    "673720744": "202315qh60000000 20231xguw0000000 2023dmqp10000000 2023g3n2q0000000 2023merww0000000 2023n7kk20000000",   # 561498-2022
}.items() for r in refs.split()}
# Code que la requête ne prend pas, métier écrit dans l'avis : Boulogne-sur-Mer, lot 2, codé 45260000 (25-58279) ;
# Gonesse, lot 8, électricité codée « fourniture d'énergie » (22-108839).
CODES_LARGES_LUS = {("216201608", "20254668"): "couverture",
                    ("219502770", "2022T02-0800"): "electricite"}
# France Loire : 6 000 000 € par lot, valeur de l'avis 561498-2022 ; la source divise par le nombre d'entreprises retenues
CONTRATS_LUS.update({(s, r, "2023-03-14"): (6000000, 48) for s, r in PEINTURE_SOUS_SOLS if s == "673720744"})
CHIFFRES_DU_TEXTE |= {k for k in PEINTURE_SOUS_SOLS if k[0] == "673720744"}
LIEUX_LUS.update({k: "18" for k in PEINTURE_SOUS_SOLS if k[0] == "673720744" and k[1] != "2023n7kk20000000"})      # le Cher, sauf le lot « Loiret »
TITULAIRES_LUS["780705703", "24-179-00"] = 4        # lots 2.1 à 2.3 : quatre entreprises différentes en tout
OBJETS_LUS.update({
    ("780705703", "24-179-00"): "Entretien courant des logements d’Inolya : peinture et revêtements de sols, trois lots par agence (Calvados)",
    **{("673720744", r): f"Entretien courant des logements : peinture, revêtements de murs et de sols, {z}" for r, z in {
        "202315qh60000000": "secteur de Vierzon", "20231xguw0000000": "secteur d’Aubigny", "2023dmqp10000000": "secteur Bourges Sud",
        "2023g3n2q0000000": "secteur Bourges Nord", "2023merww0000000": "secteur de Saint-Amand", "2023n7kk20000000": "Loiret"}.items()},
})
METIERS_LUS = {
    ("276200037", "2024202300018"): "cvc",      # Terre d'Opale Habitat : climatisation et VMC, codées électricité (780087-2023)
    **dict.fromkeys(PEINTURE_SOUS_SOLS, "peinture"), **CODES_LARGES_LUS,
    ("200029320", "20240264"): "menuiserie",       # lot 4, menuiserie PVC et aluminium, codé « électricité » (23-147237)
               ("778600114", "20232023S2017500"): "cvc"}      # CPAM : ventilation codée « électricité » (23-150744)

# Codes trop larges pour le métier (contrôle qualité n° 2 du 21/12/2026) : ascenseurs, câblage informatique,
# stores, faux plafonds, vitrerie.
CPV_ECLUS = ("453131", "4531432", "45421143", "45421146", "45441")
# « exploitation d… » (des installations, de chauffage) et non « exploitation » seul, qui attrapait
# « bâtiment C exploitation » (contrôle qualité du 21/12/2026).
RECURRENT = ("entretien", "maintenance", "exploitation d", "dépannage", "depannage",
             "accord-cadre", "accord cadre", "bons de commande", "vérification", "verification")


# Ce qui fait d'un contrat un contrat qui revient (étape F). Comparé sur le texte sans accent, par mot.
# « DENTRETIEN » : apostrophe perdue par la source (L'Étang-la-Ville, 24/12/2026).
SUR = re.compile(r"\b([dl]?entretien|maintenance|maint\b|exploitation (d|chauffage|cvc)|conduite d|acbc\b|depannage|verifications?|bons? de commande|"
                 r"accords?.cadres?|marche a commandes|petits travaux|travaux courants|multi.?technique)")

COURANT = re.compile(r"\b(maintenance|maint\b|exploitation|conduite d|depannage|verifications?|bons? de commande|"
                     r"entretien (courant|preventif|curatif|et (de )?(la )?(maintenance|reparation|depannage))|"
                     r"contrat d.entretien|petits travaux|travaux courants|multi.?technique|p2|p3)")

# Hors sujet pour un artisan du métier (repéré à l'audit du 21/12/2026).


_MS = re.compile(r"marches? subsequents?")
_CADRE = re.compile(r"(\ba|avec|passation de|lieu a|lieu a des)\s*$")


_VIDES = {"les", "des", "pour", "sur", "dans", "par", "avec", "aux", "une", "est", "lot", "marche", "travaux",
          "accord", "cadre", "relatif", "relative", "prestations", "prestation"}


def _jetons(objet: str | None) -> list:
    """Mots et nombres qui portent le sens d'un objet : « lot 18 charpente et couverture » → 18, charpente, couverture."""
    return [w.lstrip("0") or "0" for w in re.findall(r"[a-z]{3,}|\d+", _plat(objet)) if w not in _VIDES]


_BANALS = frozenset("""secteur batiments batiment entretien maintenance communaux installations installation travaux
    marche marches accord cadre bons commande commandes prestations prestation lot lots ville commune departement
    sites site patrimoine divers services service etablissements equipements exploitation conduite reparation
    reparations renovation courant programme preventive corrective techniques realisation relatifs operations
    subsequents mono attributaire fourniture pose gros locatif administratif administratifs""".split())


def _sigle_de(code: str, mot: str) -> bool:
    """« NCK » se lit dans « NECKER », « CCH » dans « COCHIN » : même première lettre, lettres dans l'ordre."""
    code, mot = code.lower(), mot.lower()
    if len(mot) < 5 or not code or code[0] != mot[0]:
        return False
    i = 0
    for c in mot:
        if i < len(code) and c == code[i]:
            i += 1
    return i == len(code)


def _meme_lot_de_site(objet: str, lots) -> bool:
    """Objet qui finit par « - NCK-Electricité-CFO-CFA » (code de site, puis le lot) et lot d'avis
    « TV Entretien Hôpital NECKER - Electricité CFO-CFA SSI » : même site et deux mots du lot en commun.
    Contrôle n° 21 : les relances AP-HP Necker-Cochin (avis 26-94319) ne se voyaient qu'au niveau des lots."""
    m = re.search(r"\s-\s*([A-Z]{2,4})-(.+)$", objet or "")
    if not m:
        return False
    code, lot = m.group(1), {w for w in _jetons(m.group(2)) if len(w) >= 3}
    for nom in lots:
        mots = re.findall(r"[A-Za-zÀ-ÿ]+", nom)
        if any(_sigle_de(code, w) for w in mots if w.isupper()) and len(lot & set(_jetons(nom))) >= 2:
            return True
    return False


_ZONES = r"\b(?:zone|secteur|territoire|agence|direction)\s+(nord|sud|est|ouest|centre)\b"


_NOMS_DEPS = sorted(((_plat(n).replace("-", " "), c) for c, n in
                     json.loads((Path(__file__).parent / "deps.json").read_text()).items()
                     if c != "46"),   # « Lot » : le mot du lot (« Lot 6 : B3 »), pas le département
                    key=lambda x: -len(x[0]))


def _deps_nommes(objet: str) -> set:
    """« Étanchéités Alpes : Isère, Savoie, Haute-Savoie » → {38, 73, 74}. Les noms longs d'abord : « Haute-Savoie »
    est retiré avant « Savoie »."""
    t = " " + re.sub(r"[^a-z0-9]+", " ", _plat(objet or "").replace("-", " ")) + " "
    trouves = set()
    for nom, code in _NOMS_DEPS:
        if f" {nom} " in t:
            trouves.add(code)
            t = t.replace(f" {nom} ", " ")
    return trouves


def _lot_par_deps(objet: str, lots) -> bool:
    """Contrôle n° 33 : contrat « Lot 6 : B3 - Étanchéités Alpes : Isère, Savoie, Haute-Savoie », relancé par
    l'avis 26-98653 dont le lot 6 dit « Départements : 38, 73, 74 ». Même liste de départements, exactement."""
    nos = _deps_nommes(objet)
    if len(nos) < 2:
        return False
    for nom in lots:
        m = re.search(r"(?i)d[ée]partements?\s*:\s*([0-9AB ,et]+)", nom)
        if m and set(re.findall(r"\b(\d{2,3}|2A|2B)\b", m.group(1))) == nos:
            return True
    return False


def _zone_contraire(objet: str, avis: dict) -> bool:
    """Le contrat dit « Zone Ouest », l'avis dit « zone Est » : ce n'est pas la même relance."""
    a = set(re.findall(_ZONES, _plat(objet or "")))
    b = set(re.findall(_ZONES, _plat(avis.get("objet") or "")))
    return bool(a and b and not a & b)


def _lot_present(objet: str, lots) -> bool:
    """Si l'objet du contrat finit par un nom de lot (« … - Etanchéité - Toitures terrasses ») et que l'avis
    liste ses lots, l'un d'eux doit partager un mot propre avec ce nom."""
    morceaux = [m.strip() for m in re.split(r"\s+-\s+", objet or "") if m.strip()]
    if len(morceaux) < 2 or not lots:
        return True
    fin = {w for w in _jetons(" ".join(morceaux[-2:]) if len(morceaux[-1]) < 25 else morceaux[-1])
           if not _banal(w) and len(w) >= 4}
    return not fin or any(fin & set(_jetons(l)) for l in lots)


def _banal(mot: str) -> bool:
    return mot.isdigit() or mot in _BANALS or mot.startswith("courant") \
        or any(mot.startswith(p) for ps in MOTS_METIER.values() for p in ps)


def _meme_ref(a: str | None, b: str | None) -> bool:
    """« 202323A0061L04 » et « 202323A0061L0400 » : la même référence, à un suffixe près."""
    a, b = (re.sub(r"[^A-Z0-9]", "", (x or "").upper()) for x in (a, b))
    court, long_ = sorted((a, b), key=len)
    return bool(court) and (long_.startswith(court) or (len(court) >= 8 and court[:8] == long_[:8]))


# La source y écrit 84 mois à la signature, puis 12 de moins chaque année : un cumul des reconductions, pas un changement.
# Les avis disent 4 ans en tout (Vaucresson 23-39785, Cenon 23-32810).
DUREES_CONFIRMEES = {("219200763", "20230013"), ("213301195", "202309ACTVX1"), ("213301195", "202309ACTVX4"),
                     ("213301195", "202309ACTVX6")}


def durees_changees(con, fiches: list) -> None:
    """Un avenant a changé la durée sans changer le montant : `duree_origine` garde la durée signée. Contrôle n° 59
    (Montpellier, étanchéité : 4 020 000 € pour 48 mois, ramenés à 36) : diviser par la nouvelle durée donnait un
    montant par an faux. La fiche dit le changement et n'affiche plus de montant par an."""
    origine: dict = {}
    for siren, ref, montant, duree in con.execute(f"""
            SELECT DISTINCT left(acheteur_id, 9), id, round(montant)::BIGINT, dureeMois::INT
            FROM read_parquet('{URL}')
            WHERE coalesce(try_cast(modification_id AS INT), 0) = 0 AND montant IS NOT NULL AND dureeMois IS NOT NULL
            """).fetchall():
        origine.setdefault((siren, ref), set()).add((montant, duree))
    for f in fiches:
        cle = ((f["acheteur_siret"] or "")[:9], f["reference"])
        signees = {d for m, d in origine.get(cle, ()) if abs(m - f["montant"]) <= 1}
        if cle not in DUREES_CONFIRMEES and len(signees) == 1 and f["duree_mois"] not in signees and "duree_autre" not in f \
                and (*cle, f["notifie_le"]) not in CONTRATS_LUS:
            f["duree_origine"] = signees.pop()


def versions_a_jour(con) -> dict:
    """(SIRET, « X00 ») → (montant, durée) de la version en vigueur du même contrat, déclaré aussi sous « X ».
    Contrôle n° 39 : la copie « X00 » (accord-cadre, jamais modifiée) passait le filtre, la version à jour (« Marché »,
    avenants compris) non. 7 fiches sur 755 le 23/12 : 6 montants dépassés, un contrat ramené de 48 à 18 mois (Créteil).
    La clé porte aussi l'objet : la référence tronquée « 202500 » couvre une vingtaine de contrats de Var Habitat, et le
    montant d'un chantier de Six-Fours passait, un passage sur deux, sur le contrat de peinture (contrôle n° 42)."""
    lus: dict = {}
    for siret, ref, objet, montant, duree in con.execute(f"""
        WITH v AS (
            SELECT uid, id, acheteur_id, min(objet) FILTER (WHERE donneesActuelles) AS objet,
                   min(dateNotification) AS signe, max(modification_id) AS m,
                   min(montant) FILTER (WHERE donneesActuelles AND montant_anomalie IS NULL) AS montant,
                   min(dureeMois) FILTER (WHERE donneesActuelles) AS duree,
                   list_sort(list(DISTINCT left(titulaire_id, 9)) FILTER (WHERE donneesActuelles)) AS tits
            FROM read_parquet('{URL}') WHERE dateNotification >= DATE '{date.today() - timedelta(days=3000)}'
            GROUP BY uid, id, acheteur_id)
        SELECT DISTINCT a.acheteur_id, a.id, a.objet, b.montant, b.duree::INT
        FROM v a JOIN v b ON a.acheteur_id = b.acheteur_id AND a.id = b.id || '00'
                         AND a.objet = b.objet AND a.signe = b.signe AND a.tits = b.tits
        WHERE b.m > a.m AND b.montant >= 1000 AND b.duree BETWEEN 1 AND 120
        ORDER BY 1, 2, 3, 4, 5""").fetchall():
        lus.setdefault((siret, ref, objet), []).append((montant, duree))
    return {k: v[0] for k, v in lus.items() if len(v) == 1}


COPIES_ECARTEES = Path(__file__).parent / "copies_ecartees.json"


def copies_possibles(con, fiches: list) -> None:
    """Même acheteur, même entreprise, même signature, titre proche, autre montant ou durée : peut-être le même contrat
    dans une version plus à jour (contrôle n° 40 : 16 montants faux). Écrit « à relire » ; rien n'est changé sans
    lecture (deux lots voisins de la même entreprise se ressemblent aussi)."""
    lues = set(json.loads(COPIES_ECARTEES.read_text())) if COPIES_ECARTEES.exists() else set()
    sirets = sorted({f["acheteur_siret"] for f in fiches if re.fullmatch(r"\w+", f.get("acheteur_siret") or "")})
    par: dict = {}
    for ref, siret, objet, signe, tits, montant, duree, m in con.execute(f"""
        SELECT id, acheteur_id, min(objet) FILTER (WHERE donneesActuelles), min(dateNotification)::VARCHAR,
               list(DISTINCT left(titulaire_id, 9)) FILTER (WHERE donneesActuelles AND titulaire_id IS NOT NULL),
               min(montant) FILTER (WHERE donneesActuelles), min(dureeMois) FILTER (WHERE donneesActuelles),
               max(modification_id)
        FROM read_parquet('{URL}') WHERE acheteur_id IN ({",".join(f"'{s}'" for s in sirets)})
        GROUP BY uid, id, acheteur_id ORDER BY 1, 2, 3""").fetchall():
        par.setdefault((siret, signe), []).append((ref, objet, set(tits or ()), montant, duree, m))
    n, affiches = 0, {(f["acheteur_siret"], f["reference"]) for f in fiches}
    for f in fiches:
        voisins = par.get((f["acheteur_siret"], f["notifie_le"]), ())
        moi = next((v for v in voisins if v[0] == f["reference"]), None)
        lu = CONTRATS_LUS.get((f["acheteur_siret"][:9], f["reference"], f["notifie_le"]))
        if lu and (f["acheteur_siret"][:9], f["reference"]) not in CHIFFRES_DU_TEXTE \
                and not any(v[3] and abs(v[3] - lu[0]) < 1 and v[4] == lu[1] for v in voisins):
            n += 1
            print(f"  à relire : {f['reference']} ({f['acheteur']}), chiffres lus à la main {lu} : plus aucune copie ne les porte")
        if not moi or not moi[2] or lu:
            continue
        if f.get("memes_titres", 1) > 1:      # lots que la source ne nomme pas : rien ne dit lequel est la copie
            continue
        # tous les mots, même courts : « zone Est » et « lot 5 » distinguent deux lots
        mots = lambda t: {w.lstrip("0").rstrip("s") for w in re.findall(r"[a-z0-9]+", _plat(t))} - {
            "", "lot", "n", "no", "de", "de", "du", "le", "la", "l", "d", "et", "en", "a", "pour", "travaux", "marche",
            "accord", "cadre", "bon", "commande"}
        nos = mots(moi[1])
        for ref, objet, tits, montant, duree, m in voisins:
            leurs = mots(objet)
            if ref == f["reference"] or not tits & moi[2] or not montant or not leurs or not nos:
                continue
            if abs(montant - f["montant"]) <= 0.01 * f["montant"] and duree == f["duree_mois"]:
                continue
            # la fiche est déjà la version la plus modifiée d'une même référence
            if (ref.startswith(f["reference"]) or f["reference"].startswith(ref)) and moi[5] >= m:
                continue
            cle = f"{f['acheteur_siret'][:9]}|{f['reference']}|{ref}|{round(montant)}|{duree}"
            a_part, b_part = nos - leurs, leurs - nos
            # un mot peut être écrit autrement (« hébergement », « hébergment ») ; un numéro ou une zone, non
            proche = (not a_part or not b_part or min(len(a_part), len(b_part)) == 1 and any(
                len(x) >= 6 and x[:5] == y[:5] for x in a_part for y in b_part))
            chiffres = [{w for w in d if w.isdigit() and len(w) <= 3} for d in (a_part, b_part)]
            if proche and not (chiffres[0] and chiffres[1]) and (f["acheteur_siret"], ref) not in affiches \
                    and cle not in lues:
                n += 1
                print(f"  à relire : copie possible {cle} : {f['montant']} € {f['duree_mois']} mois {moi[1][-110:]!r} / "
                      f"{objet[-110:]!r} (version {m})")
    print(f"{n} copies possibles à relire")


def _titre(objet: str | None) -> str:
    return " ".join(re.findall(r"\w+", (objet or "").lower()))


def _meme_declaration(ref1, tits1, montant1, ref2, tits2, montant2) -> bool:
    """Deux lignes de même titre disent-elles le même contrat ? `ref2` est au moins aussi longue que `ref1`."""
    if ref1 and ref1 in ref2:
        reste = ref2[len(ref1):] if ref2.startswith(ref1) else None
        if reste is None or len(reste) <= 2 or not reste.strip("0"):
            return True
    if tits1 and tits2 and tits1 != tits2:
        return False
    if not montant1 or not montant2 or montant1 == montant2:
        return True
    # Hayange : le contrat de 4 ans (214 960 €) et sa tranche annuelle (53 740 €), deux références
    r = max(montant1, montant2) / min(montant1, montant2)
    return bool(tits1 and tits2) and r <= 8 and abs(r - round(r)) < 0.001


def compter_titres(con, fiches: list) -> None:
    """`memes_titres` : combien de contrats du même acheteur portent ce titre dans la source, signés à moins de six mois.
    Contrôle n° 39 (Savoie 2023039) : on ne comptait que les contrats affichés, « 2 » au lieu de 9. Une version
    ou une tranche (« 2023038 » puis « 202303804 », « 2022-877855-00 » puis « 202287785500 ») ne compte pas ; même entreprise et même
    montant non plus : le nombre est donc un minimum, et la fiche dit « au moins »."""
    sirets = sorted({f["acheteur_siret"] for f in fiches if re.fullmatch(r"\w+", f.get("acheteur_siret") or "")})
    groupes: dict[tuple, list] = {}
    for ref, siret, objet, signe, tits, montant, versions in sorted(con.execute(f"""
        SELECT id, acheteur_id, min(objet) FILTER (WHERE donneesActuelles), min(dateNotification),
               list(DISTINCT left(titulaire_id, 9)) FILTER (WHERE donneesActuelles AND titulaire_id IS NOT NULL),
               min(montant) FILTER (WHERE donneesActuelles), list(DISTINCT montant) FILTER (WHERE montant > 0)
        FROM read_parquet('{URL}') WHERE acheteur_id IN ({",".join(f"'{s}'" for s in sirets)})
        GROUP BY uid, id, acheteur_id""").fetchall(), key=lambda r: (len(r[0] or ""), r[0] or "", r[1])):
        if signe:
            groupes.setdefault((siret, _titre(objet)), []).append(
                (re.sub(r"[^a-z0-9]", "", (ref or "").lower()), signe, frozenset(tits or ()), montant, frozenset(versions or ())))

    def copie(d: tuple, tits, signe_, versions) -> bool:
        """Contrôle n° 69 (Habitat du Gard 20235075XX) : la seconde ligne n'a pas d'entreprise et porte le montant d'avant
        l'avenant. Même jour, même entreprise ou aucune, un montant commun parmi toutes les versions : le même contrat."""
        if any(d[0] in paire for paire in DOUBLONS_ECARTES):      # référence coupée : ses montants sont ceux de plusieurs lots (Terres de Loire)
            return False
        return d[3] == signe_ and bool(d[4] & versions) and (not d[1] or not tits or d[1] == tits)

    for f in fiches:
        signe = date.fromisoformat(f["notifie_le"])
        distincts: list = []
        for ref, s_, tits, montant, versions in groupes.get((f["acheteur_siret"], _titre(f["objet"])), ()):
            if abs((s_ - signe).days) <= 183 and not any(_meme_declaration(*d[:3], ref, tits, montant) or copie(d, tits, s_, versions)
                                                         for d in distincts):
                distincts.append((ref, tits, montant, s_, versions))
        # jamais moins que ce que la page montre (Erilia, 25/12/2026 : « au moins 7 » dans un groupe de 9 fiches)
        montres = {g["reference"] for g in fiches if g["acheteur_siret"] == f["acheteur_siret"]
                   and _titre(g["objet"]) == _titre(f["objet"])
                   and abs((date.fromisoformat(g["notifie_le"]) - signe).days) <= 183}
        f["memes_titres"] = max(len(distincts), len(montres), 1)


@lru_cache(maxsize=None)       # comparé à chaque avis pour chaque contrat : des millions de fois les mêmes noms
def _nom_acheteur(nom: str | None) -> frozenset:
    """Nom d'acheteur comparable : sans parenthèse ni mot de statut. « Ville de Lattes » = « Commune de Lattes (Mairie) »."""
    vides = {"de", "du", "des", "la", "le", "les", "l", "d", "et", "mairie", "siege", "commune", "ville"}
    sans = re.sub(r"[^a-z0-9]+", " ", _plat(re.sub(r"\(.*?\)", "", nom or "")))
    sans = re.sub(r"\bst\b", "saint", re.sub(r"\bste\b", "sainte", re.sub(r"\bconseil (departemental|general)\b", "departement", sans)))
    return frozenset(w for w in sans.split() if w not in vides)


# Mots d'un nom d'acheteur qui ne le désignent pas (statut, genre d'organisme).
_MOTS_ACHETEUR = set("ville commune communes mairie communaute urbaine agglomeration agglo metropole departement conseil "
                     "departemental region regional des les sur sous aux com direction generale general office public "
                     "habitat oph syndicat centre hospitalier hopital chu universite pays service services societe "
                     "economie mixte groupement ght territoire energie administration siege ministere france etat "
                     "prefecture secretariat affaires logement saint sainte grand val bureau achats marches rectorat "
                     "academie college lycee association sem epl ehpad".split())


@lru_cache(maxsize=None)
def _mots_propres(nom: str | None) -> frozenset:
    return frozenset(w for w in re.findall(r"[a-z0-9]{3,}", _plat(nom or "")) if w not in _MOTS_ACHETEUR)


def _acheteur_proche(a: str | None, b: str | None) -> bool:
    """« CU Caen la Mer » et « Communauté Urbaine Caen La Mer » : les mots propres de l'un sont tous chez l'autre.
    Une ressemblance, pas une preuve (contrôle n° 42) : elle ne sert qu'à proposer des paires à relire."""
    x, y = _mots_propres(a), _mots_propres(b)
    return bool(x and y) and (x <= y or y <= x)


def _mots_titre(t: str | None) -> frozenset:
    """Mots de quatre lettres et plus d'un titre, sans accent ni pluriel : pour reconnaître deux titres presque identiques."""
    return frozenset(re.sub(r"[sx]$", "", m) for m in re.findall(r"[a-z]{4,}", _plat(html.unescape(t or ""))))


def _titres_proches(f: dict, h: dict, au_moins: int, rares: frozenset = frozenset()) -> bool:
    """Au moins `au_moins` mots propres en commun, et la moitié du plus court des deux titres, hors noms d'acheteur ;
    ou un mot `rare` partagé (« Agglocéane », Dreux, contrôle n° 42), qui désigne un lieu mieux que tout le reste."""
    mots = lambda o: {w[:7] for w in re.findall(r"[a-z0-9]{3,}", _plat(html.unescape(o or "")))}
    chez = mots(f["acheteur"]) | mots(h.get("acheteur")) | {w[:7] for w in _MOTS_CONTRAT}
    x, y = mots(f["objet"]) - chez, mots(h.get("objet")) - chez
    return len(x & y) >= max(au_moins, 0.5 * min(len(x), len(y))) or (len(x & y) >= 2 and bool(x & y & rares))


_UN_CHANTIER = re.compile(r"construction d|rehabilitation|renovation energ|restructuration|extension d|maitrise d.oeuvre|"
                          r"assistance a maitrise|refection|nettoyage|eau potable|assainissement|espaces verts|ascenseur|"
                          r"logiciel|cours d.eau|voirie|vehicule|securite incendie|\bssi\b|demolition|audit")
_REVIENT = re.compile(r"entretien|maintenance|exploitation|depannage|accord.cadre|bons? de commande|travaux courants|"
                      r"multi.?technique|conduite|reparation|petits travaux|non programmes")
_MOTS_CONTRAT = set("de du des la le les et en a au aux l d pour dans sur par un une avec lot lots marche marches accord cadre "
                    "bons bon commande commandes travaux entretien maintenance prestations relatif relative relatifs objet "
                    "present presente ensemble divers diverses batiments batiment communaux ville commune patrimoine "
                    "installations installation equipements exploitation".split())


def reattributions_possibles(f: dict, recents: list) -> list:
    """Contrats du même acheteur (SIREN) et du même métier, signés au moins trois mois après le nôtre, qui reviennent et
    partagent au moins la moitié des mots propres du plus court des deux titres. Une liste à lire, jamais un retrait.
    Contrôle n° 48 : avec un an, Presles (nouveau contrat au bout de 269 jours) passait ; et les numéros internes
    (« 2025-SA0109 ») comptaient comme des mots propres, ce qui cachait la relance de la Moselle."""
    mots = lambda o: {w[:7] for w in re.findall(r"[a-z0-9]{3,}", _plat(html.unescape(o or "")))
                      if w not in _MOTS_CONTRAT and not re.search(r"\d", w)}
    chez = mots(f["acheteur"])
    nos, signe, out = mots(f["objet"]) - chez, date.fromisoformat(f["notifie_le"]), []
    for qui, ref2, objet2, signe2, cpv2 in recents:
        if qui != f["_qui"] or not signe2 or (signe2 - signe).days < 90 or _meme_ref(ref2, f["reference"]):
            continue
        t = _plat(html.unescape(objet2 or ""))
        m2 = next((m for m, ps in CPV.items() if any((cpv2 or "").startswith(p) for p in ps)), None)
        if not (m2 == f["metier"] or du_metier(f["metier"], t) or f["metier"] == metier_objet(objet2)) or not _REVIENT.search(t) or _UN_CHANTIER.search(t):
            continue
        leurs = mots(objet2) - chez
        if len(nos & leurs) >= 0.5 * max(1, min(len(nos), len(leurs))):
            out.append((ref2, str(signe2), objet2))
    return sorted(out)


def ponctuel(objet: str | None) -> bool:
    """Un chantier unique n'est pas un contrat qui revient : « restructuration et rénovation du centre
    d'entretien routier » passait à cause du mot « entretien » (contrôle n° 5)."""
    o = _plat(objet)
    # contrôle n° 40 (Aubagne) : réserves et désordres « sur une opération de 20 maisons » : fini une fois levées.
    if re.search(r"levees? des? reserves", o):
        return True
    # contrôle n° 49 (collèges du Nord) : « PROG 2022 » est le programme de travaux d'une année, sans reconduction.
    if re.search(r"\bprog(ramme)?\.? 20\d\d\b", o):
        return True
    # Seul un marché à bons de commande excuse ces mots : « maintenance » ou « accord-cadre » dans l'objet
    # ne font pas d'un lot de réhabilitation un contrat qui revient (contrôle n° 7 : Élysée, faculté d'Angers).
    if re.search(r"bons? de commande|multi.?technique|contrat d.(entretien|exploitation|maintenance)", o):
        return False
    # contrôle n° 37 : « TRAVAUX COUVERTURE EGLISE ND. DE LORETTE - LOT3 » est la restauration de ses façades en
    # 6 lots (avis 22-165937). Seul cas sur 803 contrats.
    if re.search(r"travaux .*\b(eglise|cathedrale|chapelle)\b", o) and not re.search(r"entretien|maintenance", o):
        return True
    return bool(re.search(r"restructuration|rehabilitation|reconstruction|construction d|extension d|"
                          r"amenagement d|renovation d|creation d|demolition|restauration d|mise en securite|"
                          r"monuments? historiques?|desamiantage|mise en accessibilite", o))


def sans_titulaire(objet: str | None, titulaire: str | None) -> str | None:
    """« LOT 05 Menuiserie alu - LAND ALU » → « LOT 05 Menuiserie alu ». Certains acheteurs finissent l'objet
    par le nom de l'entreprise retenue. Ce nom n'aide pas l'artisan et n'est pas gardé dans nos données."""
    if not objet or not titulaire:
        return objet
    # « … plomberie sanitaires entreprise Tonon » pour « TONON SIMONETTI » : pas de tiret (contrôle n° 10)
    m = re.search(r"\s+(?:entreprise|soci[ée]t[ée]|ets|sarl|sas|eurl)\s+(\S+(?:\s+\S+)?)\s*$", objet, re.I)
    if m and len(m.group(1)) >= 4 and re.sub(r"[^A-Z0-9]", "", _plat(m.group(1)).upper()) in re.sub(r"[^A-Z0-9]", "", _plat(titulaire).upper()):
        return objet[:m.start()].rstrip(" -–:,")
    if "-" not in objet:
        return objet
    tete, _, queue = objet.rpartition("-")
    nu = lambda t: re.sub(r"[^A-Z0-9]", "", _plat(t).upper())
    q, t = nu(queue), nu(titulaire)
    # La fin doit être le nom lui-même (ou presque tout le nom) : « - Électricité » devant le titulaire
    # « SARL ELECTRICITE MARTIN » est le nom du lot, pas celui de l'entreprise.
    # (un nom court comme « ISS » se trouve dans « assainissement » : il doit être toute la fin)
    if q.lower().startswith("courant") or any(q.lower().startswith(w) for ws in MOTS_METIER.values() for w in ws if len(w) >= 5):
        return objet          # « - Couverture » devant « COUVERTURE DUPONT » : le nom du lot (revue de code n° 9)
    if t and len(q) >= 3 and len(tete.strip()) >= 12 and (
            (t in q if len(t) >= 5 else q == t) or (q in t and len(q) >= 0.6 * len(t))
            or (len(q) >= 5 and t.startswith(q))):           # « -Despons » pour « DESPONS SAS »
        return tete.rstrip(" -–")
    return objet


def reserve(objet: str) -> bool:
    """Vrai si le contrat est un « marché subséquent » : il est passé entre les seules entreprises déjà
    retenues dans un accord-cadre. Un artisan extérieur ne peut pas y répondre.
    L'accord-cadre lui-même (« accord-cadre à marchés subséquents ») est gardé : lui sera remis en concurrence.
    Règle écrite après lecture des 98 objets concernés le 21/12/2026 (accord de Hugo le même jour)."""
    o = "".join(c for c in unicodedata.normalize("NFD", (objet or "").lower()) if unicodedata.category(c) != "Mn")
    # « NORM - MS lot3 », « … MS2 : DADS » (passé sans mise en concurrence) : lus dans la source le 24/12/2026.
    if "consulter le titulaire" in o or re.match(r"\s*mso?\s?\d", o) or re.search(r"\bms ?(?:lot ?)?\d", o):
        return True
    return any(not _CADRE.search(o[max(0, m.start() - 25):m.start()]) for m in _MS.finditer(o))


_COMMUNES = json.loads((Path(__file__).parent / "communes.json").read_text())
# noms de communes qui sont aussi des mots courants des objets
_MOTS_COMMUNS = {"courant", "faux", "marches", "bois", "feux", "sales", "chateau", "grand", "sens", "loire", "paris"}
RECURRENT_RE = re.compile(r"\b(entretien|maintenance|exploitation|depannage|non programmes|bons? de commande|accord.cadre|ger\b)")


def site_nomme(objet: str) -> str | None:
    """« … - Site du Cned de Lille » : le site des travaux, écrit en fin d'objet, quand la source ne donne comme
    lieu que le département du siège (contrôle n° 11 : six sites du CNED rangés dans la Vienne). Seulement une
    commune sans homonyme ; le nom le plus long d'abord (« Saint Louis » avant « Saint »)."""
    # « campus ENSAM d'ANGERS - » aussi (contrôle n° 12) ; ponctuation de fin tolérée
    fin_objet = re.sub(r"[\s\-–.,;:]+$", "", objet or "")
    m = re.search(r"\b(?:site|campus) (?:du |de la |de l'|des )?(?:[A-Za-zÀ-ÿ'’-]+ )?d[eu'’]\s*([A-ZÀ-Ý][\wÀ-ÿ'’ -]{2,40})$", fin_objet, re.I) \
        or re.search(r"\b(?:site|campus) d[eu'’]\s*([A-ZÀ-Ý][\wÀ-ÿ'’ -]{2,40})$", fin_objet, re.I)
    if not m:
        return None
    mots = m.group(1).replace("-", " ").split()
    for n in range(min(len(mots), 5), 0, -1):
        nom = " ".join(re.sub(r"[^a-z0-9]+", " ", _plat(" ".join(mots[:n]))).split())
        if len(nom) >= 4 and nom in _COMMUNES:
            return _COMMUNES[nom]
    return None


def departement(code: str | None, type_code: str | None, defaut: str, objet: str = "") -> str:
    """Département du lieu d'exécution si on sait le lire, sinon celui écrit dans l'objet, sinon l'acheteur."""
    code, t = (code or "").strip(), (type_code or "").lower()
    if "partement" in t:
        site = site_nomme(objet)
        if site and site in DEPS_CONNUS:
            return site
    if re.fullmatch(r"\d{5}", code) and "postal" in t:
        return dep_cp(code)
    if re.fullmatch(r"\d[\dAB]\d{3}", code) and "commune" in t:   # code INSEE : pas les règles du code postal
        return code[:3] if code.startswith(("97", "98")) else code[:2]
    if "partement" in t and re.fullmatch(r"\d{2,3}|2[AB]", code):
        return code[-2:] if len(code) == 3 and code.startswith("0") else code
    # « 90 ET 70 » (contrôle n° 18 : Néolia, Belfort et Haute-Saône affiché dans le Doubs de l'acheteur) :
    # plusieurs départements nommés ; celui de l'acheteur s'il en fait partie, sinon le premier.
    plusieurs = re.fullmatch(r"(?i)(\d{2}|2[AB])(?:\s*(?:et|,|/|-|;)\s*(?:\d{2}|2[AB]))+", code)
    if plusieurs:
        deps = [d.upper() for d in re.findall(r"(?i)\b(\d{2}|2[AB])\b", code) if d.upper() in DEPS_CONNUS]
        if deps:
            return defaut if defaut in deps else deps[0]
    # « … Toulouse Centre (31) », mais pas « douze (12) mois » ni « (20) lots »
    cites = set(re.findall(r"\((\d{2}|2[AB]|97\d)\)(?!\s*(?:mois|ans?|ann[ée]es?|jours|lots?|sites?)\b)", objet or "", re.I))
    cites = {c.upper() for c in cites if c.upper() in DEPS_CONNUS}        # « (2a) » et « (2A) » : la Corse-du-Sud
    cites.discard("20")
    if len(cites) == 1:
        return cites.pop()
    return defaut


def main() -> None:
    (Path(__file__).parent / "out").mkdir(exist_ok=True)
    debut = date.today() + timedelta(days=60)
    fin = date.today() + timedelta(days=365)
    con = duckdb.connect()
    con.execute("INSTALL httpfs; LOAD httpfs;")
    cpv_sql = " OR ".join(f"codeCPV LIKE '{p}%'" for ps in [*CPV.values(), CPV_LARGES] for p in ps) \
        + "".join(f" OR (left(acheteur_id, 9) = '{s}' AND id = '{r}')" for s, r in sorted(PEINTURE_SOUS_SOLS | set(CODES_LARGES_LUS)))
    rec_sql = " OR ".join(f"lower(objet) LIKE '%{m}%'" for m in RECURRENT)
    # Dans la source, une ligne par version du marché : `modification_id` 0 = signature, 1, 2… = avenants.
    # `dateNotification` d'une ligne d'avenant est la date de l'avenant. La fin se calcule donc depuis la
    # PREMIÈRE date du marché (constat du contrôle qualité du 21/12/2026 : 10 % de contrats déjà finis affichés).
    rows = con.execute(f"""
        WITH courant AS (
            -- titulaire de la version en vigueur. Contrôle n° 25 : un lot relancé et réattribué à une autre
            -- entreprise est déclaré comme une version du même uid ; la fin se compte depuis SA signature.
            -- Par SIREN : Dalkia change d'établissement (SIRET) sans changer de contrat (Savoie 2022022). Et seulement si
            -- le montant ou l'objet change aussi : Ineo Atlantique devenu Ineo Réseaux, 2MCR devenu Robinet = transferts.
            -- Version 0 sans titulaire (date de remplissage « 2022-01-01 ») : on prend la première vraie attribution.
            -- Ensemble des SIREN en vigueur (un lot peut avoir plusieurs titulaires) : déterministe (revue de code).
            SELECT uid, list(DISTINCT left(titulaire_id, 9)) FILTER (WHERE titulaire_id IS NOT NULL) AS sirs
            FROM read_parquet('{URL}') WHERE donneesActuelles GROUP BY uid
        ),
        premiere AS (
            SELECT uid, min(modification_id) AS m0 FROM read_parquet('{URL}') GROUP BY uid
        ),
        origine AS (
            -- titulaires (SIREN), montant et objet de la première version : contrôle n° 35
            SELECT t.uid, list(DISTINCT left(titulaire_id, 9)) FILTER (WHERE titulaire_id IS NOT NULL) AS sirs0,
                   min(montant) AS montant0, min(objet) AS objet0
            FROM read_parquet('{URL}') t JOIN premiere p ON t.uid = p.uid AND t.modification_id = p.m0
            GROUP BY t.uid
        ),
        lignes AS (
            SELECT t.*, coalesce(list_contains(c.sirs, left(t.titulaire_id, 9)), false) AS du_courant,
                   t.modification_id = p.m0 AS v0,
                   coalesce(list_contains(o.sirs0, left(t.titulaire_id, 9)), false) AS d_origine,
                   (t.montant IS NOT DISTINCT FROM o.montant0 AND t.objet IS NOT DISTINCT FROM o.objet0) AS meme_marche
            FROM read_parquet('{URL}') t LEFT JOIN courant c USING (uid) LEFT JOIN premiere p USING (uid)
                 LEFT JOIN origine o USING (uid)
        ),
        signature AS (
            SELECT uid,
                   CASE WHEN count(titulaire_id) FILTER (WHERE v0) = 0
                          OR (count(*) FILTER (WHERE v0 AND du_courant) = 0
                              AND (min(montant) FILTER (WHERE v0) IS DISTINCT FROM min(montant) FILTER (WHERE du_courant)
                                   OR min(objet) FILTER (WHERE v0) IS DISTINCT FROM min(objet) FILTER (WHERE du_courant)))
                        THEN coalesce(min(dateNotification) FILTER (WHERE du_courant), min(dateNotification))
                        ELSE min(dateNotification) END AS signe,
                   max(dateNotification) AS derniere,
                   -- par SIREN : un même titulaire déclaré sous deux établissements ou deux graphies du nom
                   -- comptait pour deux (contrôle n° 22 : Blondel, SIRET …026 et …034, « Tenu par 2 »)
                   count(DISTINCT CASE WHEN titulaire_typeIdentifiant = 'SIRET' AND length(titulaire_id) >= 9
                                       THEN left(titulaire_id, 9) ELSE titulaire_nom END)
                       FILTER (WHERE donneesActuelles) AS titulaires,
                   -- contrôle n° 35 : entreprise en place arrivée par avenant, à montant et objet inchangés, à côté
                   -- d'un titulaire d'origine resté. Reprise (même nom : C.A.P.R, Ineo) ou cotraitant ajouté : tranché
                   -- en Python sur le nom.
                   list(DISTINCT titulaire_nom) FILTER (WHERE donneesActuelles AND titulaire_id IS NOT NULL
                                                        AND NOT d_origine AND meme_marche) AS arrives,
                   list(DISTINCT titulaire_nom) FILTER (WHERE donneesActuelles AND d_origine) AS restes
            FROM lignes
            WHERE dateNotification IS NOT NULL AND ({cpv_sql})
            GROUP BY uid
        )
        SELECT DISTINCT ON (t.uid)
               codeCPV, acheteur_nom, acheteur_departement_code, objet, montant,
               dureeMois::INT AS duree, s.signe,
               (s.signe + to_months(dureeMois::INT))::DATE AS fin_estimee, offresRecues,
               lieuExecution_code, lieuExecution_typeCode,
               id, acheteur_id, acheteur_commune_nom, titulaire_nom, s.derniere, s.titulaires, nature, procedure,
               CASE WHEN titulaire_typeIdentifiant = 'SIRET' AND length(titulaire_id) >= 9 THEN left(titulaire_id, 9) END,
               s.arrives, s.restes, sourceDataset,
               coalesce(lower(nature), '') LIKE 'accord%' OR coalesce(lower(techniques), '') LIKE '%accord-cadre%'
        FROM read_parquet('{URL}') t JOIN signature s USING (uid)
        WHERE donneesActuelles
          AND dureeMois BETWEEN 1 AND 120
          AND acheteur_departement_code IS NOT NULL
          AND montant BETWEEN 1000 AND 5000000
          -- montant que la source elle-même juge suspect ou aberrant par rapport aux marchés comparables
          -- (sauf un contrat relu dont le montant est repris de l'avis : Roissy, couverture)
          AND (montant_anomalie IS NULL OR (left(acheteur_id, 9), id) IN ({", ".join(f"('{s}', '{r}')" for s, r in sorted(TITRES_SANS_MOT | MONTANTS_CONFIRMES))}))
          AND ({cpv_sql})
          AND ({rec_sql} OR (left(acheteur_id, 9), id) IN ({", ".join(f"('{s}', '{r}')" for s, r in sorted(TITRES_SANS_MOT))})
               OR lower(nature) LIKE 'accord%' OR codeCPV LIKE '507%' OR codeCPV LIKE '500%' OR codeCPV LIKE '50232%')
          AND coalesce(lower(nature), '') NOT LIKE '%subs%'
          AND (idAccordCadre IS NULL OR idAccordCadre = '' OR idAccordCadre = id
               OR (left(acheteur_id, 9), id) IN ({", ".join(f"('{s}', '{r}')" for s, r in sorted(SANS_ACCORD_PARENT))}))
          AND NOT regexp_matches(coalesce(lower(lieuExecution_typeCode), ''), 'r[ée]gion|pays')
          AND NOT ({" OR ".join(f"codeCPV LIKE '{p}%'" for p in CPV_ECLUS)})
          AND (s.signe + to_months(dureeMois::INT))::DATE >= DATE '{date.today() - timedelta(days=1500)}'
        -- sans ORDER BY, DISTINCT ON garde une ligne au hasard parmi les versions du marché
        ORDER BY t.uid, titulaire_nom, objet, montant, sourceDataset
    """).fetchall()
    # DuckDB rend les lignes dans un ordre qui change d'un jour à l'autre ; les fusions (A bis, E) gardent la
    # première fiche vue : sans tri, la « référence à citer » d'un même contrat changeait entre deux mises à jour
    # (52 contrats sur 851 entre deux passages du 22/12/2026).
    rows.sort(key=lambda r: tuple("" if x is None else str(x) for x in r))
    rows = separer_lots(rows) + lots_occitanie(con)
    # Ce que le filtre « montant suspect » retire est écrit : 38 contrats affichables, dont 8 au montant confirmé par l'avis (29/12/2026)
    suspects = con.execute(f"""
        SELECT acheteur_nom, left(acheteur_id, 9), id, min(dateNotification)::VARCHAR, max(dureeMois)::INT, max(montant), min(objet)
        FROM read_parquet('{URL}')
        WHERE montant_anomalie IS NOT NULL AND ({cpv_sql}) AND montant BETWEEN 1000 AND 5000000 AND dureeMois BETWEEN 1 AND 120
          AND ({rec_sql} OR lower(nature) LIKE 'accord%' OR codeCPV LIKE '507%')
          AND NOT ({" OR ".join(f"codeCPV LIKE '{p}%'" for p in CPV_ECLUS)})
        GROUP BY ALL
        HAVING (min(dateNotification) + to_months(max(dureeMois)::INT))::DATE
               BETWEEN DATE '{date.today() + timedelta(days=60)}' AND DATE '{date.today() + timedelta(days=365)}'
        ORDER BY 1, 3, 4
    """).fetchall()
    suspects = [x for x in suspects if (x[1], x[2]) not in MONTANTS_CONFIRMES | TITRES_SANS_MOT]
    (Path(__file__).parent / "out" / "montants_suspects.json").write_text(json.dumps(suspects, ensure_ascii=False, indent=1))
    print(f"{len(suspects)} contrats au montant suspect écartés -> out/montants_suspects.json")
    out = []
    reserves = 0
    a_jour = versions_a_jour(con)
    for cpv, ach, dep, objet, montant, duree, notif, fin_e, offres, lieu, lieu_type, ref, siret, ville, \
            titulaire, derniere, nb_tit, nature, procedure, tit_siren, arrives, restes, portail, cadre in rows:
        nb_tit = (nb_tit or 1) - sum(1 for n in (arrives or []) if restes and meme_entreprise(n, restes))
        nb_tit = TITULAIRES_LUS.get(((siret or "")[:9], ref), nb_tit)
        if ((siret or "")[:9], ref) in COPIES_REPRISES or ((siret or "")[:9], ref) in RETIRES_LUS \
                or ((siret or "")[:9], ref, str(notif)) in RETIRES_LUS:
            continue
        if (siret, ref, objet) in a_jour:
            montant, duree2 = a_jour[siret, ref, objet]
            if duree2 != duree:
                duree = duree2
                fin_e = con.execute("SELECT (?::DATE + to_months(?))::DATE", [notif, duree]).fetchone()[0]
        montant *= MONTANTS_ANNUELS.get(((siret or "")[:9], ref)) \
            or MONTANTS_ANNUELS.get(((siret or "")[:9], ref, str(notif)), 1)
        lu = CONTRATS_LUS.get(((siret or "")[:9], ref, str(notif)))
        if lu:
            if lu[1] != duree:
                fin_e = con.execute("SELECT (?::DATE + to_months(?))::DATE", [notif, lu[1]]).fetchone()[0]
            montant, duree = lu
        objet = OBJETS_LUS.get(((siret or "")[:9], ref)) or OBJETS_LUS.get(((siret or "")[:9], ref, str(notif))) \
            or sans_titulaire(objet, titulaire)
        metier = next((m for m, ps in CPV.items() if any(cpv.startswith(p) for p in ps)), None) \
            or (metier_objet(objet) if cpv.startswith(CPV_LARGES) else None)
        metier = METIERS_LUS.get(((siret or "")[:9], ref), metier)
        if metier and hors_metier(metier, objet):       # le code contredit le titre (CPAM, ventilation codée « électricité »)
            metier = None if re.search(r"photovolt|solaire|\boeuvre (?:suite|d.art)\b", _plat(objet)) else metier_objet(objet)
        if not metier or hors_metier(metier, objet) or controle_seul(objet) \
                or (ponctuel(objet) and ((siret or "")[:9], ref) not in {*ENTRETIEN_LU, OCCITANIE}):
            continue
        if len(re.findall(r"[a-zà-ÿ]{4,}", (objet or "").lower())) < 1:   # objet vide ou réduit à un code
            continue
        # « Maintenance Balneides » en couverture : deux mots, aucun du métier. On ne sait pas ce que c'est.
        if len(_jetons(objet)) < 3 and not du_metier(metier, _plat(objet)):
            continue
        if reserve(objet):
            reserves += 1
            continue
        objet = " ".join((objet or "").split())
        lieu_dep = departement(lieu, lieu_type, dep, objet)
        # Une commune entretient ses propres bâtiments : son département l'emporte sur un code lieu contraire
        # (contrôle n° 12 : Genay (69) rangée en 92, Harnes (62) en 59). Seulement une commune sans homonyme.
        if re.match(r"(?i)(commune|ville|mairie)\b", ach or ""):
            chez_elle = _COMMUNES.get(" ".join(re.sub(r"[^a-z0-9]+", " ", _plat(ville or "")).split()))
            if chez_elle in DEPS_CONNUS:
                lieu_dep = chez_elle
        lieu_dep = LIEUX_LUS.get(((siret or "")[:9], ref), lieu_dep)
        if lieu_dep not in DEPS_CONNUS:      # « 20 » (Corse, contrôle n° 48) : le département de l'acheteur
            lieu_dep = dep
        if ((siret or "")[:9], ref) in ACHETEURS_LUS:
            ach, siret = ACHETEURS_LUS[(siret or "")[:9], ref]
            ville = "Aix-en-Provence" if siret == _CHPA[1] else ville
        out.append({
            "metier": metier, "dep": lieu_dep, "dep_acheteur": dep, "acheteur": ach, "objet": objet,
            "montant": round(montant), "duree_mois": duree, "notifie_le": str(notif),
            "fin_estimee": str(fin_e), "offres_recues": offres if ((siret or "")[:9], ref) in OFFRES_LUES else None,
            "reference": ref, "acheteur_siret": siret, "ville": ville,
            # Champs de travail, retirés avant l'écriture (le nom du titulaire n'est pas publié).
            "_tit": tit_siren or re.sub(r"[^A-Z0-9]", "", _plat(titulaire).upper()), "_derniere": str(derniere), "_nb": nb_tit or 1,
            "_mots": " ".join(re.findall(r"[a-z0-9]+", _plat(objet))),
            "_noms": {(tit_siren or re.sub(r"[^A-Z0-9]", "", _plat(titulaire).upper()), titulaire or "")},
            "_qui": (siret or "")[:9] or (ach or ""), "_portail": portail or "",
            "_accord": "accord" in (nature or "").lower(), "accord_cadre": bool(cadre) or ((siret or "")[:9], ref) in ACCORDS_LUS,
            # colonne `procedure` des DECP : « Marché passé sans publicité ni mise en concurrence préalable »
            # (contrôle n° 17 : CCAS de Lannion). Dit sur la fiche : l'acheteur peut reprendre le titulaire.
            "sans_concurrence": bool(re.search(r"sans publicit", procedure or "", re.I)),
            "_cpv": cpv or "",
        })
    lus = len(out)

    def garder(fiches: list, cle, mieux) -> list:
        """Une fiche par clé ; `mieux(a, b)` dit si a remplace b."""
        vus: dict = {}
        for f in fiches:
            k = cle(f)
            if k not in vus or mieux(f, vus[k]):
                vus[k] = f
        return list(vus.values())

    # A. Un même contrat revient sous plusieurs références (suffixe de version 00, 01, 02…) : même acheteur,
    #    même titulaire, mêmes mots. On garde la version modifiée le plus récemment.
    #    Contrôle n° 42 (Rectorat de Normandie, 2177896 caché sous 2177901) : même titre et même entreprise, mais
    #    montants différents, références qui ne sont pas deux versions l'une de l'autre, même source : deux contrats.
    def _version(a: dict, b: dict) -> bool:
        x, y = (re.sub(r"[^a-z0-9]", "", (f["reference"] or "").lower()) for f in (a, b))
        tronc = lambda r: re.sub(r"0\d$", "", r)
        if a.get("_num") and b.get("_num") and a["_num"] != b["_num"]:
            return False
        return a["montant"] == b["montant"] or a["_portail"] != b["_portail"] or not x or not y \
            or x.startswith(y) or y.startswith(x) or tronc(x) == tronc(y) \
            or abs((date.fromisoformat(a["notifie_le"]) - date.fromisoformat(b["notifie_le"])).days) > 60

    # Contrôle n° 57 (Erilia, peinture : 2023-2014, -2017 et -2018 à 60 000 €) : sans nom d'entreprise, des numéros
    # différents de la même source, signés le même jour sous le même titre, sont des lots, même à montant égal.
    # Sauf si une copie du même montant nomme l'entreprise : là, rien ne dit de quel numéro elle est la copie.
    cle_num = lambda f: (f["metier"], f["dep"], f["_qui"], f["_mots"], f["montant"])
    nommes = {cle_num(f) for f in out if f["_tit"]}
    memes_num: dict[tuple, list] = {}
    for f in out:
        x = f["reference"] or ""
        if not f["_tit"] and x.isdigit() and cle_num(f) not in nommes:
            memes_num.setdefault((*cle_num(f), f["notifie_le"], f["_portail"], len(x)), []).append(f)
    for g in memes_num.values():
        if len({re.sub(r"0\d$", "", f["reference"]) for f in g}) > 1:
            for f in g:
                f["_num"] = re.sub(r"0\d$", "", f["reference"])
    # Contrôle n° 58 (CPCAM de Marseille, Région Grand Est) : la même entreprise signe le même jour, sous le même titre et au
    # même plafond, deux numéros aux codes de prestation différents (chauffage et plomberie, entretien et étanchéité) : deux
    # lots. Le code départage alors tout le groupe, y compris les autres entreprises de chaque lot.
    groupes_cpv: dict[tuple, list] = {}
    for f in out:
        groupes_cpv.setdefault(cle_num(f), []).append(f)
    lots_cpv = []
    for g in groupes_cpv.values():
        jumeaux: dict[tuple, dict] = {}
        for f in g:
            if f["_tit"]:
                jumeaux.setdefault((f["_tit"], f["notifie_le"], f["_portail"]), {}).setdefault(f["_cpv"], set()).add(f["reference"])
        if any(len(j) > 1 and len(set().union(*j.values())) > 1 for j in jumeaux.values()):
            for f in g:
                f["_num"] = f["_cpv"]
            lots_cpv.append([{c: f[c] for c in ("reference", "acheteur", "objet", "montant", "notifie_le", "dep", "metier",
                                                "_cpv", "_tit", "_portail")} for f in g])
    (Path(__file__).parent / "out" / "lots_cpv.json").write_text(json.dumps(lots_cpv, ensure_ascii=False, indent=1))
    for f in out:       # deux contrats prouvés par deux avis, que rien d'autre ne distingue
        if ((f["acheteur_siret"] or "")[:9], f["reference"]) in DISTINCTS_LUS:
            f["_num"] = f["reference"]
        if ((f["acheteur_siret"] or "")[:9], f["reference"]) in {*LOTS_D_UN_NUMERO, OCCITANIE}:
            f["_num"] = f["objet"]
    gardes_a: dict[tuple, list] = {}
    for f in out:
        g = gardes_a.setdefault((f["metier"], f["dep"], f["_qui"], f["_tit"], f["_mots"]), [])
        i = next((i for i, h in enumerate(g) if _version(f, h)), None)
        if i is None:
            g.append(f)
        elif f["_derniere"] > g[i]["_derniere"]:
            g[i] = f
    out = [f for g in gardes_a.values() for f in g]
    # A bis. Le même contrat saisi deux fois avec un objet rédigé autrement (contrôle n° 3 : Pornichet) :
    #    même acheteur, même titulaire, même montant, même durée, même fin.
    #    … et un objet contenu dans l'autre : sans cela, deux lots voisins du même titulaire au même plafond
    #    (« Agence Ouest », « Agence Nord ») étaient fusionnés en silence et l'un disparaissait (contrôle n° 10).
    fusions_abis, par_cle = [], {}
    for f in sorted(out, key=lambda f: f["_derniere"], reverse=True):
        k = (f["metier"], f["dep"], f["_qui"], f["_tit"], f["montant"], f["duree_mois"], f["fin_estimee"]) \
            if f["_tit"] else (id(f),)
        # tous les mots, même courts : « Lot 5 C » et « Lot 5 D », « zone Est » et « zone Ouest » sont des lots
        # voisins (lu dans out/fusions.json : la comparaison sans les petits mots en fusionnait une quinzaine)
        tous = lambda x: set(re.findall(r"[a-z0-9]+", _plat(x["objet"])))
        mots = tous(f)
        # … et pas deux numéros de lot différents sous une même fiche : un objet qui énumère tous les lots
        # (« Lot Sud / Lot Nord / … : Lot 4 : Mainvilliers ») contient les mots de chacun
        lots = re.findall(r"\blot\s*(?:n\s*°?\s*|no\s*)?(?:lot\s*)?(\d+\s?[a-z]?|[a-z])\b", _plat(f["objet"]))
        f["_lots"] = {lots[-1].replace(" ", "").lstrip("0")} if lots else set()
        meme = next((g for g in par_cle.get(k, ()) if (mots <= tous(g) or tous(g) <= mots)
                     and len(g["_lots"] | f["_lots"]) <= 1
                     and (not g.get("_num") or not f.get("_num") or g["_num"] == f["_num"])), None)
        if meme:
            meme["_lots"] |= f["_lots"]
            fusions_abis.append({"etape": "A bis", "gardee": meme["reference"], "objet_garde": meme["objet"],
                                 "fusionnee": f["reference"], "objet_fusionne": f["objet"],
                                 "acheteur": f["acheteur"], "montant": f["montant"]})
        else:
            par_cle.setdefault(k, []).append(f)
    out = [f for g in par_cle.values() for f in g]
    versions = lus - len(out)
    # Contrôle n° 36 (Grand Est, Verdun, lot 3) : un des 4 titulaires a signé un an après les autres, sa fin sort de la
    # fenêtre et la fiche disait « 3 entreprises ». On compte donc AVANT la fenêtre : même acheteur, même objet mot pour
    # mot, même montant, même durée, signatures à moins de 18 mois. Seulement pour le nombre affiché, et seulement si
    # l'objet porte un numéro de lot : sinon le même titre couvre des lots différents (SDIS de la Marne, Lille Métropole
    # Habitat, Villeneuve-d'Ascq : lus le 23/12, le compte aurait été faux).
    cotitulaires: dict[tuple, list] = {}
    for f in out:
        if f["_tit"] and re.search(r"\blot\s*(?:n\s*°?|no)?\s*\d", _plat(f["objet"])):
            cotitulaires.setdefault((f["metier"], f["_qui"], f["_mots"], f["montant"], f["duree_mois"]), []).append(f)
    for groupe in cotitulaires.values():
        for f in groupe:
            f["_co"] = {n for g in groupe if abs((date.fromisoformat(g["notifie_le"])
                                                  - date.fromisoformat(f["notifie_le"])).days) <= 548 for n in g["_noms"]}
    # La fenêtre (fin dans 60 à 365 jours, durée de 12 à 96 mois) s'applique APRÈS : sinon une vieille version
    # du contrat, dont la fin tombe dans la fenêtre, remplaçait la version à jour qui n'y tombe plus.
    for f in out:
        f["fin_estimee"] = FINS_LUES.get(((f["acheteur_siret"] or "")[:9], f["reference"]), f["fin_estimee"])
    out = [f for f in out if str(debut) <= f["fin_estimee"] <= str(fin) and 12 <= f["duree_mois"] <= 96]
    hors = lus - versions - len(out)
    # A ter. Même contrat sous deux références proches (« 20220800 » et « 2022_800 ») : même acheteur, même
    #    montant au centime (pas un plafond rond), fins à moins de deux mois.
    vus_m: dict = {}
    garde_ = []
    for f in sorted(out, key=lambda f: f["fin_estimee"]):
        # … et pas deux numéros de lot différents (CAF du Nord : lot 1 zone nord effacé par le lot 2 zone sud, 24/12/2026).
        # Comparé à tous les contrats déjà vus : une copie du lot 1 peut arriver après le lot 2.
        vus_k = vus_m.setdefault((f["metier"], f["dep"], f["_qui"], f["montant"]), [])
        if f["montant"] % 1000 and any(
                not (f["_lots"] and g["_lots"] and f["_lots"] != g["_lots"])
                and (date.fromisoformat(f["fin_estimee"]) - date.fromisoformat(g["fin_estimee"])).days <= 62 for g in vus_k):
            continue
        vus_k.append(f)
        garde_.append(f)
    out = garde_
    # R. Le contrat a-t-il déjà été relancé ? On cherche, chez le même acheteur et dans le même métier, un
    #    contrat signé au moins 6 mois APRÈS le nôtre dont l'objet reprend nos mots (contrôle n° 6 : 2 fiches
    #    sur 10 étaient déjà réattribuées). Dans le doute on retire : mieux vaut une fiche en moins qu'un
    #    artisan qui appelle pour un marché déjà donné.
    recents = con.execute(f"""
        -- un même identifiant peut couvrir plusieurs lots aux objets différents (Rouen 2026C260) : une ligne par
        -- objet. `any_value` en tirait un au hasard, et la relance du lot 7 apparaissait un passage sur deux.
        SELECT left(acheteur_id, 9), id, objet, min(dateNotification), min(codeCPV)
        FROM read_parquet('{URL}')
        -- aussi les services d'entretien et de réparation (CPV 50…) : une maintenance de chauffage classée
        -- « travaux » en 2023 est relancée en « services » en 2026 (contrôle n° 8 : parc olympique de Méribel)
        WHERE ({cpv_sql}) OR codeCPV LIKE '507%' OR codeCPV LIKE '505%' OR codeCPV LIKE '5000%'
        GROUP BY 1, 2, 3
        -- la PREMIÈRE signature doit être récente : un vieux contrat avec un avenant récent n'est pas une relance
        HAVING min(dateNotification) >= DATE '{date.today() - timedelta(days=1100)}'
    """).fetchall()
    par_acheteur: dict = {}
    for qui, ref2, objet2, signe2, cpv2 in sorted(recents, key=lambda r: tuple(str(x) for x in r)):
        m2 = next((m for m, ps in CPV.items() if any((cpv2 or "").startswith(p) for p in ps)), None)
        par_acheteur.setdefault((qui, m2), []).append((ref2, set(_jetons(objet2)), signe2, objet2))
    journal_relances, garde_ = [], []
    ecartees = set(json.loads(RELANCES_BOAMP_ECARTEES.read_text())) if RELANCES_BOAMP_ECARTEES.exists() else set()
    # Contrôle n° 65 : une commande passée dans l'accord-cadre (« MS 2025-16 - lot 7 ») n'est pas sa relance ; et une paire
    # lue puis écartée (autre lot, autre secteur) ne retire plus le contrat.
    pas_relance = lambda f, ref2, objet2: (reserve(objet2 or "") or bool(re.search(r"\bms 20\d\d", _plat(objet2)))
                                           or f"{f['_qui']}|{f['reference']}|{ref2}" in ecartees
                                           # « * » : tous les lots de la nouvelle consultation ont été lus, aucun n'est le nôtre
                                           or f"{f['_qui']}|{f['reference']}|*" in ecartees)
    for f in out:
        nos = set(_jetons(f["objet"]))
        # le nom de l'acheteur dans l'objet ne prouve rien (« patrimoine de Terres de Loire Habitat » : une
        # maintenance de portes automatiques passait pour la relance de l'électricité, 22/12/2026)
        propre = lambda w, _a=set(_jetons(f["acheteur"])): not _banal(w) and w not in _a
        signe = date.fromisoformat(f["notifie_le"])
        deja = next(((ref2, str(signe2), objet2)
                     for ref2, mots2, signe2, objet2 in (*par_acheteur.get((f["_qui"], f["metier"]), ()),
                                                         *(c for c in par_acheteur.get((f["_qui"], None), ())
                                                           if du_metier(f["metier"], _plat(c[3]))))
                     if len(nos) >= 2 and signe2 and not _meme_ref(ref2, f["reference"]) and not pas_relance(f, ref2, objet2)
                     # signé après la mi-vie du nôtre, et au moins un an plus tard : avant, c'est le même
                     # marché déclaré une seconde fois (autre titulaire, avenant), pas une relance
                     and (signe2 - signe).days >= max(365, 0.45 * 30.4 * f["duree_mois"])
                     and len(nos & mots2) >= max(2, 0.7 * len(nos))
                     # au moins un mot propre à ce marché : « lot 8 électricité » se retrouve partout
                     # (deux si l'objet n'est repris qu'aux deux tiers : « parc olympique » réécrit et alloti)
                     # … ou alors tout l'objet, numéro de lot compris (« lot 18 charpente et couverture »)
                     and ((len(nos & mots2) >= 0.8 * len(nos) and any(propre(w) for w in nos & mots2)
                           # si notre objet nomme le métier, la relance aussi (« électricité … patrimoine de Terres
                           # de Loire Habitat » n'est pas relancé par « fermetures automatiques … Terres de Loire Habitat »)
                           and (not du_metier(f["metier"], _plat(f["objet"])) or du_metier(f["metier"], _plat(objet2))))
                          # là, l'autre objet doit aussi parler de notre métier : une maintenance de chauffage
                          # n'est pas relancée par une maintenance de portes automatiques
                          or (sum(propre(w) for w in nos & mots2) >= 2 and du_metier(f["metier"], _plat(objet2))
                              and len(nos & mots2) >= 0.7 * len(nos))
                          # … sans que l'autre objet soit bien plus long : « lot 6 menuiserie intérieure bois »
                          # se retrouve dans la liste des lots d'un chantier de musée, qui n'est pas une relance
                          or (len(nos) >= 3 and nos <= mots2 and len(mots2) <= 2 * len(nos) + 3))), None)
        if not deja:
            # Relance possible, pas prouvée : même acheteur, même métier, signé plus tard, objet en partie repris
            # (contrôle n° 14 : Région Grand Est relance ses secteurs sous un titre réécrit). Mesure seulement.
            proches = [(len(nos & mots2) / max(len(nos), 1), ref2, str(signe2), objet2)
                       for ref2, mots2, signe2, objet2 in par_acheteur.get((f["_qui"], f["metier"]), ())
                       if signe2 and not _meme_ref(ref2, f["reference"])
                       and (signe2 - signe).days >= max(365, 0.45 * 30.4 * f["duree_mois"])
                       and any(not _banal(w) for w in nos & mots2)]
            # Pas une preuve : on le DIT sur la fiche au lieu de la retirer (retirer à tort cache un contrat).
            # Signal retenu après lecture des 323 cas : le nouveau marché est un contrat récurrent de notre
            # métier, et reprend l'objet à 40 % ou nomme la même commune (49 cas, en majorité de vraies relances).
            for score, ref2, signe2, objet2 in sorted(proches, reverse=True):
                o2 = _plat(objet2)
                lieu_commun = {w for w in re.findall(r"[a-z]{4,}", _plat(f["objet"]))
                               if w in _COMMUNES and w not in _MOTS_COMMUNS} & set(re.findall(r"[a-z]{4,}", o2))
                if RECURRENT_RE.search(o2) and (du_metier(f["metier"], o2) or "non programmes" in o2) \
                        and (score >= 0.4 or lieu_commun):
                    f["_relance_possible"] = {"signee_le": signe2, "objet": " ".join(objet2.split())}
                    break
        secteur = re.match(r"secteur ([a-z]+)", _plat(f["objet"]).replace("saint", "st"))
        if not deja and secteur:
            # Un accord-cadre par secteur, relancé en bloc sous un titre neuf qui nomme le même secteur : « SECTEUR
            # CHARLEVILLE - … LOT3 » → « … Maison de la Région CHARLEVILLE-MEZIERES - Lot 12 » (contrôle n° 14,
            # Région Grand Est : relance prouvée lot par lot sur l'avis d'attribution 26-117266).
            deja = next(((ref2, str(signe2), objet2)
                         for ref2, _, signe2, objet2 in par_acheteur.get((f["_qui"], f["metier"]), ())
                         if signe2 and (signe2 - signe).days >= 365 and not pas_relance(f, ref2, objet2) and re.search(
                             rf"maison de (la )?region {secteur.group(1)}|maison de {secteur.group(1)}"
                             # Verdun n'a pas de Maison de la Région : ses lots sont repris par « Maison de Saint-Dizier /
                             # Bar-le-Duc - Secteur Nord MEUSE », signés en novembre 2026 (26-45627, contrôle n° 38)
                             + ("|secteur nord meuse" if secteur.group(1) == "verdun" else ""),
                             _plat(objet2).replace("saint", "st").replace("-", " "))), None)
        if not deja:
            deja = RELANCES_LUES.get((f["_qui"], f["reference"])) or RELANCES_LUES.get(f["reference"])
        if deja:
            # Gardé à part : c'est le début du compte « prévisions justes ou fausses » (le titulaire n'y est pas).
            journal_relances.append({"_qui": f["_qui"], "reference": f["reference"], "acheteur": f["acheteur"],
                                     "objet": f["objet"],
                                     "fin_estimee": f["fin_estimee"], "relance_reference": deja[0],
                                     "relance_signee_le": deja[1], "relance_objet": deja[2]})
        else:
            garde_.append(f)
    # R bis. Une consultation relancée l'est en bloc : si un lot de « 2022039… » a été relancé sous « 2025022… »,
    #    ses autres lots le sont aussi dès que la nouvelle consultation reprend leur objet (« lot 13 peinture »).
    blocs = {(x["_qui"], x["reference"][:7]): x["relance_reference"][:7] for x in journal_relances
             if len(x["reference"] or "") >= 9 and len(x["relance_reference"] or "") >= 9}
    reste = []
    for f in garde_:
        nouveau = blocs.get((f["_qui"], (f["reference"] or "")[:7]))
        nos = set(_jetons(f["objet"]))
        deja = nouveau and nos and next(
            ((ref2, str(signe2), objet2) for ref2, mots2, signe2, objet2 in par_acheteur.get((f["_qui"], f["metier"]), ())
             if (ref2 or "")[:7] == nouveau and nos <= mots2 and len(mots2) <= 2 * len(nos) + 3
             and not pas_relance(f, ref2, objet2)), None)
        if deja:
            journal_relances.append({"_qui": f["_qui"], "reference": f["reference"], "acheteur": f["acheteur"],
                                     "objet": f["objet"], "fin_estimee": f["fin_estimee"],
                                     "relance_reference": deja[0], "relance_signee_le": deja[1],
                                     "relance_objet": deja[2], "par_bloc": True})
        else:
            reste.append(f)
    garde_ = reste
    # R ter. Relance déjà publiée au BOAMP mais pas encore signée (les DECP ne la verront qu'à la signature).
    #    Même SIREN, avis paru après la mi-vie du contrat, objet récurrent de notre métier, deux mots propres
    #    en commun (hors nom de l'acheteur). Clos : retiré. Ouvert : lien vers l'avis sur la fiche.
    #    Mesure du 22/12/2026, relue sur les LOTS des avis : 4 retirés (AP-HP Necker-Cochin ×3, Région IdF génie
    #    climatique), 2 signalés « à vérifier ». Une première version, relue sur les seuls titres, en retirait 7 à tort
    #    (GHT 44 zone Ouest, Université de Lille Littoral / Bassin minier, Lot 11 menuiserie) : d'où zone et lot.
    rec_boamp = re.compile(r"entretien|maintenance|exploitation|depannage|accord.cadre|bons? de commande|"
                           r"travaux courants|multi.?technique")
    hist = Path(__file__).parent / "out" / "boamp_historique.json"
    avis_par_siren: dict = {}
    sans_siren: list = []
    sirens_du_nom: dict = {}
    for f in garde_:
        if _nom_acheteur(f["acheteur"]):
            sirens_du_nom.setdefault(_nom_acheteur(f["acheteur"]), set()).add((f.get("acheteur_siret") or "")[:9])
    if not hist.exists():
        print("ATTENTION : out/boamp_historique.json absent, les relances déjà publiées au BOAMP ne sont pas retirées")
    # Contrôle n° 46 (AP-HP) : un contrat de 4 ans peut être relancé deux ans avant sa fin, et la lecture du jour ne remonte
    # que 400 jours. Les avis plus anciens ne changent plus : ils sont dans un fichier fixe, complété par ceux du jour.
    tous_avis = {h["idweb"]: h for h in json.loads(gzip.decompress(AVIS_ANCIENS.read_bytes()))} if AVIS_ANCIENS.exists() else {}
    if not tous_avis:
        print("ATTENTION : avis_anciens.json.gz absent, les relances de plus de 400 jours ne sont pas vues")
    tous_avis.update({h["idweb"]: h for h in (json.loads(hist.read_text()) if hist.exists() else [])})
    for h in tous_avis.values():
        # Contrôle n° 38 : 1 952 avis sur 9 619 n'ont aucun SIREN d'acheteur (Vouvray, Savoie, Région Grand Est) et
        # n'étaient comparés à rien. On les rapproche par le nom, mot pour mot, hors « ville de », « mairie »…
        # Contrôle n° 48 (Moselle, 25-85228) : le seul SIREN de l'avis peut être celui d'un tribunal ou d'une plateforme
        # (443928874 sous 316 noms d'acheteurs). Tous les avis sont donc aussi comparés par le nom, à relire.
        # Avec un SIREN, le nom doit être le même (« Nord » attirait MSA Nord, CAF du Nord : 130 paires lues, 0 relance).
        if h.get("parution") and rec_boamp.search(_plat(h["objet"])):
            sans_siren.append(h)
        for s_ in h.get("sirens") or sirens_du_nom.get(_nom_acheteur(h.get("acheteur")), ()):
            avis_par_siren.setdefault(s_, []).append(h)
    # Contrôle n° 42 : la date limite d'un avis peut avoir été repoussée par un rectificatif paru à part.
    rect_f = Path(__file__).parent / "out" / "rectificatifs.json"
    reports: dict = {}
    # du plus ancien au plus récent : le dernier rectificatif paru a raison, même s'il avance la date
    for r in sorted(json.loads(rect_f.read_text()) if rect_f.exists() else [], key=lambda r: r.get("dateparution") or ""):
        if r.get("etat") == "RECTIFICATIF" and r.get("datelimitereponse"):
            for i in r.get("annonce_lie") or ():
                reports[i] = r["datelimitereponse"]
    for h in {id(h): h for hs in (*avis_par_siren.values(), sans_siren) for h in hs}.values():
        if h["idweb"] in reports:
            if not h.get("date_limite") or datetime.fromisoformat(h["date_limite"]) != datetime.fromisoformat(reports[h["idweb"]]):
                h["heure"] = None         # l'heure lue était celle d'avant le report, même s'il ne change que l'heure
            h["date_limite"] = reports[h["idweb"]]
    vides = {"objet", "autres", "petits", "annexes", "gestion", "centre", "cite", "universite", "ghu", "ght", "contrat",
             "air", "groupe", "zone", "secteur"}
    par_id = {h["idweb"]: h for hs in (*avis_par_siren.values(), sans_siren) for h in hs}
    mots_avis = {i: _mots_titre(h.get("objet")) for i, h in par_id.items()}
    noms_rares = {w for w, n in Counter(w for m in mots_avis.values() for w in m).items() if n <= 30}
    ecartees_decp = set(json.loads(REATTRIBUTIONS_ECARTEES.read_text())) if REATTRIBUTIONS_ECARTEES.exists() else set()
    decp_a_lire: dict = {}
    lus_mots = {((f.get("acheteur_siret") or "")[:9], f["metier"], f["_mots"]): REATTRIBUES_LUS[k] for f in garde_
                if (k := ((f.get("acheteur_siret") or "")[:9], f["reference"], f["notifie_le"])) in REATTRIBUES_LUS}
    a_lire = []
    vus_mots: dict = {}     # mots (7 lettres) présents dans 5 avis au plus : noms de sites, d'équipements
    for i, h in par_id.items():
        for w in {w[:7] for w in re.findall(r"[a-z]{5,}", _plat(html.unescape(h.get("objet") or "")))}:
            vus_mots[w] = vus_mots.get(w, 0) + 1
    rares = frozenset(w for w, n in vus_mots.items() if n <= 5)
    reste, aujourdhui = [], date.today().isoformat()
    for f in garde_:
        siren = (f.get("acheteur_siret") or "")[:9]
        # la même fiche sous une autre version ou une autre entreprise (mêmes mots) part avec elle
        lu = REATTRIBUES_LUS.get((siren, f["reference"], f["notifie_le"])) or lus_mots.get((siren, f["metier"], f["_mots"]))
        if lu:
            journal_relances.append({"reference": f["reference"], "acheteur": f["acheteur"], "objet": f["objet"],
                                     "fin_estimee": f["fin_estimee"], "relance_reference": lu[0],
                                     "relance_signee_le": lu[1], "relance_objet": lu[2]})
            continue
        for ref2, signe2, objet2 in reattributions_possibles(f, recents):
            # la date fait partie de la clé : le Var et Rouen donnent la même référence tronquée à des dizaines de contrats
            decp_a_lire.setdefault(f"{siren}|{f['reference']}|{ref2} {signe2}", (f, signe2, objet2))
        # un an au moins, sauf contrat de moins de 2 ans (Le Puy-en-Velay : 20 mois, relancé au bout de 11)
        jours = 30.4 * f["duree_mois"]
        seuil = date.fromisoformat(f["notifie_le"]) + timedelta(days=max(min(365, 0.5 * jours), 0.45 * jours))
        nos = {w for w in _jetons(f["objet"]) if not _banal(w) and w not in vides and not w.isdigit()} \
            - set(_jetons(f["acheteur"]))
        candidats = [h for h in sorted(avis_par_siren.get(siren, ()), key=lambda h: h["idweb"])
                     if h.get("parution") and date.fromisoformat(h["parution"][:10]) >= seuil
                     and rec_boamp.search(_plat(h["objet"]))]
        # Rapproché par le seul nom (avis sans SIREN) : à relire, jamais automatique. « Centre communal d'action
        # sociale » ou deux communes homonymes désignent des acheteurs différents.
        certains = [h for h in candidats if h.get("sirens") and f"{siren}|{f['reference']}|{h['idweb']}" not in ecartees]
        sur, avis = True, next((h for h in certains if _meme_lot_de_site(f["objet"], h.get("lots") or ())
                                or (du_metier(f["metier"], _plat(h["objet"]))
                                    and _lot_par_deps(f["objet"], h.get("lots") or ()))), None)
        if not avis:
            # Relu le 22/12 : GHT 44 « Zone Ouest - Etanchéité » rapproché à tort de la zone Est et du seul lot
            # couverture. Une zone contraire écarte l'avis ; le lot du contrat doit se retrouver dans ceux de l'avis.
            ok = [(len(nos & set(_jetons(h["objet"]))), h) for h in certains
                  if du_metier(f["metier"], _plat(h["objet"])) and not _zone_contraire(f["objet"], h)
                  and _lot_present(f["objet"], h.get("lots") or ())]
            ok = [(n, h) for n, h in ok if n >= 2]
            if ok:
                n, avis = max(ok, key=lambda x: (x[0], x[1]["idweb"]))
                sur = n >= 3  # deux mots en commun : on signale l'avis sans retirer la fiche
        if ted := RELANCES_TED_LUES.get((siren, f["reference"])):
            num, paru, limite, sur, objet = ted
            avis = {"idweb": num, "parution": paru, "date_limite": limite, "objet": objet,
                    "heure": f"{limite[11:13]}h{limite[14:16]}" if limite and "T" in limite else None,
                    "url": f"https://www.boamp.fr/pages/avis/?q=idweb:{num}" if re.match(r"\d\d-\d+$", num) else _TED + num}
        # une référence tronquée (« 20 ») couvre plusieurs contrats : la clé porte alors aussi la date de signature
        lue = RELANCES_BOAMP_LUES.get((siren, f["reference"])) \
            or RELANCES_BOAMP_LUES.get((siren, f["reference"], f["notifie_le"]))
        if lue and lue[0] in par_id:
            avis, sur = par_id[lue[0]], lue[1]
        elif lue and lue[1] and par_id:
            # l'avis lu est sorti de l'historique (400 jours) : la relance a eu lieu, le contrat ne revient pas
            journal_relances.append({"reference": f["reference"], "acheteur": f["acheteur"], "objet": f["objet"],
                                     "fin_estimee": f["fin_estimee"], "relance_reference": lue[0],
                                     "relance_signee_le": None, "relance_objet": None})
            continue
        elif not avis:
            a_lire += [(f"{siren}|{f['reference']}|{h['idweb']}", f, h) for h in candidats
                       if du_metier(f["metier"], _plat(h["objet"]))
                       or any(du_metier(f["metier"], _plat(l)) for l in h.get("lots") or ())
                       # titre qui ne nomme pas le métier : signalisation tricolore (Caen), balisage (Cannes)
                       or _titres_proches(f, h, 2, rares)]
            # Contrôle n° 42 : 3 085 avis sans SIREN dont le nom diffère un peu du nôtre n'étaient comparés à rien
            deja_vus = {h["idweb"] for h in candidats}
            a_lire += [(f"{siren}|{f['reference']}|{h['idweb']}", f, h) for h in sans_siren
                       if h["idweb"] not in deja_vus and date.fromisoformat(h["parution"][:10]) >= seuil
                       and (_acheteur_proche(f["acheteur"], h.get("acheteur")) if not h.get("sirens")
                            else _nom_acheteur(f["acheteur"]) == _nom_acheteur(h.get("acheteur")) != frozenset())
                       and (_titres_proches(f, h, 2, rares)
                            # Franqueville-Saint-Pierre (28/12/2026) : « ECS » contre « eau chaude sanitaire », titres trop loin.
                            # Même nom exact, même métier, contrat d'entretien : l'avis se lit.
                            or (_nom_acheteur(f["acheteur"]) == _nom_acheteur(h.get("acheteur")) != frozenset()
                                and rec_boamp.search(_plat(h["objet"]))
                                and (du_metier(f["metier"], _plat(h["objet"]))
                                     or any(du_metier(f["metier"], _plat(l)) for l in h.get("lots") or ()))))]
            # Chartres (29/12/2026) : le même titre publié sous le nom du groupement d'hôpitaux ; l'acheteur n'est pas comparé ici
            mes_mots = _mots_titre(f["objet"])
            if len(mes_mots) >= 5 and any(w in noms_rares for w in mes_mots):      # un nom propre au moins : 215 paires sans lui, aucune juste
                deja_vus |= {x[0].rsplit("|", 1)[1] for x in a_lire if x[0].startswith(f"{siren}|{f['reference']}|")}
                a_lire += [(f"{siren}|{f['reference']}|{i}", f, h) for i, h in par_id.items()
                           if i not in deja_vus and mes_mots & mots_avis[i] & noms_rares
                           and len(mes_mots & mots_avis[i]) >= 0.8 * len(mes_mots | mots_avis[i])
                           and date.fromisoformat(h["parution"][:10]) >= seuil]
        # sans date limite écrite (427 des 16 205 avis anciens), un avis est tenu pour clos 4 mois après sa parution
        fin_avis = avis and (avis.get("date_limite") or (date.fromisoformat(avis["parution"][:10])
                                                         + timedelta(days=120)).isoformat())[:10]
        if avis and sur and fin_avis < aujourdhui:
            journal_relances.append({"reference": f["reference"], "acheteur": f["acheteur"], "objet": f["objet"],
                                     "fin_estimee": f["fin_estimee"], "relance_reference": avis["idweb"],
                                     "relance_signee_le": None, "relance_objet": avis["objet"],
                                     "relance_boamp_close_le": fin_avis})
            continue
        if avis:
            f["appel_ouvert"] = {"idweb": avis["idweb"], "date_limite": avis.get("date_limite"), "heure": avis.get("heure"),
                                 "url": avis.get("url"), "objet": avis["objet"], "sur": sur,
                                 "parution": avis.get("parution")}
        reste.append(f)
    garde_ = reste
    for x in journal_relances:
        x.pop("_qui", None)
    relances = len(journal_relances)
    (Path(__file__).parent / "out" / "relances.json").write_text(
        json.dumps(journal_relances, ensure_ascii=False, indent=1))
    out = garde_
    print(f"{relances} contrats déjà relancés retirés")
    # Contrôle n° 65 : au moins 17 retraits automatiques sur 224 étaient faux. Chaque paire nouvelle se lit (relances_lues.json).
    lues_f = Path(__file__).parent / "relances_lues.json"
    lues = set(json.loads(lues_f.read_text())) if lues_f.exists() else set()
    neuves = [x for x in journal_relances if f"{x['acheteur']}|{x['reference']}|{x['relance_reference']}" not in lues]
    print(f"{len(neuves)} retraits pour relance à relire")
    for x in neuves:
        print(f"  à relire : {x['acheteur']} {x['reference']} « {x['objet'][-90:]} » retiré pour {x['relance_reference']} "
              f"« {(x['relance_objet'] or '')[-90:]} »")
    # Contrôle n° 16 : l'étiquette « Déjà relancé ? » se trompait une fois sur deux à la relecture du texte entier
    # (autre région, autre lot, autre hôpital). Elle n'est plus affichée ; la liste reste à relire à la main.
    (Path(__file__).parent / "out" / "relances_possibles.json").write_text(json.dumps(
        [{"reference": f["reference"], "acheteur": f["acheteur"], "objet": f["objet"], **f["_relance_possible"]}
         for f in out if f.get("_relance_possible")], ensure_ascii=False, indent=1))
    # B. Groupement de commandes : chaque membre déclare le même marché, avec la même référence et le même
    #    titulaire. Une seule fiche.
    avant = len(out)
    out = garder(out, lambda f: (f["metier"], f["dep"], f["reference"], f["_tit"], f.get("_num")) if len(f["reference"] or "") >= 6
                 else (id(f),), lambda a, b: False)
    groupements = avant - len(out)
    # C. Un lot attribué à plusieurs entreprises : même acheteur, mêmes mots, même fin, même montant,
    #    titulaires différents. Une fiche, avec le nombre d'entreprises réellement différentes.
    unis: dict[tuple, dict] = {}
    for f in out:
        k = (f["metier"], f["dep"], f["_qui"], f["_mots"], f["fin_estimee"], f["montant"], f.get("_num"))
        if k in unis:
            unis[k]["_tits"].add(f["_tit"])
            unis[k]["_noms"] |= f["_noms"]
            if f["offres_recues"]:
                unis[k]["offres_recues"] = max(unis[k]["offres_recues"] or 0, f["offres_recues"])
        else:
            unis[k] = {**f, "_tits": {f["_tit"]}, "_noms": set(f["_noms"])}
        unis[k]["_nb"] = max(unis[k]["_nb"], f["_nb"])
    # D. Le même accord-cadre attribué à plusieurs entreprises à des dates ou des montants différents
    #    (contrôle n° 5 : deux fiches identiques, deux dates de fin). Même acheteur, même objet mot pour mot :
    #    une fiche, celle qui finit en premier.
    memes: dict[tuple, dict] = {}
    fusions_d = []   # contrôle n° 29 : cette fusion était silencieuse (lot 6 plomberie caché sous le lot 1 au Havre)
    def _lot_ref(f: dict) -> str:
        m = re.search(r"lot0*(\d+)", (f.get("reference") or "").lower())
        return m.group(1) if m else ""

    for f in sorted(unis.values(), key=lambda f: f["fin_estimee"]):
        # Contrôle n° 29 : 28 fusions relues. Même objet et autre montant = un autre lot (LOT300 / LOT500, lot 6
        # plomberie / lot 1 maçonnerie au Havre) : on ne fusionne plus. Même montant, mais deux numéros de lot dans
        # la référence (248242Lot01 / Lot0200) : deux lots aussi.
        k = (f["metier"], f["dep"], f["_qui"], f["_mots"], f["montant"], f.get("_num"))
        if k in memes and _lot_ref(memes[k]) and _lot_ref(f) and _lot_ref(memes[k]) != _lot_ref(f):
            k = k + (f["reference"],)
        if k in memes:
            fusions_d.append({k2: {c: g.get(c) for c in ("reference", "acheteur", "objet", "montant", "notifie_le",
                                                          "duree_mois", "fin_estimee")} | {"tits": sorted(g["_tits"])}
                              for k2, g in (("garde", memes[k]), ("retire", f))})
            memes[k]["_tits"] |= f["_tits"]
            memes[k]["_noms"] |= f["_noms"]
            memes[k]["_nb"] = max(memes[k]["_nb"], f["_nb"])
        else:
            memes[k] = f
    (Path(__file__).parent / "out" / "fusions_d.json").write_text(json.dumps(fusions_d, ensure_ascii=False, indent=1))
    # E. Un accord-cadre à plusieurs titulaires, déclaré une fois par titulaire avec un objet qui change
    #    (« Lot 08 électricité - INEO », « LOT 08 ELectricité ») : même acheteur, même montant, même durée, même
    #    numéro de lot (ou mêmes trois premiers mots), fins à 7 jours près. Une fiche (contrôle n° 8).
    def _lot(f: dict) -> tuple:
        # la lettre compte : « Lot n° 01A » et « Lot n° 01B » sont deux lots (lu dans out/fusions.json)
        # « LOT 6_CHAUFFAGE » : le tiret bas compte comme une lettre pour \b (contrôle n° 36, Verdun)
        m = re.search(r"\blot\s*(?:n\s*°?|no)?\s*0*(\d+\s?[a-z]?)\b", _plat(f["objet"]).replace("_", " "))
        return ("lot", m.group(1).replace(" ", "")) if m else ()

    def _meme_lot(a: dict, b: dict) -> bool:
        """L'un des deux objets est l'autre plus un nom d'entreprise : 3 mots de plus au maximum.
        « zone Ouest » et « zone Est » sont deux lots, pas deux titulaires (contrôle n° 9)."""
        # tous les mots : « est » est un mot vide pour `_jetons`, et « secteur Est » / « secteur Ouest » fusionnaient
        # « LOT N°06 … SANITAIRE » et « LOT 6_… SANITAIRES » : même lot écrit autrement (contrôle n° 36)
        x, y = ({m.lstrip("0").removesuffix("s") for m in re.findall(r"[a-z0-9]+", _plat(o["objet"])) if m != "n"}
                for o in (a, b))
        return (x <= y or y <= x) and len(x ^ y) <= 3

    groupes: dict[tuple, list] = {}
    plusieurs, fusions = 0, []
    for f in sorted(memes.values(), key=lambda f: f["fin_estimee"]):
        k = (f["metier"], f["dep"], f["_qui"], f["montant"], f["duree_mois"], f.get("_num"), _lot(f))
        tete = next((g for g in groupes.get(k, ()) if
                     (date.fromisoformat(f["fin_estimee"]) - date.fromisoformat(g["fin_estimee"])).days <= 7
                     and _meme_lot(f, g)), None)
        if tete and k[-1]:
            garde_avant = tete["objet"]
            tete["_tits"] |= f["_tits"]
            tete["_noms"] |= f["_noms"]
            tete["_nb"] = max(tete["_nb"], f["_nb"])
            plusieurs += 1
            # l'objet le plus court est celui sans nom d'entreprise (« … zinguerie - LALANNE ») : c'est lui qu'on garde
            if len(_jetons(f["objet"])) < len(_jetons(tete["objet"])):
                tete["objet"] = f["objet"]
            # chaque fusion est écrite pour être relue : fusionner à tort cache un contrat (contrôle n° 9)
            fusions.append({"gardee": tete["reference"], "objet_garde": garde_avant, "fusionnee": f["reference"],
                            "objet_fusionne": f["objet"], "acheteur": f["acheteur"], "montant": f["montant"]})
        else:
            groupes.setdefault(k, []).append(f)
    (Path(__file__).parent / "out" / "fusions.json").write_text(
        json.dumps([{"etape": "E", **x} for x in fusions] + fusions_abis, ensure_ascii=False, indent=1))
    print(f"{plusieurs} fiches en double pour un accord-cadre à plusieurs titulaires retirées -> out/fusions.json")
    # G. Même contrat déclaré deux fois sous deux références et deux libellés (contrôle n° 21 : Cenon
    #    « LOT 3 MENUISERIE ALU ACIER VITRERIE » et « … ville de Cenon - Menuiserie alu, acier, vitrerie »).
    #    Même acheteur, métier, signature, montant et durée ; même titulaire (SIREN) ou titulaire non déclaré ;
    #    pas deux numéros de lot ni deux zones différents ; deux mots propres en commun hors nom de l'acheteur.
    def _propres(f: dict) -> set:
        return {w for w in _jetons(f["objet"]) if not _banal(w) and len(w) >= 3} - set(_jetons(f["acheteur"]))

    def _zone(f: dict) -> set:
        o = _plat(f["objet"])
        z = set(re.findall(r"\b(?:zones?|secteurs?|sites?|compagnies?|agences?)\s+([a-z0-9]+(?:\s+(?:et\s+)?[a-z0-9]+){0,4})", o))
        tete = re.match(r"^\W*(?:lot\s*)?(\d{1,3})\s*[-–:]", o)   # « 13 - D5 - Petits travaux… » : lot 13
        return z | ({"lot " + tete.group(1)} if tete else set())

    fusions_g, par_g = [], {}
    for f in (f for g_ in groupes.values() for f in g_):
        par_g.setdefault((f["metier"], f["dep"], f["_qui"], f["notifie_le"], f["montant"], f["duree_mois"]), []).append(f)
    groupes = par_g
    for k in list(groupes):
        g = sorted(groupes[k], key=lambda f: (f["fin_estimee"], f["reference"] or ""))
        gardes = []
        for f in g:
            tete = next((t for t in gardes
                         if (t["notifie_le"], t["montant"], t["duree_mois"]) == (f["notifie_le"], f["montant"], f["duree_mois"])
                         and ((t["_tits"] & f["_tits"]) or not (t["_tits"] - {""}) or not (f["_tits"] - {""}))
                         and (not _lot(t) or not _lot(f) or _lot(t) == _lot(f))
                         and (not t.get("_num") or not f.get("_num") or t["_num"] == f["_num"])
                         and (not _zone(t) or not _zone(f) or _zone(t) == _zone(f))
                         and len(_propres(t) & _propres(f)) >= 2), None)
            if tete:
                fusions_g.append({"etape": "G", "gardee": tete["reference"], "objet_garde": tete["objet"],
                                  "fusionnee": f["reference"], "objet_fusionne": f["objet"],
                                  "acheteur": f["acheteur"], "montant": f["montant"]})
                tete["_tits"] |= f["_tits"]
                tete["_noms"] |= f["_noms"]
                tete["_nb"] = max(tete["_nb"], f["_nb"])
                tete["offres_recues"] = max(tete["offres_recues"] or 0, f["offres_recues"] or 0) or None
            else:
                gardes.append(f)
        groupes[k] = gardes
    (Path(__file__).parent / "out" / "fusions_g.json").write_text(json.dumps(fusions_g, ensure_ascii=False, indent=1))
    print(f"{len(fusions_g)} contrats déclarés deux fois retirés -> out/fusions_g.json")
    # H. Contrôle n° 29 : au Havre, le lot 6 plomberie et le lot 1 maçonnerie portent tous deux le code « peinture »
    #    de l'accord-cadre, avec le même objet, qui ne nomme aucun métier. Même acheteur, même objet, même jour,
    #    montants différents, aucun mot du métier dans l'objet : le code est celui de l'accord-cadre, pas du lot.
    #    3 groupes, 7 fiches au 22/12/2026 ; écrits dans out/metier_incertain.json.
    tous = [f for g_ in groupes.values() for f in g_]
    lots_meme_objet: dict[tuple, list] = {}
    for f in tous:
        lots_meme_objet.setdefault((f["metier"], (f.get("acheteur_siret") or "")[:9], _plat(f["objet"]),
                                    f["notifie_le"]), []).append(f)
    incertains = {id(f) for k_, v in lots_meme_objet.items()
                  if len(v) >= 2 and len({f["montant"] for f in v}) > 1 and not du_metier(k_[0], k_[2]) for f in v}
    (Path(__file__).parent / "out" / "metier_incertain.json").write_text(json.dumps(
        [{c: f.get(c) for c in ("reference", "metier", "acheteur", "objet", "montant", "notifie_le")}
         for f in tous if id(f) in incertains], ensure_ascii=False, indent=1))
    groupes = {k_: [f for f in v if id(f) not in incertains] for k_, v in groupes.items()}
    print(f"{len(incertains)} contrats au métier incertain retirés -> out/metier_incertain.json")
    # F. Liste resserrée (décision de Hugo du 21/12/2026, après quatre contrôles entre 7 et 9 fausses sur 20) :
    #    on ne garde que ce qui revient à coup sûr. L'objet doit dire « entretien », « maintenance », « bons de
    #    commande »… ; et la durée déclarée doit dépasser 12 mois, car « 12 mois » est le plus souvent la première
    #    année d'un contrat reconductible, dont la vraie fin est inconnue (contrôle n° 8 : Roannais, fin 2030).
    out, ecartes = [], []
    gardees: list = []
    lots_nommes: dict[str, str] = {}
    for g in groupes.values():
        for f in g:
            # contrôle n° 35 : deux déclarations du même marché, l'une au nom de l'entreprise qui l'a repris
            # (« C.A.P.R » après « LUC Depetris (C.A.P.R) ») : une seule entreprise.
            # Entreprises : même SIREN, ou un mot distinctif commun dans le nom (regroupement de proche en proche).
            f["_noms"] |= f.get("_co", set())
            f["_tits"] |= {tit for tit, _ in f.get("_co", set())}
            paquets: list = []
            # une copie sans titulaire n'est pas une seconde entreprise (Indre-et-Loire, 28/12)
            for tit, nom in sorted(x for x in f["_noms"] if any(x)):
                lies = [p_ for p_ in paquets if tit in p_["t"] or (nom and meme_entreprise(nom, p_["n"]))]
                neuf = {"t": {tit}, "n": [nom] if nom else []}
                for p_ in lies:
                    neuf["t"] |= p_["t"]; neuf["n"] += p_["n"]; paquets.remove(p_)
                paquets.append(neuf)
            f["attributaires"] = max(min(len(f["_tits"] - {""}) or 1, len(paquets) or 1), f["_nb"])
            fiche = {k: v for k, v in f.items() if not k.startswith("_")}
            if f["_qui"] == "200052264" and f["objet"] == TITRE_GRAND_EST and f["_cpv"] in LOTS_GRAND_EST:
                lots_nommes[f["reference"]] = ("Accord-cadre relatif aux travaux d’entretien courant, de maintenance et de mise en "
                                               f"conformité - {LOTS_GRAND_EST[f['_cpv']]}")
            raison = ("durée de 12 mois ou moins" if f["duree_mois"] <= 12 else
                      # « Travaux de gros entretien gymnase Coubertin », marché simple de 15 mois : un chantier sur un
                      # bâtiment, pas un contrat qui revient (contrôle n° 11). Un essai plus large (tout marché simple
                      # sans mot d'entretien courant) écartait 203 contrats, dont une majorité d'entretiens réels : abandonné,
                      # la colonne `nature` dit « Marché » pour beaucoup de contrats d'entretien.
                      "gros entretien d'un bâtiment, marché simple" if not f["_accord"] and f["duree_mois"] <= 24
                      and re.search(r"gros entretien", _plat(f["objet"]))
                      and not re.search(r"accord|bons? de commande|patrimoine|logements|batiments", _plat(f["objet"])) else
                      "objet sans mot de contrat récurrent" if not SUR.search(_plat(f["objet"])) else None)
            if raison:
                ecartes.append({"raison": raison, **fiche})
            else:
                gardees.append((f, fiche))
    # après le filtre : un doublon n'est retiré que si l'autre fiche est vraiment publiée
    presentes = {(f["_qui"], f["reference"]) for f, _ in gardees}
    gardees = [(f, x) for f, x in gardees if not (f["reference"] in DOUBLONS_LUS
                                                  and (f["_qui"], DOUBLONS_LUS[f["reference"]]) in presentes)]
    out = [x for _, x in gardees]
    doublons_possibles([f for f, _ in gardees])
    (Path(__file__).parent / "out" / "ecartes.json").write_text(json.dumps(ecartes, ensure_ascii=False, indent=1))
    print(f"{len(ecartes)} contrats écartés par le resserrement -> out/ecartes.json")
    print(f"{lus} lignes lues : {versions} versions anciennes, {hors} hors fenêtre, "
          f"{groupements} doublons de groupement retirés")
    # Mesuré le 01/01/2027 : un contrat de 4 ans parti le 1er janvier 2024 finit le 31 décembre 2027, la fiche disait « JAN 2028 »
    # (41 contrats). En dernier, pour ne rien changer aux rapprochements ; une fin lue dans l'avis reste telle quelle, même un 1er.
    for f in out:
        if f["fin_estimee"][8:10] == "01" and ((f["acheteur_siret"] or "")[:9], f["reference"]) not in FINS_LUES:
            f["fin_estimee"] = str(date.fromisoformat(f["fin_estimee"][:10]) - timedelta(days=1))
    out.sort(key=lambda r: (r["metier"], r["dep"], r["fin_estimee"]))
    compter_titres(con, out)
    for f in out:
        f["objet"] = f["objet"].rstrip(". ") + lieu if (lieu := LIEU_AU_TITRE.get(((f["acheteur_siret"] or "")[:9], f["reference"]))) else f["objet"]
        if (f["acheteur_siret"] or "")[:9] == "200052264":
            f["objet"] = lots_nommes.get(f["reference"], f["objet"])
        if ((f["acheteur_siret"] or "")[:9], f["reference"]) in MONTANTS_FLOUS:
            f["montant_flou"] = True
        if double := MONTANTS_DOUBLES.get(((f["acheteur_siret"] or "")[:9], f["reference"])):
            f["montant_autre"], f["montant_autre_avis"] = double
        if autre := DUREES_DOUTEUSES.get(((f["acheteur_siret"] or "")[:9], f["reference"])):
            f["duree_autre"] = autre
    durees_changees(con, out)
    dest = Path(__file__).parent / "out" / "echeances.json"
    dest.parent.mkdir(exist_ok=True)
    dest.write_text(json.dumps(out, ensure_ascii=False, indent=1))
    copies_possibles(con, out)      # après l'écriture : un contrôle en panne ne doit pas priver le site de ses contrats
    a_lire_attribution(out)
    # Seules les paires d'une fiche affichée se relisent : les filtres d'après la section R en retirent encore.
    affichees = {f"{(r.get('acheteur_siret') or '')[:9]}|{r['reference']}" for r in out}
    a_lire = [x for x in a_lire if x[0].rsplit("|", 1)[0] in affichees]
    nouvelles = [x for x in a_lire if x[0] not in ecartees]
    for cle, f, h in nouvelles[:40]:
        print(f"  à relire : relance possible {cle} | {f['objet'][:80]!r} / {h['objet'][:80]!r}")
    print(f"{len(nouvelles)} relances BOAMP à relire")
    decp_a_lire = {k: v for k, v in decp_a_lire.items() if k.rsplit("|", 1)[0] in affichees}
    neuves = [(k, v) for k, v in decp_a_lire.items() if k not in ecartees_decp]
    for cle, (f, _, objet2) in neuves[:40]:
        print(f"  à relire : réattribution possible {cle} | {f['objet'][:80]!r} / "
              f"{' '.join(objet2.split())[:80]!r}")
    print(f"{len(neuves)} réattributions possibles à relire")
    (Path(__file__).parent / "out" / "reattributions_a_lire.json").write_text(
        json.dumps({k: " ".join(v[2].split()) for k, v in sorted(decp_a_lire.items())}, ensure_ascii=False, indent=0))
    (Path(__file__).parent / "out" / "relances_boamp_a_lire.json").write_text(
        json.dumps(sorted(x[0] for x in a_lire), ensure_ascii=False, indent=0))
    par = {m: sum(r["metier"] == m for r in out) for m in CPV}
    print(f"{len(out)} contrats à échéance ({par}) -> {dest}")
    print(f"{reserves} marchés subséquents retirés (réservés aux entreprises déjà retenues)")


if __name__ == "__main__":
    main()
