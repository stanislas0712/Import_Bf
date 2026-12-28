# Sauvegardes

Le code se trouve dans `apps/sauvegardes`. Les réglages `BACKUP_*` sont dans `config/reglages/base.py` et `prod.py`.

## Ce qui est sauvegardé

| Quoi | Quand | Comment | Conservation |
|---|---|---|---|
| Base PostgreSQL (commandes, paiements, registre, factures, avoirs, journal, comptes) | chaque nuit, 2 h | `pg_dump --format=custom`, chiffré | 30 quotidiennes (cahier v2, § 10), 8 hebdomadaires, 12 mensuelles (soit environ un an) |
| Documents (photos produits ; factures et documents de douane du bucket privé) | chaque nuit, après la base | copie des fichiers nouveaux ou modifiés, chiffrés un par un | sans limite : rien n'est effacé de la destination |
| Test de restauration | chaque dimanche, 5 h | voir « Restauration testée » plus bas | trace dans l'historique |
| Contrôle de fraîcheur | chaque jour, 9 h | e-mail si la dernière copie réussie a plus de 26 h, ou le dernier test réussi plus de 8 jours | — |

Les copies sont rangées ainsi dans le stockage « backups » :

```
base/importfaso-AAAAMMJJ-HHMMSS.dump.enc   la base, chiffrée (heure UTC)
base/importfaso-AAAAMMJJ-HHMMSS.json       le manifeste : empreintes SHA-256, comptages, migrations
documents/default/...enc                   les photos
documents/private/...enc                   les documents privés
documents/<stockage>/_index.json           les fichiers déjà copiés, avec leur taille
```

Chaque opération laisse une trace dans **Admin › Sauvegardes** : son type, son statut, son heure, sa taille, son empreinte et l'erreur éventuelle. Le **tableau de bord** montre la dernière copie réussie et le dernier test réussi, avec une alerte en rouge en cas de retard. Un échec est envoyé par e-mail aux administrateurs, c'est-à-dire aux membres qui ont le droit `backups.view_backuprun` ; les super-utilisateurs l'ont.

## Où vont les copies

- **Développement** : dans le dossier `sauvegardes/` du projet, ignoré par git.
- **Production** : dans un bucket S3 **distinct** de ceux du site, réglé par `BACKUP_S3_BUCKET` et les identifiants `BACKUP_S3_*` :
  - Ce bucket doit être chez un autre fournisseur ou sur un autre compte. Une panne, une suppression ou une fuite des identifiants du site ne doit pas atteindre les copies.
  - Activer le **versionnage** du bucket. Si le fournisseur le permet, activer aussi le **verrouillage d'objets** (object lock) pour 30 jours au moins : une copie ne peut alors être ni effacée ni réécrite, même par un intrus qui aurait les identifiants.
  - Donner aux identifiants le seul droit de lire et d'écrire dans ce bucket. Le droit de supprimer ne sert qu'à la rotation : on peut le retirer et confier la rotation à une règle de cycle de vie du bucket, par exemple supprimer après 400 jours.

Au démarrage en production, le site refuse de tourner dans quatre cas : clé absente ou invalide, bucket absent, bucket identique à celui du site, outils PostgreSQL introuvables. Une copie sur le disque du serveur ne bloque pas le démarrage mais déclenche un avertissement.

## Chiffrement et clé

Les copies sont chiffrées en AES-256-GCM avec la bibliothèque `cryptography`, avec un nonce aléatoire pour chaque fichier. Toute modification, troncature ou clé inconnue fait échouer le déchiffrement, et aucun contenu partiel n'est livré.

