# Plateforme Chine → Burkina : analyse de l'existant et plan de développement

Ce document répond au § 14 du nouveau cahier des charges : il fait l'état des lieux du projet,
compare l'existant aux exigences, puis propose l'architecture, les modèles de données, les règles
de gestion, les dépendances externes et un découpage en lots.

État du code au 25/12/2026 (branche `backend/paiements`, 501 tests verts).

## Décisions (25/12/2026)

| Sujet | Décision |
|---|---|
| Paiement | **Paiement unique** : 100 % à la commande, au prix figé ; fin de l'acompte et du solde. |
| Rôles | **4 rôles** : client, fournisseur chinois (espace dédié en anglais et chinois), entreprise (le gestionnaire actuel), administrateur. |
| Parcours | **Paiement direct** si la disponibilité du produit a été confirmée récemment ; sinon demande de confirmation, puis devis à prix bloqué 24 h. |
| Front | **Django + htmx conservés** ; API REST documentée ajoutée là où elle sert. |

---

## 1. Ce qui existe déjà

| Domaine | Déjà en place | Où |
|---|---|---|
| Socle | Django 5.2, PostgreSQL, Celery + Redis, gabarits Django + htmx (front refait), administration Jazzmin | `config/`, `templates/` |
| Comptes et rôles | 3 rôles : client (connexion par code SMS, sans mot de passe), gestionnaire, administrateur ; accès découlant du rôle ; blocage après 5 échecs ; sessions de l'équipe limitées à 4 h ; double authentification disponible (`ADMIN_2FA`) | `apps/comptes` |
| Catalogue | Fiches avec statut (proposée, en révision, prix calculé, publiée, suspendue, refusée), photos converties en WebP, variantes, prix par paliers, historique des statuts, motif obligatoire en cas de refus | `apps/catalogue` |
| Saisie des fiches | Espace gestionnaire : saisie à l'écran ou import Excel, photos, stock, signalement de rupture ; l'administrateur vérifie, fixe le prix et publie | `apps/gestionnaire` |
| Calcul du prix | Moteur côté serveur, en `Decimal` : `[P(CNY) × (1 + c) × T × (1 + t) + F] × (1 + d) × (1 + m)`, arrondi au multiple supérieur ; fret aérien (poids réel ou volumétrique) et maritime (volume) | `apps/catalogue/pricing.py` |
| Paramètres | Taux de change, tarifs de fret et paramètres de prix **versionnés** (historique, date, auteur, motif) ; taux du marché relevé chaque matin (BCE, via Frankfurter), appliqué par l'administrateur ; alerte si les prix s'écartent du marché | `apps/backoffice` |
| Commandes | Panier, commande, montants et réglages de prix figés dans la commande (`pricing_snapshot`), montants verrouillés dès qu'un paiement est lancé, historique des statuts, remise au client par code SMS | `apps/commandes` |
| Paiements | Agrégateur CinetPay (Orange Money, Moov Money…), notification signée et vérifiée, un paiement n'est réussi qu'après confirmation du prestataire, registre comptable non modifiable, rapprochement chaque nuit, alertes, remboursements, avoirs, encaissements manuels tracés | `apps/paiements` |
| Notifications | SMS au client aux étapes clés (passerelle Orange, journal des envois) | `apps/notifications` |
| Traçabilité | Journal d'audit (connexions, droits, verrouillages, opérations financières), journal des statuts | `apps/journal` |
| Sécurité | CSP stricte, en-têtes, pages privées sans cache, garde-fous de production (vérifiés au démarrage) | `config/securite.py`, `apps/paiements/checks.py` |

`apps/sourcing` est une application vide, créée au démarrage du projet : elle peut accueillir les
missions d'achat.

---

## 2. Écarts avec le cahier des charges

Légende : ✅ couvert · 🟡 partiel · ❌ absent.

### 2.1 Points structurants (décision nécessaire avant de coder)

