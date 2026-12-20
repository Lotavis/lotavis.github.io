# Notes techniques — API BOAMP

- API gratuite, sans compte : https://boamp-datadila.opendatasoft.com/api/explore/v2.1/catalog/datasets/boamp/records
- ~1,74 M d'avis au total (vérifié le 2026-12-20).
- Champs utiles : idweb, objet, nomacheteur, code_departement, dateparution, datelimitereponse,
  nature (APPEL_OFFRE / ATTRIBUTION…), descripteur_libelle (métiers, ex. « Electricité (travaux) »),
  type_marche, url_avis, donnees (avis complet JSON/eForms).
- Filtre testé (fonctionne) :
  where=dateparution>='2026-12-13' AND nature='APPEL_OFFRE' AND search(descripteur_libelle,'electricite')
  → 65 appels d'offres « électricité » ouverts publiés en 7 jours (13→20/12/2026).
- Constat : beaucoup d'avis sont multi-lots (électricité = 1 lot parmi plusieurs) → valeur de l'analyse :
  isoler le lot pertinent, taille, délai, chances pour une petite entreprise.