- **Créer la clé** : `python manage.py generer_cle_sauvegarde`, puis la mettre dans `BACKUP_ENCRYPTION_KEY`.
- **La garder hors du serveur et hors des copies.** Deux exemplaires : un gestionnaire de mots de passe de l'agence, et une copie papier au coffre. Si on perd la clé, on perd toutes les sauvegardes. Si elle fuit en même temps qu'un accès au bucket, les copies sont lisibles.
- **Changer de clé** (après le départ d'une personne qui la connaissait, ou une fois par an) :
  1. Générer une nouvelle clé.
  2. Mettre l'ancienne dans `BACKUP_OLD_ENCRYPTION_KEYS` (séparées par des virgules) et la nouvelle dans `BACKUP_ENCRYPTION_KEY`.
  3. Redémarrer le site et Celery.
  4. Garder l'ancienne clé tant qu'il reste des copies chiffrées avec elle, soit 12 mois avec la rotation par défaut.

## Restauration testée

Une sauvegarde qui n'a jamais été restaurée n'est pas une sauvegarde. Chaque dimanche, et à la demande avec `python manage.py verifier_sauvegarde`, la dernière copie passe par six étapes :

1. Elle est téléchargée, puis son empreinte est comparée à celle du manifeste.
2. Elle est déchiffrée, puis l'empreinte du contenu est contrôlée.
3. Elle est restaurée dans une base temporaire `verif_sauvegarde_…`, sur le serveur de l'application ou sur `BACKUP_VERIFY_DATABASE_URL`. Le compte doit avoir le droit de créer une base.
4. Les migrations restaurées sont comparées à celles de la base sauvegardée.
5. Huit tables clés sont comptées et doivent avoir au moins autant de lignes qu'à la sauvegarde : commandes, factures, avoirs, historique des statuts, paiements, registre, produits, journal.
6. La base temporaire est supprimée.

`verifier_sauvegarde --liste` affiche les copies disponibles. `verifier_sauvegarde base/importfaso-….dump.enc` teste une copie précise.

## Procédure de restauration (incident réel)

Avant tout, **ne rien écraser** : on restaure dans une base neuve, on contrôle, puis on bascule.

1. **Arrêter les écritures** : mettre le site en maintenance, arrêter Gunicorn, arrêter le worker et le beat Celery. Le site ne doit pas encaisser de paiements pendant la restauration.
2. **Choisir la copie** :
   `python manage.py verifier_sauvegarde --liste`
   puis la tester : `python manage.py verifier_sauvegarde <copie>`.
3. **Créer une base neuve**, par exemple `importcb_restauree`, appartenant à l'utilisateur de l'application :
   `createdb -O <utilisateur> importcb_restauree`
4. **Restaurer** :
   `python manage.py restaurer_sauvegarde <copie> --base importcb_restauree`
   La commande refuse une base qui contient déjà des tables. Le script est rejoué en une seule transaction : en cas d'erreur, la base reste vide.
5. **Contrôler** : pointer temporairement `DATABASE_URL` vers la nouvelle base, puis lancer `python manage.py migrate --check`. Comparer quelques commandes, paiements et factures récents avec les e-mails, les SMS et le tableau de bord CinetPay.
6. **Basculer** : garder l'ancienne base sous un autre nom (`ALTER DATABASE … RENAME TO …`), sans la supprimer. Pointer `DATABASE_URL` vers la base restaurée, puis redémarrer le site et Celery.
7. **Rattraper l'écart** : tout ce qui s'est passé entre l'heure de la copie et l'incident est perdu dans la base.
   - Lancer le rapprochement CinetPay, `daily_payment_check` : il signale les paiements encaissés chez CinetPay et inconnus de la base.
   - Ressaisir ces paiements comme encaissements manuels avec leur preuve.
   - Prévenir les clients concernés.
8. **Documents** : ils se restaurent fichier par fichier, sans écraser les fichiers présents. Pour chaque `documents/<stockage>/<chemin>.enc`, télécharger, déchiffrer (`apps.sauvegardes.chiffrement.decrypt_file`) et replacer au même chemin dans le stockage d'origine.

`restaurer_sauvegarde --remplacer` remplace le contenu d'une base existante, en une transaction et après avoir fait retaper son nom. C'est à réserver à une base de test ou de préproduction.

## Limites connues

- **Perte de données possible** : au plus une journée, puisqu'il y a une copie par nuit. Pour descendre à quelques minutes, il faudrait l'archivage continu du journal PostgreSQL (WAL, par exemple avec pgBackRest ou une base managée avec restauration à l'instant T). Cette option est à envisager quand le volume de paiements le justifiera.
- **Versions de PostgreSQL** : `pg_dump`, `pg_restore` et `psql` doivent être d'une version supérieure ou égale à celle du serveur. Si le client est plus récent que le serveur, les réglages inconnus du serveur sont retirés de l'en-tête du script de restauration ; aujourd'hui, seul `transaction_timeout` est concerné.
- **Documents supprimés** : les copies de documents ne sont jamais effacées. Un document supprimé du site reste donc dans les copies. C'est voulu, pour la durée de garde légale des factures.
