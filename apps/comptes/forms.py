from django import forms
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth.forms import AdminUserCreationForm, UserChangeForm

from .models import User

TEAM_EMAIL_REQUIRED = "E-mail obligatoire pour l'équipe : il sert à se connecter à l'administration."


class AdminEmailLoginForm(AdminAuthenticationForm):
    """Connexion à l'administration : e-mail + mot de passe (le téléphone n'est pas accepté)."""

    username = forms.EmailField(label="E-mail", widget=forms.EmailInput(attrs={"autofocus": True}))

    error_messages = {
        **AdminAuthenticationForm.error_messages,
        "invalid_login": "E-mail ou mot de passe incorrect.",
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # AuthenticationForm reprend la longueur du champ téléphone (20) : trop court pour un e-mail.
        field = self.fields["username"]
        field.max_length = 254
        field.widget.attrs.update({"maxlength": 254, "autocomplete": "email"})


def _check_team_email(form):
    data = form.cleaned_data
    if data.get("role", User.Role.CLIENT) != User.Role.CLIENT and not data.get("email"):
        form.add_error("email", TEAM_EMAIL_REQUIRED)


class UserCreationAdminForm(AdminUserCreationForm):
    class Meta:
        model = User
        fields = ("phone", "email", "role")

    def clean(self):
        cleaned = super().clean()
        _check_team_email(self)
        return cleaned


class UserChangeAdminForm(UserChangeForm):
    class Meta:
        model = User
        fields = "__all__"

    def clean(self):
        cleaned = super().clean()
        _check_team_email(self)
        return cleaned