| Exigence | Aujourd'hui | Écart |
|---|---|---|
| **Paiement unique** (§ 5) | Acompte à la commande (50 % par défaut) puis solde à l'arrivée au Burkina | ❌ Le parcours, les statuts et les paiements reposent sur deux versements. Le réglage `deposit_rate = 1` donne déjà un paiement à 100 %, mais les statuts « solde demandé / solde payé » restent à retirer. |
| **Fournisseur chinois, rôle distinct** (§ 2.A) | Fusionné dans « gestionnaire » (décision du 23/12) | ❌ Le cahier sépare fournisseur (approvisionnement, missions) et entreprise (catalogue, prix, commandes). |
| **Missions d'achat** (§ 7 et dernier §) | La commande passe au statut « Transmise à la fournisseuse », sans objet dédié | ❌ Ni mission, ni lignes, ni confirmation, ni preuve d'achat. |
| **Confirmation de disponibilité avant paiement et prix bloqué** (§ 7, étapes 5-6) | Le client paie directement un produit publié | ❌ Pas de devis à durée de validité. |
| **Expéditions et transit** (§ 8) | Statut « Expédiée » seulement | ❌ Ni expédition, ni colis, ni groupage, ni transporteur, ni documents, ni frais réels. |
| **Front React + Vite** (§ 13) | Gabarits Django + htmx | Le cahier dit de garder React *si le projet l'utilise déjà* ; ce n'est pas le cas. Recommandation : garder Django + htmx (refonte récente, 500 tests) et n'exposer une API REST que là où elle sert. |

### 2.2 Autres écarts

| § | Exigence | État | Commentaire |
|---|---|---|---|
| 3 | Taux CNY/XOF versionné, manuel + automatique, historique | ✅ | — |
| 3 | Marge de sécurité de change | 🟡 | `c` (commission fournisseur) et `t` (frais de transfert) existent ; pas de marge de change explicite. |
| 3 | Taux figé par commande | ✅ | `pricing_snapshot`. |
| 4 | Les 12 composantes du prix | 🟡 | Manquent : transport intérieur en Chine, assurance, manutention et transit, livraison locale incluse, marge de change. |
| 4 | Méthodes de fret : poids réel, volumétrique, volume, catégorie, tarif négocié | 🟡 | Les trois premières existent ; manquent le tarif par catégorie et le tarif négocié par transporteur. |
| 4 | Droits et taxes selon le code tarifaire (SH / TEC UEMOA), et non un pourcentage unique | ❌ | Aujourd'hui un taux `d` unique. |
| 4 | Validation humaine des coûts douaniers incertains | ❌ | — |
| 4 | Répartition des frais d'une expédition groupée | ❌ | Dépend du module Expéditions. |
| 5 | Récapitulatif, référence de transaction, confirmation, échecs, remboursements | ✅ | — |
| 5 | Facture | ❌ | Pas de facture PDF. |
| 6 | Référence unique, origine, code SH, date de confirmation de disponibilité | 🟡 | Ni référence produit lisible, ni code SH, ni date de confirmation. |
| 6 | Statuts brouillon / publié / indisponible / archivé | 🟡 | Statuts proches (proposée… suspendue) ; ni « archivé » ni « indisponible ». |
| 6 | Historique des prix | 🟡 | Les paramètres sont versionnés ; le prix de chaque fiche n'a pas d'historique propre. |
| 7 | 16 statuts de commande | 🟡 | 9 statuts ; manquent : brouillon, en attente de confirmation, achat confirmé, en préparation, en transit, en cours de livraison, terminée, en litige, en remboursement. |
| 7 | Confirmation de réception par le client | 🟡 | Le client donne son code au livreur (preuve de remise) ; pas de bouton « J'ai reçu ». |
| 9 | Notifications fournisseur et entreprise | ❌ | Seul le client reçoit des SMS. |
| 10 | Fiche financière par commande, coûts prévus et coûts réels, dépenses, marges, rapports | 🟡 | Registre des encaissements et tableau de bord ; ni dépenses, ni coûts réels, ni marge réelle. |
| 11 | Authentification sécurisée | 🟡 | Double authentification désactivée à votre demande ; à réactiver avant la production. |
| 11 | Sauvegardes | ❌ | Pas de sauvegarde automatique de la base ni des photos. |
| 12 | « Prix final – transport et taxes inclus » seulement si tout est validé | ❌ | Mention affichée sans condition. |
| 13 | API REST documentée | ❌ | DRF est installé mais aucune route n'est exposée. |
| — | Signaler un problème (litige) | ❌ | Lien « Réclamation » sans page. |

