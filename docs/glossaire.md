# Glossaire ImportFaso

Un mot = une seule chose, partout : pages du site, SMS, factures, admin de l’agence.
Avant d’écrire un texte visible, vérifier ce glossaire.

| Terme | Sens | À ne pas utiliser pour ça |
|---|---|---|
| **Acompte** | Première partie du prix, payée à la commande par Mobile Money. Son taux est fixé par l’agence (réglages de prix). | « avance », « dépôt », « arrhes » |
| **Solde** | Reste à payer, demandé quand la commande arrive à Ouagadougou. | « reliquat », « complément » |
| **Remise** | Moment où le client reçoit sa commande (au retrait à l’agence ou à la livraison), confirmé par le **code de remise**. | une baisse de prix (dire **réduction**) |
| **Code de remise** | Code à 6 chiffres envoyé par SMS une fois le solde payé ; le client le donne à l’agence ou au livreur. | « code de retrait » dans un texte nouveau |
| **Réduction** | Baisse du prix unitaire à partir d’une quantité (palier). | « remise », « rabais » |
| **Palier / prix dégressif** | Prix unitaire qui baisse par quantité ; « Prix revendeurs » = au moins un palier dès 10 pièces. | |
| **Lot** | Envoi groupé de Chine vers le Burkina (aérien ou maritime), avec une date de clôture. | « conteneur » (sauf maritime), « colis » |
| **Commande groupée** | Bon d’achat envoyé à la fournisseuse, qui regroupe les lignes de plusieurs commandes clients payées. | « commande fournisseur » côté client |
| **Retrait à l’agence** | Mode de remise où le client vient chercher sa commande à Ouagadougou. | « enlèvement », « pick-up » |
| **Livraison à domicile** | Mode de remise où un livreur apporte la commande, contre le code de remise. | |
| **Avoir** | Montant que le client peut utiliser sur une prochaine commande (après rupture ou réclamation). | « crédit », « bon » |
| **Prix tout compris** | Prix affiché en FCFA qui inclut achat, transport, douane, taxes et transitaire. | « prix TTC » |

## Écriture

- Montants : toujours via `|fcfa` (« 11 350 FCFA », espaces insécables) ; dans les SMS, `fcfa_sms`.
- Typographie : espace insécable avant `: ; ? !`, guillemets « … », apostrophe ’, intervalles avec – (15–23 jours).
  Exception : les SMS gardent l’apostrophe droite (alphabet GSM 7 bits, sinon le SMS coûte double).
- Accords : « 0 produit », « 1 produit », « 2 produits » (filtre `|pluriel`).
- Espace fournisseuse : anglais + chinois simplifié.
