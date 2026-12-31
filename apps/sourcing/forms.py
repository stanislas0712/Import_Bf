"""Formulaires de l'espace fournisseur : ni client, ni prix de vente, ni marge (RG-ACC-02)."""

from django import forms
from django.forms import inlineformset_factory
from django.utils.translation import gettext_lazy as _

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
            "name": _("Nom du produit"),
            "description": _("Description"),
            "price_cny": _("Prix d'achat (CNY)"),
            "weight_kg": _("Poids d'une unité (kg)"),
            "length_cm": _("Longueur (cm)"),
            "width_cm": _("Largeur (cm)"),
            "height_cm": _("Hauteur (cm)"),
            "min_order_qty": _("Commande minimum (pièces)"),
            "stock": _("Stock disponible (pièces)"),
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
        "label": _("Option (couleur, taille…)"),
        "price_cny": _("Prix propre en CNY (facultatif)"),
        "weight_kg": _("Poids propre en kg (facultatif)"),
        "stock": _("Stock"),
    },
    extra=3,
    can_delete=True,
    max_num=30,
)


class ConfirmationForm(forms.Form):
    """Réponse du fournisseur : disponible (stock, prix d'achat actuel) ou rupture."""

    available = forms.TypedChoiceField(
        label=_("Disponibilité"),
        choices=[("1", _("Disponible")), ("0", _("En rupture"))],
        coerce=lambda v: v == "1",
        widget=forms.RadioSelect,
    )
    stock = forms.IntegerField(label=_("Stock disponible (pièces)"), min_value=0, required=False)
    price_cny = forms.DecimalField(
        label=_("Prix d'achat actuel (CNY)"),
        min_value=0,
        max_digits=10,
        decimal_places=2,
        required=False,
        help_text=_("Laissez vide si le prix n'a pas changé."),
    )
    note = forms.CharField(label=_("Remarque"), max_length=255, required=False)

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("available") and cleaned.get("stock") is None:
            self.add_error("stock", _("Indiquez le stock disponible."))
        return cleaned
