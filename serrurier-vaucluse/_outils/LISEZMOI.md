# Générer le site

Toutes les pages (accueil, villes, services, tarifs, conseils), `sitemap.xml` et `robots.txt` sont produits par `generer.py`.
Ne modifiez pas les fichiers HTML générés à la main : modifiez le script, `conseils.py` ou les blocs de `blocs/`, puis relancez :

```sh
cd serrurier-vaucluse
python3 _outils/generer.py
```

- **Téléphone, e-mail, adresse du site** : en haut de `generer.py` (`TEL`, `EMAIL`, `SITE`).
- **Textes d'une ville** : liste `VILLES` (accroche, paragraphes, secteurs, communes voisines, FAQ locale), puis les
  compléments par ville dans `URGENCES`, `PLUS`, `GUIDE`, `FAQ_PLUS` et `FAQ_LOCALES` (clé = slug de la ville).
- **Ajouter une ville** : ajouter une entrée dans `VILLES` et son paragraphe dans `URGENCES`, puis son nom et sa page
  dans `PAGES` de `js/zones-map.js` (et ses coordonnées dans `POINTS` si elle n'y est pas).
- **Services et page tarifs** : listes `SERVICES`, `SERVICES_AVIGNON` (pages propres à Avignon) et `TARIFS`.
- **Page « Zones d'intervention »** : regroupements `SECTEURS` et leurs textes `SECTEURS_TEXTES` (une ville ajoutée
  dans `VILLES` doit aussi être placée dans un secteur).
- **Guides conseils** : liste `ARTICLES` de `conseils.py` (une entrée = une page `/conseils/<slug>/`, `'date'` = date
  de publication ; les plus récents en tête de liste, ils apparaissent sur l'accueil).
- **Ajouter une photo** : déposer `nom.jpg` (900 px de large) et `nom-480.jpg` (480 px) dans `img/realisations/`,
  puis ajouter une entrée dans `REALISATIONS`.
- **Ajouter une vidéo** : déposer le fichier `.mp4` dans `video/` et ajouter `'video': 'video/nom.mp4'` à une entrée
  de `REALISATIONS` (sa photo sert d'affiche). Un bouton ▶ apparaît sur la vignette et la vidéo se lit en plein écran.
- **Animations** : `js/site.js` (apparitions, cartes, compteurs, FAQ) ; la 3D (`js/door3d.js`) et la carte
  (`js/zones-map.js`) sont chargées par `site.js` seulement quand elles sont utiles.
- **Bibliothèques** : three.js et Leaflet sont hébergés dans `js/vendor/`, la police dans `fonts/` : aucun service tiers
  sauf les fonds de carte Esri. `_headers` (généré) fixe les en-têtes de sécurité et de cache sur Netlify, et `404.html`
  est la page affichée pour une adresse inconnue.
