# Diagnostic de la plateforme et plan du lot 1 (complément)

Comparaison du projet tel qu'il est aujourd'hui (branche `backend/paiements`, commit 18ae0ef)
avec le prompt maître « Plateforme de gestion d'achats internationaux Chine → Burkina Faso ».
Il complète `analyse-plateforme-v2.md` ; le lot 1 (paiement unique et factures) a déjà été
livré, ce document liste donc ce qui reste pour le conformer au prompt maître.

---

## 1. Architecture actuelle

| Couche | Technologie | Remarque |
|---|---|---|
| Serveur | Django 5.2, Python 3.13 | Réglages `config/reglages/{base,dev,prod}.py` |
| Interface | Gabarits Django + htmx + Alpine (version CSP) | CSS/JS compilés par esbuild (`interface/` → `static/*/dist`) |
| Base | PostgreSQL 16 (Docker) | Registre comptable protégé par un déclencheur SQL |
| Tâches | Celery + Redis | SMS, vérification des paiements (5 min), rapprochement nocturne, taux du marché |
| Paiement | CinetPay (Orange Money et Moov Money Burkina) | Prestataire simulé refusé en production |
| SMS | Orange SMS API | Passerelle « console » refusée en production |
| Admin | Admin Django + thème Jazzmin | Connexion par e-mail et mot de passe |
| API | Django REST Framework installé | Aucun point d'accès publié |
| PDF | fpdf2 (factures) | Police Inter embarquée |

## 2. Applications Django

