# Déploiement sur Render

Infrastructure décrite dans `render.yaml`, image dans `Dockerfile`. Région : Francfort.

| Ressource | Rôle | Offre | Prix par mois |
|---|---|---|---|
| `importfaso-web` | site (Gunicorn, fichiers statiques par WhiteNoise) | 0.5c-512mb | 7 $ |
| `importfaso-worker` | Celery : tâches et planification | 0.5c-512mb | 7 $ |
| `importfaso-redis` | files d'attente et cache | 256mb | 10 $ |
| `importfaso-db` | PostgreSQL 16, 5 Go | 0.1c-256mb | 6 $ + 1,50 $ de disque |

Total : environ **31,50 $ par mois**, hors taxes, S3, SMS, commissions CinetPay et trafic au-delà du
forfait (tarifs relevés le 30/12/2026 sur https://render.com/pricing). La base est la première
ressource à agrandir si le site ralentit (0.5c-1g : 19 $).

## Avant le premier déploiement

Sans ces éléments, `migrate` s'arrête sur une erreur et rien n'est mis en ligne : c'est voulu
(`apps/paiements/checks.py`, `apps/sauvegardes/checks.py`).

1. **Trois buckets S3** (Render n'est pas utilisé pour les fichiers) : photos publiques, documents
   privés, sauvegardes. Le dernier de préférence chez un autre fournisseur, avec ses propres clés.
2. **CinetPay** : clés réelles (celles de test sont refusées).
3. **Orange SMS** : identifiants et numéro expéditeur. Sans eux, le site démarre mais aucun client
   ne reçoit son code.
4. **Clé de sauvegarde** : `python manage.py generer_cle_sauvegarde`. En garder une copie hors de
   Render : sans elle, aucune restauration.
5. **Serveur d'e-mail** (port 587) et mentions légales (IFU, RCCM).

## Valeurs à saisir dans Render

Une seule fois, sur `importfaso-web` ; le worker les reprend.

| Variable | Remarque |
|---|---|
| `ADMIN_URL` | difficile à deviner, **avec une barre à la fin** : `gestion-7f3k2/` |
| `S3_ACCESS_KEY`, `S3_SECRET_KEY`, `S3_PUBLIC_BUCKET`, `S3_PRIVATE_BUCKET` | |
| `S3_ENDPOINT_URL` | adresse complète, en https ; ne pas laisser vide |
| `S3_REGION` | région du bucket (`auto` chez Cloudflare R2) |
| `S3_PUBLIC_DOMAIN` | domaine public des photos, sans `https://` |
| `CINETPAY_API_KEY`, `CINETPAY_SITE_ID`, `CINETPAY_SECRET_KEY` | |
| `ORANGE_SMS_CLIENT_ID`, `ORANGE_SMS_CLIENT_SECRET`, `ORANGE_SMS_SENDER` | |
| `EMAIL_HOST`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `DEFAULT_FROM_EMAIL` | |
| `INVOICE_SELLER_PHONE`, `_EMAIL`, `_IFU`, `_RCCM` | |
| `BACKUP_ENCRYPTION_KEY`, `BACKUP_S3_BUCKET`, `BACKUP_S3_ACCESS_KEY`, `BACKUP_S3_SECRET_KEY`, `BACKUP_S3_ENDPOINT_URL`, `BACKUP_S3_REGION` | bucket différent des deux autres |
| `SENTRY_DSN` | facultatif, peut rester vide |

`DJANGO_SECRET_KEY`, la base, Redis et l'adresse du site sont remplis par Render.

## Déployer

1. Pousser la branche sur GitHub : Render lit `render.yaml` dans le dépôt, pas sur ce PC.
2. Créer le Blueprint à partir de cette branche, relire le plan, saisir les valeurs, approuver.
3. Créer l'administrateur, dans le Shell de `importfaso-web` : `python manage.py createsuperuser`.
4. Vérifier : `/health/`, l'accueil avec ses styles, une photo, un SMS, un e-mail, puis
   `python manage.py sauvegarder` et `python manage.py verifier_sauvegarde`.
5. Vérifier l'adresse des visiteurs (`NUM_PROXIES=3`) : l'adresse notée dans le journal d'audit après
   une action doit être celle de votre connexion. Sinon, les limites par adresse s'appliquent
   mal (Render ne documente pas ce nombre).

Les mises en ligne suivantes sont manuelles (`autoDeployTrigger: 'off'`) : déployer
`importfaso-web` d'abord, car lui seul lance les migrations, puis `importfaso-worker`.

## Nom de domaine

L'ajouter sur `importfaso-web`, puis remplacer dans `render.yaml`, pour le site **et** le worker,
`DJANGO_ALLOWED_HOSTS` (`value: importfaso.bf`) et `SITE_URL` (`value: https://importfaso.bf`).
CinetPay utilise `SITE_URL` pour ses notifications.
