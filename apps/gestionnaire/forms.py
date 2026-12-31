"""Formulaires de l'espace gestionnaire.

Le gestionnaire ne voit jamais les prix de vente ni les clients : seuls les champs
de sa saisie (nom d'origine, prix d'achat en CNY, données physiques, stock) sont exposés.
"""

from django import forms
from django.forms import inlineformset_factory
from django.utils.translation import gettext_lazy

from apps.catalogue.models import Product, ProductVariant

MAX_PHOTOS = 8


class ProductForm(forms.ModelForm):
    class Meta:
        model = Product
        fields = [
            "name_original",
            "description_original",
            "price_cny",
            "weight_kg",
            "length_cm",
            "width_cm",
            "height_cm",
            "min_order_qty",
            "stock",
        ]
        labels = {
            "name_original": "Nom du produit (tel que chez le fournisseur)",
            "description_original": "Description",
            "price_cny": "Prix d'achat (CNY)",
            "weight_kg": "Poids d'une unité (kg)",
            "length_cm": "Longueur (cm)",
            "width_cm": "Largeur (cm)",
            "height_cm": "Hauteur (cm)",
            "min_order_qty": "Commande minimum (pièces)",
            "stock": "Stock disponible (pièces)",
        }
        widgets = {"description_original": forms.Textarea(attrs={"rows": 5})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("length_cm", "width_cm", "height_cm"):
            self.fields[name].required = True
        self.fields["min_order_qty"].min_value = 1
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "field")


class StockForm(forms.ModelForm):
    class Meta:
        model = Product
        fields = ["stock"]
        labels = {"stock": "Stock"}


VariantFormSet = inlineformset_factory(
    Product,
    ProductVariant,
    fields=["label_original", "price_cny", "stock"],
    labels={
        "label_original": "Option (couleur, taille…)",
        "price_cny": "Prix propre en CNY (facultatif)",
        "stock": "Stock",
    },
    extra=3,
    can_delete=True,
    max_num=30,
)


class ImportForm(forms.Form):
    file = forms.FileField(label=gettext_lazy("Fichier Excel (.xlsx)"))

    def clean_file(self):
        f = self.cleaned_data["file"]
        if not f.name.lower().endswith(".xlsx"):
            raise forms.ValidationError(gettext_lazy("Envoyez un fichier .xlsx."))
        if f.size > 5 * 1024 * 1024:
            raise forms.ValidationError(gettext_lazy("Fichier trop lourd (5 Mo au maximum)."))
        return f