---

## 3. Architecture proposée

On garde le monolithe Django modulaire (une application par domaine), le rendu serveur avec htmx et
tous les calculs côté serveur. Les applications existantes s'étendent ; deux nouvelles apparaissent.

| Application | Rôle | Nouveau ? |
|---|---|---|
| `comptes` | 4 rôles : client, fournisseur, entreprise (gestionnaire), administrateur | étendu |
| `catalogue` | fiches, références, code SH, disponibilité, historique des prix | étendu |
| `backoffice` | taux, fret, paramètres, **règles douanières**, transporteurs | étendu |
| `commandes` | devis bloqué, commande, 16 statuts, litiges, factures | étendu |
| `sourcing` → *achats* | missions d'achat, lignes, confirmations, preuves | **nouveau contenu** |
| `expeditions` | expéditions, colis, étapes, documents, incidents, frais réels et répartition | **nouvelle** |
| `finances` | fiche financière par commande, dépenses, coûts prévus et réels, rapports | **nouvelle** (s'appuie sur le registre de `paiements`) |
| `fournisseur` | espace du partenaire chinois (missions, expéditions), en anglais et chinois | **nouvelle** (interface) |
| `gestionnaire` | espace de l'entreprise (catalogue, commandes, achats, transit) | étendu |
| `paiements`, `notifications`, `journal` | inchangés sur le fond ; notifications étendues aux trois acteurs | étendu |

### Qui voit quoi

| | Client | Fournisseur | Entreprise | Administrateur |
|---|---|---|---|---|
| Catalogue public, panier, commande, paiement | ✔ | | | |
| Ses missions d'achat (lignes, quantités, prix d'achat CNY) | | ✔ | ✔ | ✔ |
| Prix de vente, clients, paiements | | ✘ | ✔ (sans régulariser) | ✔ |
| Publier, fixer les prix de vente | | ✘ | ✔ | ✔ |
| Expéditions : saisie des colis et du suivi côté Chine | | ✔ (les siennes) | ✔ | ✔ |
| Transit, douane, réception, livraison | | | ✔ | ✔ |
| Remboursements, opérations manuelles, paramètres, utilisateurs, journal | | | | ✔ |

---

## 4. Modèles de données (nouveaux ou modifiés)

```
Product (+ sku unique, origin, hs_code, customs_status, availability_confirmed_at, archived)
ProductPriceHistory (product, price_xof, cost_xof, breakdown, cause, created_at)

CustomsRule (hs_prefix, duty_rate, vat_rate, other_taxes, version…)       versionné
Carrier (nom, mode) · CarrierRate (carrier, méthode : kg / volumétrique / m³ / catégorie, tarif)
PricingSettings (+ exchange_safety, insurance_rate, china_transport, handling_fee, local_delivery)

Quote (client, lignes, total figé, valid_until, status)                   prix bloqué
Order (+ quote, statuts étendus, paiement unique, received_at, closed_at)
Dispute (order, motif, pièces, statut, résolution)
Invoice (order, numéro séquentiel, PDF, émise le)

PurchaseMission (number, supplier, status, instructions, created_by)
PurchaseMissionLine (mission, order_item, sku, désignation, qty, price_cny, status,
                     confirmed_qty, proof)
Order 1 ── n PurchaseMission 1 ── n PurchaseMissionLine ── 1 OrderItem

Shipment (carrier, mode, tracking, etd, eta, status, frais réels)
Parcel (shipment, poids, dimensions, lignes de mission contenues)
ShipmentEvent (shipment, étape, date, note) · ShipmentDocument · Incident
CostAllocation (shipment, order, règle, montant)                          traçable

Expense (order ?, shipment ?, catégorie, montant, pièce, saisi_par)       coûts réels
```

