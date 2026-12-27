"""Formulaires de l'espace fournisseur : ni client, ni prix de vente, ni marge (RG-ACC-02)."""

from django import forms
from django.forms import inlineformset_factory

from .models import ProductProposal, ProposalVariant

MAX_PHOTOS = 8


class ProposalForm(forms.ModelForm):
    class Meta:
        model = ProductProposal
        fields = [
            "name",
            "description",
            "price_cny",
            "weight_kg",
            "length_cm",
            "width_cm",
            "height_cm",
            "min_order_qty",
            "stock",
        ]
        labels = {
            "name": "Nom du produit",
            "description": "Description",
            "price_cny": "Prix d'achat (CNY)",
            "weight_kg": "Poids d'une unité (kg)",
            "length_cm": "Longueur (cm)",
            "width_cm": "Largeur (cm)",
            "height_cm": "Hauteur (cm)",
            "min_order_qty": "Commande minimum (pièces)",
            "stock": "Stock disponible (pièces)",
        }
        widgets = {"description": forms.Textarea(attrs={"rows": 5})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "field")


VariantFormSet = inlineformset_factory(
    ProductProposal,
    ProposalVariant,
    fields=["label", "price_cny", "weight_kg", "stock"],
    labels={
        "label": "Option (couleur, taille…)",
        "price_cny": "Prix propre en CNY (facultatif)",
        "weight_kg": "Poids propre en kg (facultatif)",
        "stock": "Stock",
    },
    extra=3,
    can_delete=True,
    max_num=30,
)


class ConfirmationForm(forms.Form):
    """Réponse du fournisseur : disponible (stock, prix d'achat actuel) ou rupture."""

    available = forms.TypedChoiceField(
        label="Disponibilité",
        choices=[("1", "Disponible"), ("0", "En rupture")],
        coerce=lambda v: v == "1",
        widget=forms.RadioSelect,
    )
    stock = forms.IntegerField(label="Stock disponible (pièces)", min_value=0, required=False)
    price_cny = forms.DecimalField(
        label="Prix d'achat actuel (CNY)",
        min_value=0,
        max_digits=10,
        decimal_places=2,
        required=False,
        help_text="Laissez vide si le prix n'a pas changé.",
    )
    note = forms.CharField(label="Remarque", max_length=255, required=False)

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("available") and cleaned.get("stock") is None:
            self.add_error("stock", "Indiquez le stock disponible.")
        return cleaned
