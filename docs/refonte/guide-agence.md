# Guide pour l'agence : photos et modèles 3D

## Ajouter des photos à un produit

Les photos peuvent arriver par deux chemins :

- **la fournisseuse**, depuis son espace (`/fournisseuse/`), quand elle crée ou modifie une fiche : 8 photos au maximum ;
- **l'agence**, depuis l'administration du site, sur n'importe quel produit.

### Depuis l'administration

1. Ouvrez l'administration avec votre compte d'équipe. La double authentification est demandée.
2. Allez dans **Catalogue → Produits**, puis ouvrez le produit.
3. Descendez jusqu'à la section **Photos**. Sur une ligne vide :
   - **Photo** : choisissez le fichier, en JPG, PNG ou WebP, de 5 Mo au maximum.
   - **Texte alternatif** : décrivez ce que montre la photo, en une phrase. Voir plus bas.
   - **Ordre** : 0 pour la photo de couverture, puis 1, 2, 3… La couverture apparaît sur la carte du catalogue et en premier sur la fiche.
4. Cliquez sur **Enregistrer**. L'aperçu apparaît dans la colonne « aperçu ».

Pour retirer une photo, cochez **Supprimer** sur sa ligne, puis enregistrez.

### Ce que le site fait tout seul

- Chaque photo est convertie en **WebP**, avec deux tailles :
  - 1200 px pour la fiche produit et l'agrandissement ;
  - une miniature de 600 px pour le catalogue, le panier et les commandes.

  Les pages restent ainsi légères en 3G.
- Une photo prise de travers au téléphone est remise droite.
- Les images illisibles ou démesurées (plus de 40 millions de pixels) sont refusées, avec un message.
- Sur la carte du catalogue, la 2e photo s'affiche au survol sur ordinateur, et en diaporama lent sur téléphone.
- Sur la fiche produit, les photos se feuillettent :
  - par vignettes ;
  - au doigt ;
  - aux flèches du clavier dans l'agrandissement.

### Bonnes photos : la règle d'or

Les cartes du catalogue sont **carrées**, et les bords d'une photo rectangulaire y sont rognés.

- **Photos réelles du produit**, prises par la fournisseuse, pas d'images de catalogue retouchées. C'est la promesse faite aux clients.
- **Format carré**, ou presque, d'au moins **1200 × 1200 px**. Le produit est centré, avec une marge autour.
- **Fond clair et uni**, lumière du jour, sans reflet.
- **3 à 6 photos** : face, dos ou profil, un détail (matière, étiquette, prise), le produit en main ou porté pour donner l'échelle, l'emballage.
- **Pas de texte, de prix, de logo ni de filigrane** sur la photo : ils sont illisibles en petit, et les prix changent.

### Le texte alternatif

Il est lu à voix haute aux personnes aveugles. Il s'affiche aussi quand la photo ne charge pas, ce qui arrive en connexion faible.

- Décrivez ce qu'on voit : « Casque moto intégral noir mat, vue de profil ».
- Ne commencez pas par « Photo de… ».
- Laissé vide, le site utilise le nom du produit. C'est acceptable pour la couverture, moins pour les photos de détail.

### Vérifier

Ouvrez la fiche du produit sur un téléphone. Contrôlez trois points :
- la couverture est la bonne ;
- le produit n'est pas coupé dans la carte carrée du catalogue ;
- les photos défilent dans le bon ordre.

## Modèles 3D

> **Pas encore disponible sur le site.** La vue 3D a été reportée lors de la refonte. Vous pouvez néanmoins préparer les fichiers dès maintenant, aux règles ci-dessous. Quand la fonction sera ajoutée, un champ « Modèle 3D (.glb) » apparaîtra sur la fiche produit, dans l'administration.

Le fonctionnement prévu, pour économiser le forfait des clients :
- la photo s'affiche d'abord ;
- le modèle ne se télécharge que si le client touche **« Voir en 3D »**, jamais automatiquement.

### Le fichier attendu

- Format **`.glb`**, un seul fichier.
- **Moins de 2 Mo.** Au-delà, le fichier sera refusé.
- Géométrie compressée, en **Draco** ou **Meshopt**.
- Textures en **WebP** ou **KTX2**, de 1024 px au plus.
- Produit **centré**, à la bonne échelle (en mètres), posé sur le sol.

### Obtenir un modèle

1. **Photogrammétrie au téléphone**, avec une application comme **Polycam** ou **Luma AI** :
   - tournez lentement autour du produit, posé sur une table dégagée, sous une lumière égale ;
   - faites 2 ou 3 tours à des hauteurs différentes ;
   - évitez les produits brillants ou transparents, qui se scannent mal.
2. **Exportez en GLB** depuis l'application.
3. **Optimisez** le fichier avec l'outil gratuit `gltf-transform`. Il faut Node.js installé sur l'ordinateur :

   ```
   npx @gltf-transform/cli optimize produit.glb produit-optimise.glb --compress draco --texture-compress webp --texture-size 1024
   ```

4. Vérifiez le poids, qui doit rester sous 2 Mo, et l'aspect, en ouvrant le fichier dans la visionneuse <https://gltf-viewer.donmccurdy.com/>.

Rangez les fichiers sous le nom de la **référence du produit**, par exemple `IF-U7ZNYN.glb`. Ils seront ainsi faciles à rattacher quand la fonction sera prête.