---

## 5. Règles de gestion clés

1. **Un seul paiement** : la commande est payée en une fois, au montant figé du devis. Aucun
   complément n'est demandé, sauf cas exceptionnel prévu dans les conditions de vente.
2. **Prix bloqué** : un devis vaut pour une durée réglable (24 h par défaut ?). Passé ce délai, le
   prix est recalculé avant paiement.
3. **Taux figé** : chaque commande garde ses paramètres de prix ; une commande payée n'est jamais
   recalculée.
4. **Douane** : les droits sont calculés à partir du code SH du produit (règle versionnée). Sans code
   ou sans règle, le produit est marqué « douane à valider » et ne peut pas être publié avec la
   mention « transport et taxes inclus ».
5. **Fournisseur** : il ne voit que les missions qui lui sont attribuées, jamais les prix de vente,
   les clients ou les paiements, et ne peut modifier aucune commande.
6. **Répartition du groupage** : les frais réels d'une expédition sont répartis entre les commandes
   selon une règle choisie (poids taxable, volume ou valeur), enregistrée avec le résultat.
7. **Coûts prévus et réels** : chaque commande garde le coût prévu (devis) et cumule les coûts réels
   (dépenses, répartitions) ; l'écart reste à la charge de l'entreprise.
8. **Traçabilité** : chaque changement de statut, de prix ou de montant est journalisé avec son
   auteur.

---

## 6. Dépendances externes

| Besoin | Solution | État |
|---|---|---|
| Paiement Orange Money, Moov Money | CinetPay (agrégateur) | intégré, clés de production à fournir |
| Taux CNY/XOF | BCE via Frankfurter (XOF fixé à l'euro) | intégré |
| SMS | Orange SMS API | intégré, identifiants à fournir |
| Tarif douanier (TEC UEMOA) | pas d'API publique fiable : table saisie et versionnée | à faire |
| Factures PDF | WeasyPrint ou ReportLab (bibliothèque locale) | à choisir |
| E-mail (fournisseur, entreprise) | SMTP ou service transactionnel | à choisir |
| Sauvegardes | `pg_dump` planifié et copie du stockage des photos | à faire |

Aucune intégration ne sera présentée comme fonctionnelle sans test réel avec le prestataire.

---

## 7. Découpage en lots

| Lot | Contenu | Dépend de |
|---|---|---|
| 1 ✅ | Paiement unique : retrait acompte/solde, nouveaux statuts, récapitulatif, facture PDF (fait) | décision paiement |
| 2 | Rôle fournisseur + missions d'achat (création par l'entreprise, confirmation, preuve, indisponibilité) | décision rôles |
| 3 | Catalogue : référence, code SH, disponibilité, statuts archivé / indisponible, historique des prix | — |
| 4 | Calcul du prix : composantes manquantes, règles douanières par code SH, validation humaine, mention « transport et taxes inclus » conditionnelle | lot 3 |
| 5 | Devis à prix bloqué et confirmation de disponibilité | lots 1, 2 |
| 6 | Expéditions : colis, groupage, étapes, documents, incidents, répartition des frais | lot 2 |
| 7 | Finances : dépenses, coûts réels, fiche par commande, rapports | lots 1, 6 |
| 8 | Notifications des trois acteurs (SMS, e-mail, dans l'espace), litiges, confirmation de réception | lots 2, 6 |
| 9 | API REST documentée, sauvegardes, double authentification en production | — |

Chaque lot : une branche ou une série de commits, des tests (calculs monétaires, taux, commandes,
paiements, permissions), puis un compte rendu.
