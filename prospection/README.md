# Prospection automatique (gratuite)

Cycle quotidien : réponses (IMAP) → relances J+4 / J+9 → SMS de relance → nouveaux emails → réapprovisionnement (OpenStreetMap + audit des sites).

## Installation
1. `cp config.example.json config.json` et remplis-le (domaine d'envoi **secondaire**, mot de passe d'application Gmail, SIRET).
2. Test à blanc : `python3 prospect.py run --force` (simulation, rien n'est envoyé ni modifié).
3. Cron (tous les jours ouvrés, de 9h à 17h, toutes les heures) :
   `0 9-17 * * 1-5  cd /chemin/prospection && python3 prospect.py run --go >> run.log 2>&1`
   Le script respecte lui-même les horaires (lun-ven 9h-18h, hors fériés) et les quotas.

## Sourcing avec Google Maps Extractor (omkarcloud)
Source : https://github.com/omkarcloud/google-maps-scraper (licence MIT). C'est une **application de bureau** à télécharger sur omkar.cloud,
avec un compte gratuit (200 recherches/mois, ~500 résultats chacune). Elle n'a pas d'interface en ligne de commande : le programme
ne peut pas la piloter, c'est donc toi qui lances les recherches, et le cycle quotidien fait le reste.

1. Dans l'application : saisis une recherche (ex. « garages à Avignon »), lance, puis exporte en **CSV**.
2. Dépose le fichier dans `prospection/imports/`. Nom conseillé : `metier__ville.csv` (ex. `garage__avignon.csv`, métiers : garage, restaurant,
   coiffeur, dentiste, boulangerie, artisan, immobilier, veterinaire, institut, fleuriste). Sans ce format, le métier est déduit de la colonne de catégorie.
3. Au cycle suivant (`run --go`), le fichier est importé (doublons ignorés grâce à KGMID, établissements fermés écartés), les sites sont audités,
   les emails extraits et vérifiés, puis le fichier est rangé dans `imports/traites/`.
4. Quand le stock de prospects est bas, tu reçois une notification qui te rappelle de relancer une recherche.

Les emails ne sont **pas** dans l'export gratuit (c'est l'« enrichissement » payant d'omkarcloud) : l'audit les cherche lui-même sur les sites.
Mets une cible 1 ville + 1 métier par fichier pour garder des messages pertinents. Manuellement : `python3 prospect.py import-csv fichier.csv`.
Google Maps interdit le scraping dans ses conditions d'utilisation : l'usage de l'outil est sous ta responsabilité.

## Importer d'autres CSV (Outscraper, etc.)
Le programme ne scrape pas Google Maps lui-même (contraire à leurs CGU, et fragile). Exporte un CSV avec l'outil de ton choix
(ex. omkarcloud/google-maps-scraper, Outscraper), puis :
```
python3 prospect.py import-csv export.csv --metier garage --ville Avignon
python3 prospect.py audit
```
Les colonnes courantes (name, phone, website, emails, address, category…) sont reconnues automatiquement, les doublons ignorés.
Les liens `google.com/maps` ne sont pas pris pour des sites web.

## Vérification des emails
L'audit vérifie chaque adresse trouvée : syntaxe, domaines jetables, existence du domaine mail (MX). Une adresse invalide est écartée
(le prospect reste joignable par SMS). Aucun sondage SMTP (risque de blacklist de ton IP). Si le DNS est indisponible, rien n'est supprimé.
`python3 prospect.py verify` re-vérifie la base ; `pip install dnspython` rend le test MX plus fiable (optionnel).
Cette vérification n'attrape pas les boîtes qui n'existent pas sur un domaine valide : surveille le taux de rebonds (`reponses.log`).

## Garde-fous intégrés
- Montée en charge : 5 envois/jour la 1re semaine, +5 par semaine, plafonné par `max_*_par_jour`.
- Désinscription (« STOP ») détectée dans les réponses → blacklist ; rebonds → adresse invalide ; répondeurs ignorés.
- Un prospect qui répond n'est plus relancé. 3 emails maximum + 1 SMS, puis arrêt.
- SMS uniquement sur mobiles (06/07), jamais le week-end, la nuit ou les jours fériés.
- Désinscription manuelle (ex. réponse STOP reçue par SMS) : `python3 prospect.py optout 06XXXXXXXX`.

## SMS gratuits via ton téléphone Android
Installe l'appli open source *SMS Gateway for Android* (capcom6), active le « Local server », reporte l'adresse et le mot de passe dans `config.sms`. Le téléphone et l'ordinateur doivent être sur le même réseau (ou utilise le mode cloud de l'appli). Sans `sms` dans la config, seul l'email est utilisé.

## Où le faire tourner
Il faut une machine allumée aux heures d'envoi : ton ordinateur, un mini-serveur, ou une VM gratuite. Ne mets **jamais** `config.json` ni `prospects.db` dans un dépôt public.
