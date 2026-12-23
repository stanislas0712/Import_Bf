# Plateforme d'import Chine – Burkina

Monolithe Django 5.2 + DRF, PostgreSQL 16, Celery/Redis, HTMX.
Cahier des charges : document interne, non versionné.

## Démarrage (Windows, Git Bash)

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r dependances/dev.txt
cp .env.example .env            # puis remplacer DJANGO_SECRET_KEY
docker compose up -d db redis   # PostgreSQL sur le port 55432, Redis sur 6379
.venv/Scripts/python manage.py migrate
.venv/Scripts/python manage.py createsuperuser   # identifiant = numéro de téléphone
.venv/Scripts/python manage.py seed_demo         # catalogue de démo (30 produits, DEBUG uniquement)
.venv/Scripts/python manage.py runserver
```

- Boutique : http://localhost:8000/ (connexion par OTP : en dev, le code s'affiche à l'écran)
- Espace fournisseuse (anglais / chinois) : http://localhost:8000/fournisseuse/ (compte de démo : voir `seed_demo.py`)
- Back-office (Django admin) : http://localhost:8000/admin/
- Worker Celery (facultatif en local, les tâches s'exécutent tout de suite) :
  `DJANGO_SETTINGS_MODULE=config.reglages.dev .venv/Scripts/celery -A config worker -l info --pool=solo`

Sans `DJANGO_SETTINGS_MODULE`, le serveur web et Celery démarrent en **production** ; seul
`manage.py` utilise les réglages de développement.

## Tests et qualité

```bash
.venv/Scripts/python -m pytest
.venv/Scripts/python -m ruff check . && .venv/Scripts/python -m ruff format --check .
```

## Structure

| Dossier | Rôle |
|---|---|
| `config/reglages/` | `base`, `dev`, `test`, `prod` (variables lues dans `.env`) |
| `apps/comptes` | Utilisateur identifié par téléphone, rôles : client, fournisseuse, agent catalogue, logistique, admin |
| `apps/catalogue` | Produits, catégories, propositions de la fournisseuse, calcul du prix |
| `apps/commandes` | Panier, commandes, acompte/solde, lots de fret |
| `apps/paiements` | Orange Money / Moov Money via CinetPay (simulé en local), notifications vérifiées, avoirs et remboursements |
| `apps/fournisseuse` | Espace fournisseuse : saisie, photos, import Excel, stock, ruptures |
| `apps/sourcing` | Demandes de sourcing (phase 2, application encore vide) |
| `apps/backoffice` | Taux de change, tarifs de fret, paramètres de prix, tableau de bord de l'agence |
| `apps/notifications` | SMS (console en local, Orange en production) et journal des envois |
| `apps/journal` | Journal d'audit en lecture seule |

## Front (CSS et JavaScript)

Sources dans `interface/`, compilées par esbuild dans `static/css/dist/` et `static/js/dist/`.
Les fichiers compilés sont commités : le serveur n'a pas besoin de Node. La CI vérifie qu'ils
correspondent aux sources.

```bash
npm ci --ignore-scripts   # une fois (Node 22 ou plus)
npm run build             # après toute modification de interface/
npm run watch             # recompile à chaque enregistrement
```

- `interface/css/base.css` : variables (couleurs, espacements, rayons, ombres, durées), mode
  sombre, remise à zéro. Aucune couleur en dur ailleurs ; les contrastes AA sont testés
  (`apps/catalogue/tests/test_interface.py`).
- `interface/css/components.css` : composants communs ; `interface/css/pages/<page>.css` : une
  feuille par page, chargée par le gabarit dans `{% block css %}`.
- `interface/js/site.js` : commun (Alpine.js en version « CSP », thème, photos) ; un fichier par
  page (`produit.js`, `commande.js`). Aucun script en ligne, aucun CDN.
- Mode sombre : suit le réglage du téléphone, ou le choix du bouton « Thème » (mémorisé).

## Icônes et photos

- Icônes : Font Awesome Free, hébergées par le site. Après avoir utilisé un nouveau nom dans
  `{% icon "nom" %}`, lancer `python manage.py build_icons`.
- Photos : carrées à l'affichage ; elles défilent sur les cartes (4 au plus) et sur la fiche
  (`interface/js/photos.js`). Miniatures de 600 px : `python manage.py make_thumbnails --all`
  refait celles créées avant ce format.

## Remise au client

Le paiement du solde envoie au client un code à 6 chiffres (valable `HANDOVER_CODE_DAYS` jours,
30 par défaut, 5 essais). L'agence le saisit dans l'admin : commande → « Remettre au client (code) ».
Droit nécessaire : « Peut remettre une commande au client » (`orders.peut_remettre`).

## Production

`DJANGO_SETTINGS_MODULE=config.reglages.prod` : HTTPS forcé, stockage S3/MinIO
(bucket public pour les photos, bucket privé à URL signée pour factures et documents de douane).
Le paiement simulé et la passerelle SMS « console » y sont refusés au démarrage.

Deux processus Celery, avec la même variable : `celery -A config worker` et
`celery -A config beat`. Tâches planifiées (`CELERY_BEAT_SCHEDULE`) : taux du marché chaque
matin, vérification des paiements en attente toutes les 5 minutes, purge des codes SMS chaque nuit.
