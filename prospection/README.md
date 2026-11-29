# Prospection automatique (gratuite)

Cycle quotidien : réponses (IMAP) → relances J+4 / J+9 → SMS de relance → nouveaux emails → réapprovisionnement (OpenStreetMap + audit des sites).

## Installation
1. `cp config.example.json config.json` et remplis-le (domaine d'envoi **secondaire**, mot de passe d'application Gmail, SIRET).
2. Test à blanc : `python3 prospect.py run --force` (simulation, rien n'est envoyé ni modifié).
3. Cron (tous les jours ouvrés, de 9h à 17h, toutes les heures) :
   `0 9-17 * * 1-5  cd /chemin/prospection && python3 prospect.py run --go >> run.log 2>&1`
   Le script respecte lui-même les horaires (lun-ven 9h-18h, hors fériés) et les quotas.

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
