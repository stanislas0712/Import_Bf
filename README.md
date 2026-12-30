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
.venv/Scripts/python manage.py createsuperuser   # téléphone + e-mail (l'e-mail sert à se connecter)
.venv/Scripts/python manage.py seed_demo         # catalogue de démo (30 produits, DEBUG uniquement)
.venv/Scripts/python manage.py runserver
```

- Boutique : http://localhost:8000/ (connexion par OTP : en dev, le code s'affiche à l'écran)
- Espace gestionnaire : http://localhost:8000/gestionnaire/ (compte de démo : voir `seed_demo.py` ; l'ancienne adresse `/fournisseuse/` y renvoie)
- Back-office (Django admin, thème Jazzmin réglé dans `JAZZMIN_SETTINGS`) : http://localhost:8000/admin/ — connexion par e-mail + mot de passe,
  sans code d'application (`ADMIN_2FA=True` rend la double authentification obligatoire)
- Worker Celery (facultatif en local, les tâches s'exécutent tout de suite) :
  `DJANGO_SETTINGS_MODULE=config.reglages.dev .venv/Scripts/celery -A config worker -l info --pool=solo`

Sans `DJANGO_SETTINGS_MODULE`, le serveur web et Celery démarrent en **production** ; seul
`manage.py` utilise les réglages de développement.

## Tests et qualité

```bash
.venv/Scripts/python -m pytest
.venv/Scripts/python -m ruff check . && .venv/Scripts/python -m ruff format --check .
.venv/Scripts/python -m pytest apps/paiements --cov=apps/paiements --cov-report=term-missing
```

## Structure

| Dossier | Rôle |
|---|---|
| `config/reglages/` | `base`, `dev`, `test`, `prod` (variables lues dans `.env`) |
| `apps/comptes` | Utilisateur identifié par téléphone ; trois rôles (client, gestionnaire, administrateur) qui décident des accès |
| `apps/catalogue` | Produits, catégories, fiches proposées par le gestionnaire, calcul du prix |
| `apps/commandes` | Panier, commandes (paiement unique), factures PDF, remise au client |
| `apps/paiements` | Orange Money / Moov Money via CinetPay (simulé en local), notifications vérifiées, avoirs et remboursements |
| `apps/gestionnaire` | Espace du gestionnaire (en français) : saisie des fiches, photos, import Excel, stock, ruptures |
| `apps/sourcing` | Demandes de sourcing (phase 2, application encore vide) |
| `apps/backoffice` | Taux de change, tarifs de fret, paramètres de prix, tableau de bord de l'agence |
| `apps/notifications` | SMS (console en local, Orange en production) et journal des envois |
| `apps/journal` | Journal d'audit en lecture seule |

## Rôles et droits

| Rôle | Où | Peut |
|---|---|---|
| Client | le site | acheter, payer, suivre ses commandes |
| Fournisseur | `/fournisseur/` | proposer des produits, confirmer la disponibilité, exécuter ses missions d'achat, préparer ses colis ; ne voit ni les clients, ni les prix de vente, ni les marges |
| Entreprise | `/entreprise/` (et `/gestionnaire/` pour la saisie des fiches) | ce que lui donnent ses fonctions ; jamais les utilisateurs, le journal d'audit ni l'administration |
| Administrateur | `/entreprise/`, plus les utilisateurs, « Fonctions et droits », le journal d'audit et l'administration, réservés à lui seul | tout |

Les accès à l'administration (`is_staff`, `is_superuser`) découlent du rôle : on change le rôle,
jamais ces cases. Un compte « entreprise » reçoit une ou plusieurs **fonctions** (Catalogue,
Commandes, Logistique, Comptable, Responsable commercial, Administration) ; il cumule leurs droits.

La matrice des droits (`apps/comptes/groupes.py`) sert de départ. L'administrateur la règle
ensuite dans l'espace entreprise, « Fonctions et droits » : un niveau par fonction et par domaine
(aucun, lecture, écriture, écriture et validation ; demande ou validation pour les
remboursements). Chaque changement est noté au journal d'audit, et un droit retiré ne revient pas
au `migrate` suivant. Remboursements, avoirs et encaissements manuels sont toujours demandés par
une personne et validés par une autre (RG-ACC-04) : il faut donc deux comptes habilités.

Côté serveur, chaque vue des espaces porte un contrôle d'accès (404 hors de l'espace, 403 sans le
droit) ; `apps/comptes/tests/test_acces_vues.py` parcourt toutes les routes et échoue si une vue
en manque.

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

- Icônes : pack « 325 Outline Icon » d'Asep Hendrayana (Vecteezy, licence gratuite), et Font Awesome
  pour le logo WhatsApp. Le crédit du pied de page est obligatoire : ne pas le retirer.
  Pour une nouvelle icône : déposer `icones-vecteezy/<nom>.svg` (24 × 24, dossier jamais publié),
  utiliser `{% icon "nom" %}`, puis lancer `python manage.py build_icons`.
- Photos : carrées à l'affichage ; elles défilent sur les cartes (4 au plus) et sur la fiche
  (`interface/js/photos.js`). Miniatures de 600 px : `python manage.py make_thumbnails --all`
  refait celles créées avant ce format.

## Paiement unique et factures

Le client paie sa commande en une seule fois, au prix affiché et figé à la commande (achat,
transport, dédouanement et transit compris) ; rien n'est demandé à l'arrivée. Statuts :
En attente de paiement → Payée → Achat en attente → Achat confirmé → En préparation → Expédiée
→ En transit → Arrivée au Burkina Faso → En cours de dédouanement → Dédouanée → En attente de
livraison → En cours de livraison → Livrée → Terminée (écarts : Annulée, Produit indisponible,
En litige, En remboursement, Remboursée). Transitions contrôlées (`ALLOWED_TRANSITIONS`,
`apps/commandes/services.py`). « Payée » ne s'obtient que par un paiement vérifié, « Livrée »
que par le code de remise, « Remboursée » qu'une fois tout l'argent rendu. Une commande payée ne
s'annule pas : elle passe « En remboursement » (admin › « Annuler et rembourser »).

Chaque remboursement exécuté, total ou partiel, émet une **facture d'avoir** (`AV-2026-000001`),
figée comme la facture. Le client retrouve factures et avoirs dans « Mes factures »
(`/compte/factures/`).

À chaque commande payée et à chaque alerte de paiement, l'équipe (comptes actifs avec une
adresse e-mail et le droit de voir les commandes) reçoit un e-mail ; les commandes payées à
traiter sont aussi en tête du tableau de bord. Production : `EMAIL_HOST`, `EMAIL_HOST_USER`,
`EMAIL_HOST_PASSWORD`, `DEFAULT_FROM_EMAIL` (signalés au démarrage s'ils manquent).

Au passage à « Payée », une facture est émise (`apps/commandes/factures.py`) : numéro continu
par année (`FA-2026-000001`), contenu copié à l'émission, jamais modifiée ni supprimée. Le client
la télécharge en PDF depuis sa commande ; l'agence la retrouve dans l'admin › Factures. Mentions
du vendeur : variables `INVOICE_SELLER_NAME`, `_ADDRESS`, `_PHONE`, `_EMAIL`, `_IFU`, `_RCCM`
(signalées au démarrage en production si l'une manque). PDF produit par fpdf2, police Inter
(`apps/commandes/polices/`, licence OFL).

## Remise au client

Le passage à « En attente de livraison » (marchandise dédouanée et prête) envoie au client un code à 6 chiffres (valable `HANDOVER_CODE_DAYS` jours,
30 par défaut, 5 essais). L'agence le saisit dans l'admin : commande → « Remettre au client (code) ».
Droit nécessaire : « Peut remettre une commande au client » (`orders.peut_remettre`).

## Sauvegardes

Chaque nuit à 2 h, Celery sauvegarde la base (`pg_dump`), copie les documents nouveaux ou modifiés
et fait la rotation (30 copies quotidiennes, 8 hebdomadaires, 12 mensuelles). Tout est chiffré
(AES-256-GCM) avant de quitter le serveur. Chaque dimanche, la dernière copie est restaurée dans une
base temporaire et contrôlée. Chaque matin, une alerte part si la dernière copie ou le dernier test
de restauration sont trop anciens. Historique : Admin › Sauvegardes, plus un bloc au tableau de bord.
Les échecs sont envoyés par e-mail aux administrateurs.

```bash
python manage.py generer_cle_sauvegarde       # une fois : clé à mettre dans BACKUP_ENCRYPTION_KEY
python manage.py sauvegarder                  # sauvegarde immédiate
python manage.py verifier_sauvegarde          # test de restauration (--liste : copies disponibles)
python manage.py restaurer_sauvegarde <copie> --base <base neuve>
```

En développement, les copies vont dans `sauvegardes/` (ignoré par git). Si les outils PostgreSQL ne
sont pas dans le PATH : `BACKUP_PG_BIN_DIR`. Politique, procédure de restauration pas à pas et garde
de la clé : [docs/sauvegardes.md](docs/sauvegardes.md).

## API (v1, lecture)

Base de l'application mobile de la phase 2, sous `/api/v1/`, en JSON seulement :

| Adresse | Accès | Contenu |
| --- | --- | --- |
| `categories/` | public | catégories actives |
| `produits/` (`?q=`, `?categorie=`) | public | produits publiés, prix en FCFA, paliers dans le détail |
| `produits/<slug>/` | public | fiche : photos, variantes en vente, prix par quantité |
| `commandes/`, `commandes/<numéro>/` | connecté | ses commandes seulement (404 pour celle d'un autre) |
| `messages/`, `messages/<id>/lu/` (POST) | connecté | ses messages, marquer comme lu |

Jamais exposés : prix d'achat, fournisseur, coût, détail du calcul, marges, code de remise.
Authentification par la session du site (jeton CSRF pour les écritures) ; celle de l'application
mobile viendra avec elle. Limites : `API_RATE_ANON` (60/minute) et `API_RATE_USER` (120/minute).

## Production

`DJANGO_SETTINGS_MODULE=config.reglages.prod` : HTTPS forcé, stockage S3/MinIO
(bucket public pour les photos, bucket privé à URL signée pour factures et documents de douane).
Le paiement simulé et la passerelle SMS « console » y sont refusés au démarrage, ainsi que
(`apps/paiements/checks.py`) : `DEBUG`, `PAYMENT_ALLOW_SIMULATED`, un `SITE_URL` qui n'est pas
en https, des clés CinetPay manquantes et `CINETPAY_MODE` autre que `live`. La page de paiement
simulée n'existe pas dans les adresses du site hors développement.

Deux processus Celery, avec la même variable : `celery -A config worker` et
`celery -A config beat`. Tâches planifiées (`CELERY_BEAT_SCHEDULE`) : taux du marché chaque
matin, vérification des paiements en attente toutes les 5 minutes, rapprochement des paiements
réussis avec CinetPay chaque nuit (écarts en alerte au tableau de bord), purge des codes SMS
chaque nuit, sauvegardes (voir plus haut). Le serveur doit avoir `pg_dump`, `pg_restore` et `psql`
en version supérieure ou égale à celle de PostgreSQL : sans eux, le site refuse de démarrer.

Suivi des erreurs : Sentry, actif si `SENTRY_DSN` est renseigné (sinon `check --deploy` le
signale). Rien de personnel n'est envoyé : ni identité, ni adresse IP, ni cookies, ni corps ou
paramètres de requête, ni variables locales ; téléphones et codes à 6 chiffres sont masqués dans
les messages (`config/suivi.py`). `SENTRY_RELEASE` (par exemple le commit déployé) relie une erreur
à sa version ; `SENTRY_TRACES_SAMPLE_RATE` (0 par défaut) mesure une part des requêtes.

### Paiements : réglages et rotation des clés

Variables : `CINETPAY_API_KEY`, `CINETPAY_SITE_ID`, `CINETPAY_SECRET_KEY`, `CINETPAY_MODE=live`,
`SITE_URL=https://…`, et en option `PAYMENT_NOTIFY_IPS` (adresses de CinetPay),
`PAYMENT_DOUBLE_VALIDATION_ABOVE` (seuil de double validation des remboursements, 100 000 FCFA
par défaut). Les clés ne vivent que dans l'environnement du serveur, jamais dans le dépôt.

Rotation (à faire au moins une fois par an, et immédiatement en cas de doute) :

1. Choisir un moment creux : aucun paiement ne doit être en cours (admin › Paiements, filtre
   « en attente ») ; les paiements commencés pendant la bascule seront rattrapés par la
   vérification toutes les 5 minutes.
2. Dans l'espace marchand CinetPay, générer la nouvelle clé API et la nouvelle clé secrète.
3. Mettre à jour `CINETPAY_API_KEY` et `CINETPAY_SECRET_KEY` sur le serveur, puis redémarrer
   le site et les deux processus Celery (`docker compose up -d`).
4. Révoquer les anciennes clés dans l'espace CinetPay.
5. Contrôler : `manage.py check --deploy`, un paiement réel de petit montant, puis l'absence
   d'alerte « signature invalide » au tableau de bord dans l'heure qui suit.
6. Noter la date de rotation dans le journal d'exploitation.

En cas de fuite d'une clé, faire 2 à 4 sans attendre : changer le code ne suffit pas, seule la
révocation dans l'espace CinetPay rend l'ancienne clé inutilisable.
