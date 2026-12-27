"""Espace fournisseur (/fournisseur/). Lot 1 : accueil et accès ; propositions de produits,
confirmations de disponibilité, missions et colis arrivent aux lots 2, 5 et 6.

Le fournisseur ne voit ni les clients, ni les prix de vente, ni les marges (RG-ACC-02)."""

from django.shortcuts import render

from apps.comptes.acces import supplier_required


@supplier_required
def home(request):
    return render(request, "fournisseur/accueil.html")
