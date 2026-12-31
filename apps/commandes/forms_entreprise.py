"""Formulaires de l'équipe, communs à l'espace entreprise et à l'administration."""

from django import forms
from django.utils.translation import gettext_lazy as _


class RefundForm(forms.Form):
    mode = forms.ChoiceField(
        label=_("Mode"),
        choices=[
            ("credit", _("Avoir sur une prochaine commande")),
            ("manual", _("Remboursement Mobile Money fait hors plateforme")),
        ],
        widget=forms.RadioSelect,
        initial="credit",
    )
    reason = forms.CharField(label=_("Motif"), max_length=200)
    proof = forms.CharField(
        label=_("Référence du remboursement Mobile Money"),
        max_length=100,
        required=False,
        help_text=_("Obligatoire pour un remboursement hors plateforme."),
    )
