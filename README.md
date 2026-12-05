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
- Worker Celery : `.venv/Scripts/celery -A config worker -l info --pool=solo`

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
| `apps/paiements` | Orange Money / Moov Money via agrégateur, webhooks signés |
| `apps/fournisseuse` | Espace fournisseuse : saisie, photos, import Excel, stock, ruptures |
| `apps/sourcing` | Demandes de sourcing (phase 2) |
| `apps/backoffice` | Taux de change, tarifs de fret, marges, rapports |

## Production

`DJANGO_SETTINGS_MODULE=config.reglages.prod` : HTTPS forcé, stockage S3/MinIO
(bucket public pour les photos, bucket privé à URL signée pour factures et documents de douane).