| Dossier | Label | Rôle |
|---|---|---|
| `apps/comptes` | accounts | Utilisateurs (téléphone + code SMS pour les clients, e-mail pour l'équipe), 3 rôles |
| `apps/catalogue` | catalog | Produits, variantes, paliers de prix, photos, vitrine, accueil |
| `apps/commandes` | orders | Panier, commandes, statuts, factures, code de remise |
| `apps/paiements` | payments | Paiements, avoirs, registre comptable, remboursements, alertes |
| `apps/backoffice` | backoffice | Taux de change, fret, réglages de prix (versionnés), tableau de bord |
| `apps/gestionnaire` | manager | Espace de saisie des fiches produit (ancien espace « fournisseuse ») |
| `apps/notifications` | notifications | SMS (file Celery, journal) |
| `apps/journal` | audit | Journal d'audit des opérations sensibles |
| `apps/sourcing` | sourcing | Vide (héritage), à réutiliser ou supprimer au lot 2 |

## 3. Modèles et relations

- **User** (téléphone unique, e-mail unique pour l'équipe, `role` ∈ client / gestionnaire / admin)
  → **PhoneOTP**.
- **Category** ← **Product** (`supplier` → User, `reference`, poids, dimensions, `price_cny`,
  `price_xof`, `stock`, `pricing_breakdown`) ← **ProductImage**, **ProductVariant**,
  **ProductPriceTier**, **ProductStatusLog**.
- **ExchangeRate**, **FreightRate**, **PricingSettings** : réglages versionnés (date d'effet,
  jamais modifiés) ; **ExchangeRateQuote** : taux du marché relevés.
- **Order** (client, statut, montants figés, `pricing_snapshot`) ← **OrderItem** (copie du nom et
  du prix), **OrderStatusLog**, **HandoverCode** ; **Invoice** (1-1, figée) + **InvoiceCounter**.
- **Payment** (référence unique, prestataire, montant, statut, réponse brute) ;
  **LedgerEntry** et **Credit** en ajout seul ; **PaymentAlert** ; **ManualOperation**
  (remboursement ou encaissement manuel, double validation au-delà d'un seuil).
- **SmsLog**, **AuditLog**.

## 4. Fonctionnalités déjà développées

- Catalogue avec fiche produit, recherche, filtres, prix dégressifs et prix tout compris affiché.
- Connexion client par code SMS ; connexion de l'équipe par e-mail et mot de passe, blocage
  après plusieurs échecs (axes).
- Panier, validation de commande, **paiement unique** au prix figé, récapitulatif complet.
- Paiement CinetPay : notification signée (HMAC), **revérification serveur à serveur**, rejeu
  sans double crédit, écart de montant mis en anomalie, expiration, rapprochement nocturne.
  Le retour du navigateur ne valide jamais rien.
- Avoirs, remboursements totaux ou partiels (avoir ou Mobile Money hors plateforme, preuve
  exigée, double validation), registre comptable immuable.
- **Factures PDF** numérotées sans trou, figées, téléchargeables par le client seul.
- Suivi de commande en 6 étapes, SMS à chaque étape clé, code de remise à 6 chiffres.
- Admin : tableau de bord, journal d'audit, historique des réglages, contrôles au démarrage en
  production (clés, https, prestataires simulés interdits).
- 520 tests automatisés.

## 5. Fonctionnalités manquantes (par lot du prompt maître)

| Lot | Manque |
|---|---|
| 1 | Notification de l'entreprise au paiement ; 5 statuts (dédouanement, dédouanée, en attente de livraison, remboursée, produit indisponible) ; page « Mes factures » ; référence de l'opérateur sur la facture ; facture d'avoir en cas de remboursement (à décider) |
| 2 | Rôle fournisseur, espace fournisseur, missions d'achat, confirmations, preuves |
| 3 | Code SH, pays d'origine, date de dernière confirmation, historique des prix et des disponibilités |
| 4 | Barème douanier par code SH (aujourd'hui **un seul taux pour tous les produits**), assurance, transport intérieur chinois, manutention, transit, marge de change, méthodes de répartition |
| 5 | Devis à prix bloqué 24 h, fraîcheur 7 jours |
| 6 | Expéditions, colis, documents, frais réels, répartition |
| 7 | Fiche financière par commande, coûts réels contre prévisionnels, rapports |
| 8 | Notifications internes et par e-mail, litiges, confirmation de réception par le client |
| 9 | Points d'accès REST et documentation OpenAPI, sauvegardes et restauration testée, double authentification obligatoire en production |

## 6. Sécurité : points relevés

| Gravité | Point | Correction proposée |
|---|---|---|
| Élevée avant la mise en ligne | La double authentification de l'équipe est **désactivée par défaut** (`ADMIN_2FA=False`) | Contrôle au démarrage en production qui refuse `ADMIN_2FA=False` (lot 9, ou dès le lot 1 si tu le souhaites) |
| Élevée avant la mise en ligne | **Aucune sauvegarde** de la base ni des documents | Script `pg_dump` planifié, copie chiffrée hors du serveur, restauration testée (à avancer avant toute mise en production) — ✅ fait, voir [sauvegardes.md](sauvegardes.md) |
| Moyenne | Les factures et futures preuves sont des données personnelles : le stockage privé à URL signée est prévu en production, mais n'est pas encore utilisé pour les factures (générées à la demande, non stockées) | Rester sur la génération à la demande ; stockage privé pour les preuves (lots 2, 6, 8) |
| Faible | DRF est installé sans point d'accès | Rien à faire tant qu'aucune route n'est publiée ; permissions par rôle au lot 9 |

Rien d'exploitable n'a été trouvé dans le code actuel à cette relecture. Les audits précédents
(accès aux commandes d'autrui, paiement, webhooks, CSP) sont couverts par des tests.

## 7. Cohérence métier : écarts

1. **Taux de douane uniforme** (`PricingSettings.customs_rate`, 20 % pour tout produit) : contraire
   à la règle « ne jamais appliquer un taux uniforme ». Le prix affiché reste exact au sens des
   réglages, mais pas au sens de la réglementation. À remplacer au lot 4 par un barème par code SH
   validé par le transitaire.
2. **Disponibilité** : le champ `stock` n'a ni date de confirmation ni historique. Les commandes
   sont payées sans confirmation récente (règle des 7 jours au lot 5).
3. **Annulation d'une commande payée** : elle passe aujourd'hui à « Annulée » ; le prompt maître
   veut « En remboursement » puis « Remboursée ».
4. **Fournisseur** : `Product.supplier` désigne aujourd'hui un gestionnaire, pas le fournisseur
   chinois. Le lot 2 doit séparer les deux.
5. **Statuts** : 13 statuts normaux sur 16, 3 exceptionnels sur 5.

## 8. Modifications nécessaires

Voir le découpage par lot ci-dessus et le plan du lot 1 ci-dessous.

## 9. Migrations sans perte de données

- Migrations **additives uniquement** : nouveaux champs avec valeur par défaut ou vides, nouvelles
  tables. Aucune colonne supprimée tant que ses données ne sont pas reprises.
- Reprises de données dans des migrations `RunPython` **réversibles** (comme le passage au paiement
  unique : 5 anciens statuts convertis, historique compris).
- **Sauvegarde `pg_dump` avant chaque migration** sur un environnement qui contient des données
  réelles, puis restauration testée sur une copie.
- Les montants figés (commandes, factures, registre) ne sont jamais recalculés.
- Jamais de `flush`, de suppression de base ni de réinitialisation des migrations.

## 10. Ordre d'exécution proposé

1. **Lot 1, complément** (ce document) : petit, ferme le paiement et la facturation.
2. **Sauvegardes** (extrait du lot 9) avant toute mise en ligne. ✅ fait : `apps/sauvegardes`, voir [sauvegardes.md](sauvegardes.md).
3. Lot 3 (catalogue : code SH, disponibilités datées), prérequis des lots 4 et 5.
4. Lot 2 (fournisseur et missions d'achat).
5. Lot 4 (calcul du prix complet, barème douanier).
6. Lot 5 (devis bloqué 24 h, fraîcheur 7 jours).
7. Lot 6 (expéditions et transit).
8. Lot 7 (finances).
9. Lot 8 (notifications, litiges, réception).
10. Lot 9 (API REST, double authentification obligatoire, audit final).

Inverser les lots 2 et 3 est possible ; le lot 3 vient d'abord parce que le code SH et la date
de confirmation servent aux missions, au calcul douanier et aux devis.

---

# Plan détaillé du LOT 1 (complément) — ✅ fait

## Objectifs

Conformer le paiement unique et la facturation au prompt maître :
- les 16 statuts et les 5 états exceptionnels, avec transitions contrôlées ;
- la notification de l'entreprise à chaque paiement confirmé ;
- l'accès du client à toutes ses factures ;
- la référence de l'opérateur et le traitement des remboursements sur les documents.

## A. Statuts

Ajouts à `Order.Status` (valeurs de 20 caractères au plus) :

| Valeur | Libellé | Place |
|---|---|---|
| `in_customs` | En cours de dédouanement | après « Arrivée au Burkina Faso » |
| `cleared` | Dédouanée | après « En cours de dédouanement » |
| `awaiting_delivery` | En attente de livraison | prête au retrait ou à la livraison |
| `refunded` | Remboursée | état final d'un remboursement total |
| `unavailable` | Produit indisponible | déclarée pendant l'achat (le fournisseur la déclarera au lot 2) |

Cycle normal : … Expédiée → En transit → Arrivée au Burkina Faso → En cours de dédouanement →
Dédouanée → En attente de livraison → En cours de livraison (livraison à domicile) → Livrée →
Terminée.

Écarts :
- `purchase_pending` → `unavailable` → `refunding` ;
- `paid`, `purchase_pending` ou `unavailable` → `refunding` → `refunded` ;
- `delivered` → `disputed` → `refunding` ou `completed`.

« Payée » reste automatique (paiement vérifié), « Livrée » exige le code de remise. Aucune
reprise de données : les statuts existants gardent leur valeur.

Le **code de remise** part à « En attente de livraison » (la marchandise est dédouanée et prête),
et non plus à l'arrivée. La frise client garde 6 étapes ; dédouanement et attente s'affichent sur
l'étape « Arrivée ».

## B. Remboursements

- Annulation d'une commande payée : `refunding` puis, une fois l'avoir créé ou le remboursement
  Mobile Money prouvé, `refunded` (au lieu de « Annulée »).
- Remboursement partiel (article manquant) : le statut de la commande ne change pas ; le paiement
  passe à « Remboursé en partie » comme aujourd'hui.
- Option à valider : **facture d'avoir** PDF (numérotée `AV-2026-000001`), émise pour tout
  remboursement, total ou partiel. Une facture émise n'étant jamais modifiée, c'est la pratique
  comptable habituelle.

## C. Notification de l'entreprise

À chaque paiement confirmé (et à chaque anomalie de montant) :
- un **e-mail** aux membres de l'équipe qui ont le droit de voir les commandes et une adresse
  e-mail, envoyé par Celery après validation de la transaction ;
- un bloc « Commandes payées à traiter » en tête du tableau de bord de l'agence.

En production, `EMAIL_HOST` et les variables associées doivent être renseignés : un contrôle au
démarrage le signalera. Les notifications internes (cloche dans l'espace) viendront au lot 8.

## D. Factures

- Page client **« Mes factures »** (`/compte/factures/`) : numéro, commande, date, montant,
  téléchargement ; lien depuis le menu du compte.
- Section « Règlement » de la facture : ajout de la **référence de transaction de l'opérateur**
  (identifiant CinetPay et opérateur Orange Money ou Moov Money) en plus de notre référence.
- Facture d'avoir, si l'option B est validée.

## E. Prestataires de paiement

- Relire la documentation **actuelle** de CinetPay (initialisation, notification signée, vérification)
  et la comparer au code ; corriger tout écart.
- Pas d'intégration directe Orange Money ou Moov Money : elle exige un contrat marchand avec
  chaque opérateur. CinetPay couvre les deux au Burkina. Ajouter un autre agrégateur reste
  possible grâce à l'interface `providers.py`.
- Le prestataire simulé reste réservé au développement (déjà refusé en production).

## Fichiers concernés

| Fichier | Changement |
|---|---|
| `apps/commandes/models.py` | 5 statuts |
| `apps/commandes/services.py` | transitions, frise, déclenchement du code de remise |
| `apps/commandes/remise.py` | `HANDOVER_STATUSES` |
| `apps/commandes/factures.py` | référence de l'opérateur ; facture d'avoir (option) |
| `apps/commandes/views.py`, `urls.py` | page « Mes factures » |
| `apps/paiements/services.py`, `operations.py` | remboursement total → `refunding` puis `refunded` ; avoir |
| `apps/notifications/services.py`, `tasks.py` | e-mail à l'équipe au paiement ; textes SMS des nouveaux statuts |
| `apps/paiements/checks.py` | contrôle de la configuration e-mail en production |
| `apps/backoffice/tableau_de_bord.py`, gabarit | bloc « Commandes payées à traiter » |
| `apps/catalogue/templatetags/store.py` | icônes des nouveaux statuts |
| `templates/commandes/factures.html` (nouveau), `order_detail.html`, menu du compte | interface |
| Migrations | `orders` (choix de statuts, modèle d'avoir si retenu), `payments` si besoin |

## Tests prévus

- Unitaires : chaque transition permise et interdite, dont Payée → Terminée refusée ; code de
  remise envoyé à « En attente de livraison » seulement ; numérotation des avoirs.
- Intégration : paiement confirmé → facture → e-mail à l'équipe (une seule fois, même en cas de
  notifications rejouées) ; remboursement total → « Remboursée » + avoir ; partiel → statut inchangé.
- Permissions : « Mes factures » ne liste que les factures du client ; un autre client reçoit 404 ;
  un gestionnaire sans droit sur les commandes ne reçoit pas l'e-mail.
- Vérifications : suite complète, ruff, bandit, `makemigrations --check`, `manage.py check`,
  captures d'écran ordinateur et mobile.

## Test manuel

1. Passer une commande et la payer avec le prestataire simulé : la facture apparaît dans
   « Mes factures » et un e-mail s'affiche dans la console du serveur.
2. Dans l'admin, faire avancer la commande jusqu'à « En attente de livraison » : le SMS avec le
   code part ; le saisir dans « Remettre au client ».
3. Annuler et rembourser une autre commande payée : elle passe à « Remboursée » (et l'avoir est
   émis si l'option est retenue).

## Réalisé

Livré tel que prévu (A à D), avec les choix recommandés : facture d'avoir à chaque remboursement,
e-mail à l'équipe, code de remise à « En attente de livraison ». Les commandes « Arrivée » de la
base existante sont passées « En attente de livraison » (leur code reste valable), avec une
ligne d'historique.

Point E : la documentation de CinetPay (docs.cinetpay.com) était injoignable lors de la relecture.
L'extrait indexé confirme l'en-tête `x-token` et le début de l'ordre des champs HMAC, identique au
code ; la fin de la liste reste à valider lors du premier essai en environnement de test CinetPay.
