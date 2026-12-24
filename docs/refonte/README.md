# Refonte visuelle : livrables

Ce document couvre la branche `front/refonte`, sans le §4 (modèles 3D), écarté pour l'instant.

- **Avant** : commit `06e2079`, dernier état avant la refonte.
- **Après** : `front/refonte`.

Les deux versions ont été mesurées sur la même base de démonstration, aux mêmes réglages.

## 1. Captures avant / après

Formats de capture :
- ordinateur : fenêtre de 1366 × 900 ;
- mobile : 390 × 844 (taille d'un téléphone courant), en tactile.

Toutes les captures sont en thème clair. Les produits de démonstration n'ont pas encore de photos : les cartes affichent « Photo à venir ».

| Page | Ordinateur avant | Ordinateur après | Mobile avant | Mobile après |
|---|---|---|---|---|
| Accueil | ![](captures/accueil-ordinateur-avant.webp) | ![](captures/accueil-ordinateur-apres.webp) | ![](captures/accueil-mobile-avant.webp) | ![](captures/accueil-mobile-apres.webp) |
| Catalogue | ![](captures/catalogue-ordinateur-avant.webp) | ![](captures/catalogue-ordinateur-apres.webp) | ![](captures/catalogue-mobile-avant.webp) | ![](captures/catalogue-mobile-apres.webp) |
| Fiche produit | ![](captures/fiche-produit-ordinateur-avant.webp) | ![](captures/fiche-produit-ordinateur-apres.webp) | ![](captures/fiche-produit-mobile-avant.webp) | ![](captures/fiche-produit-mobile-apres.webp) |
| Panier | ![](captures/panier-ordinateur-avant.webp) | ![](captures/panier-ordinateur-apres.webp) | ![](captures/panier-mobile-avant.webp) | ![](captures/panier-mobile-apres.webp) |
| Suivi de commande | ![](captures/suivi-commande-ordinateur-avant.webp) | ![](captures/suivi-commande-ordinateur-apres.webp) | ![](captures/suivi-commande-mobile-avant.webp) | ![](captures/suivi-commande-mobile-apres.webp) |
| Espace fournisseuse | ![](captures/espace-fournisseuse-ordinateur-avant.webp) | ![](captures/espace-fournisseuse-ordinateur-apres.webp) | ![](captures/espace-fournisseuse-mobile-avant.webp) | ![](captures/espace-fournisseuse-mobile-apres.webp) |

Le mode sombre est nouveau. Il suit le réglage du téléphone et se change avec le bouton « Thème » :

| Accueil, mobile sombre | Suivi de commande, mobile sombre |
|---|---|
| ![](captures/accueil-mobile-sombre.webp) | ![](captures/suivi-commande-mobile-sombre.webp) |

Avant la refonte, l'accueil et l'espace fournisseuse débordaient en largeur sur mobile : la page faisait 417 px et 395 px de large pour un écran de 390 px. Après la refonte, aucune page ne déborde.

## 2. Scores Lighthouse

Réglages de la mesure :
- Lighthouse 12, Chrome headless ;
- profil mobile par défaut : téléphone milieu de gamme, réseau « Slow 4G » simulé ;
- profil ordinateur : préréglage `desktop`.

Chaque cellule donne quatre scores, dans cet ordre : **performance / accessibilité / bonnes pratiques / SEO**.

### Mobile (Slow 4G)

| Page | Avant | Après | LCP avant → après | CLS après |
|---|---|---|---|---|
| Accueil | 97 / 85 / 96 / 100 | **92 / 100 / 82 / 100** | 2,3 s → 3,2 s | 0,003 |
| Catalogue | 98 / 85 / 96 / 100 | **96 / 100 / 82 / 100** | 2,1 s → 2,7 s | 0,005 |
| Fiche produit | 98 / 86 / 96 / 100 | **95 / 100 / 82 / 100** | 2,2 s → 2,9 s | 0,002 |
| Panier | 100 / 85 / 96 / 63 | **96 / 100 / 82 / 63** | 1,6 s → 2,7 s | 0,005 |

### Ordinateur

| Page | Avant | Après |
|---|---|---|
| Accueil | 100 / 95 / 96 / 100 | **100 / 100 / 81 / 100** |
| Catalogue | 100 / 95 / 96 / 100 | **100 / 100 / 81 / 100** |
| Fiche produit | 100 / 95 / 96 / 100 | **100 / 100 / 81 / 100** |
| Panier | 100 / 95 / 96 / 63 | **100 / 100 / 81 / 63** |

Le cahier fixait deux objectifs en mobile : au moins 90 en performance et au moins 95 en accessibilité. Ils sont atteints sur toutes les pages mesurées.

Comment lire ces chiffres :

- **Accessibilité à 100** sur toutes les pages. Un audit axe-core (WCAG 2.2 AA) ne relève aucune violation, en clair et en sombre, sur ordinateur et sur mobile, y compris :
  - les pages connectées ;
  - l'espace fournisseuse ;
  - le panier latéral et le tiroir des filtres ouverts.
- **Performance un peu plus basse en mobile.** La refonte ajoute Alpine.js (24 Ko gzip) et des styles. Le LCP mobile gagne 0,5 à 1 s en Slow 4G simulé. Deux raisons à cela :
  - **mesure sans compression** : le serveur de développement envoie les fichiers non compressés, alors qu'en production ils doivent l'être (gzip ou brotli sur le serveur web) ;
  - **pas de photos** : les pages de démonstration n'en ont pas, donc le LCP est un titre, et son heure d'affichage dépend surtout des CSS et polices bloquantes.

  Un mode léger coupe animations, diaporamas et flous pour les connexions 2G / 3G, l'économie de données et les téléphones à 2 Go de mémoire.
- **Bonnes pratiques à 81 / 82**, contre 96 avant. Le seul point relevé est l'avertissement « API dépréciée » (FencedFrame). Il vient de la version CSP d'Alpine.js, qui passe en revue tous les objets du navigateur au démarrage. Il n'y a aucun risque de sécurité ni d'erreur. Le contournement serait de modifier la bibliothèque, ce qui n'a pas été fait. L'ancienne version perdait aussi des points, pour un `favicon.ico` manquant ; c'est corrigé.
- **SEO à 63 sur le panier, avant comme après.** C'est voulu : le panier est une page privée, marquée `noindex`.

Deux défauts trouvés pendant ces mesures ont été corrigés avant de les relever :
- **accueil** : Chrome n'enregistrait plus le LCP, à cause d'un défilement doux combiné à l'aimantation du carrousel ;
- **catalogue mobile** : la mise en page sautait (CLS de 0,70), parce que le tiroir de filtres ne prenait sa forme qu'après le chargement du JavaScript.

### Poids des pages (transfert, gzip)

| Page | Avant | Après |
|---|---|---|
| Accueil | 111 Ko | 145 Ko |
| Catalogue | 109 Ko | 136 Ko |
| Fiche produit | 115 Ko | 142 Ko |
| Panier | 113 Ko | 138 Ko |

Ces totaux incluent les trois fichiers de la police Inter (71 Ko), identiques avant et après. Hors polices et icônes, le JavaScript et le CSS d'une page restent sous le budget de 100 Ko gzip, vérifié par un test automatique (`apps/catalogue/tests/test_performance.py`).

## 3. Librairies ajoutées

| Librairie | Version | Rôle | Poids envoyé au navigateur |
|---|---|---|---|
| `@alpinejs/csp` | 3.17.6 | Interactions : carrousels, tiroirs, panier latéral, thème | **23,9 Ko gzip** (72,7 Ko brut), inclus dans `site.js` |
| `esbuild` | 0.28.2 | Compilation des JS et CSS (outil de développement) | 0 Ko, jamais envoyé |

Aucune autre librairie n'a été ajoutée. Déjà présents avant la refonte, et conservés :
- htmx 2.0.4 : 16,3 Ko gzip ;
- le sprite d'icônes Font Awesome Free : 8,8 Ko gzip, avec les 54 icônes utilisées seulement ;
- la police Inter, hébergée par le site.

Poids des fichiers compilés, en gzip :

| Fichier | gzip | Pages |
|---|---|---|
| `theme.js` | 0,4 Ko | toutes (dans `<head>`) |
| `site.js` (Alpine + code commun) | 26,8 Ko | toutes |
| `site.css` | 6,2 Ko | toutes |
| `accueil.js` / `accueil.css` | 1,4 / 2,6 Ko | accueil |
| `catalogue.js` / `catalogue.css` | 1,0 / 1,8 Ko | catalogue |
| `produit.js` / `produit.css` | 1,0 / 1,8 Ko | fiche produit |
| `commande.js` / `commande.css` | 0,5 / 1,5 Ko | panier, commande |
| `compte.js` / `compte.css` | 0,6 / 0,7 Ko | connexion, code SMS |
| `fournisseuse.css` | 2,3 Ko | espace fournisseuse |

## 4. Guide pour l'agence

Voir [guide-agence.md](guide-agence.md) : comment ajouter des photos à un produit, et quoi préparer pour un futur modèle 3D.
