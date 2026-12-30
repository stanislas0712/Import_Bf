from django import forms
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth import password_validation
from django.contrib.auth.forms import (
    AdminUserCreationForm,
    AuthenticationForm,
    PasswordResetForm,
    SetPasswordForm,
    UserChangeForm,
)
from django.utils import timezone

from .models import User
from .telephone import PhoneError, normalize_phone, phone_countries

TEAM_EMAIL_REQUIRED = "E-mail obligatoire pour l'équipe : il sert à se connecter à l'administration."
EMAIL_TAKEN = "Cet e-mail est déjà utilisé. Connectez-vous, ou utilisez « Mot de passe oublié »."
PHONE_TAKEN = "Ce numéro est déjà associé à un compte. Connectez-vous, ou utilisez « Mot de passe oublié »."


def _email_input(**attrs):
    return forms.EmailInput(attrs={"class": "field", "autocomplete": "email", "maxlength": 254, **attrs})


class LoginForm(AuthenticationForm):
    """Connexion commune à tous les comptes : e-mail + mot de passe (cahier v2, § 2).

    Le champ garde le nom « username » : django-axes y lit le compte visé (AXES_USERNAME_FORM_FIELD)."""

    username = forms.EmailField(label="E-mail", widget=_email_input(autofocus=True))
    password = forms.CharField(
        label="Mot de passe",
        strip=False,
        widget=forms.PasswordInput(attrs={"class": "field", "autocomplete": "current-password"}),
    )
    error_messages = {
        **AuthenticationForm.error_messages,
        "invalid_login": (
            "E-mail ou mot de passe incorrect. Vérifiez-les, ou utilisez « Mot de passe oublié »."
        ),
        "inactive": "Ce compte est désactivé. Contactez-nous pour le réactiver.",
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # AuthenticationForm reprend la longueur du champ téléphone (20) : trop court pour un e-mail.
        self.fields["username"].max_length = 254


class PhoneField(forms.CharField):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("label", "Téléphone mobile")
        kwargs.setdefault(
            "widget",
            forms.TextInput(
                attrs={"inputmode": "tel", "autocomplete": "tel-national", "placeholder": "70 12 34 56"}
            ),
        )
        super().__init__(*args, max_length=20, **kwargs)


class PhoneMixin:
    """Téléphone saisi avec son pays (liste fermée), enregistré au format international."""

    def clean_phone(self):
        try:
            phone = normalize_phone(self.cleaned_data.get("phone", ""), self.data.get("country") or "BF")
        except PhoneError as exc:
            raise forms.ValidationError(str(exc)) from exc
        others = User.objects.filter(phone=phone)
        if self.instance_pk:
            others = others.exclude(pk=self.instance_pk)
        if others.exists():
            raise forms.ValidationError(PHONE_TAKEN)
        return phone

    def clean_email(self):
        email = self.cleaned_data["email"].strip()
        others = User.objects.filter(email__iexact=email)
        if self.instance_pk:
            others = others.exclude(pk=self.instance_pk)
        if others.exists():
            raise forms.ValidationError(EMAIL_TAKEN)
        return email

    @property
    def countries(self):
        return phone_countries()


class FieldClassMixin:
    """Style des champs du site sur tous les champs (le téléphone a son propre gabarit)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            if name != "phone":
                field.widget.attrs.setdefault("class", "field")


class SignupForm(FieldClassMixin, PhoneMixin, forms.Form):
    """Inscription d'un client. Les autres rôles sont créés par un administrateur (RG-ACC-01)."""

    instance_pk = None
    first_name = forms.CharField(label="Prénom", max_length=150)
    last_name = forms.CharField(label="Nom", max_length=150)
    email = forms.EmailField(label="E-mail", max_length=254, widget=_email_input())
    phone = PhoneField(help_text="Pour payer en Mobile Money, suivre vos commandes par SMS et les retirer.")
    password1 = forms.CharField(
        label="Mot de passe",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
        help_text="8 caractères au moins, pas uniquement des chiffres.",
    )
    password2 = forms.CharField(
        label="Confirmer le mot de passe",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    def clean(self):
        cleaned = super().clean()
        p1, p2 = cleaned.get("password1"), cleaned.get("password2")
        if p1 and p2 and p1 != p2:
            self.add_error("password2", "Les deux mots de passe sont différents.")
        elif p1:
            probe = User(
                email=cleaned.get("email", ""),
                first_name=cleaned.get("first_name", ""),
                last_name=cleaned.get("last_name", ""),
            )
            try:
                password_validation.validate_password(p1, probe)
            except forms.ValidationError as exc:
                self.add_error("password1", exc)
        return cleaned

    def save(self):
        data = self.cleaned_data
        # Le rôle est fixé ici, jamais lu dans la requête (RG-ACC-01).
        return User.objects.create_user(
            phone=data["phone"],
            password=data["password1"],
            email=data["email"],
            first_name=data["first_name"],
            last_name=data["last_name"],
            role=User.Role.CLIENT,
        )


class ProfileForm(FieldClassMixin, PhoneMixin, forms.ModelForm):
    """Profil : nom, e-mail (nouvelle vérification s'il change) et téléphone."""

    phone = PhoneField()

    class Meta:
        model = User
        fields = ["first_name", "last_name", "email", "phone"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance_pk = self.instance.pk
        self.fields["email"].required = True
        self.fields["first_name"].required = True


class EmailPasswordResetForm(PasswordResetForm):
    """Mot de passe oublié : lien envoyé par e-mail, en tâche de fond (Celery, avec reprises).

    Contrairement au formulaire de Django, un compte encore sans mot de passe (créé par un
    administrateur, qui n'a pas utilisé son premier lien à temps) peut aussi recevoir le lien."""

    email = forms.EmailField(label="E-mail", max_length=254, widget=_email_input(autofocus=True))

    def get_users(self, email):
        return User.objects.filter(email__iexact=email.strip(), is_active=True)

    def send_mail(
        self,
        subject_template_name,
        email_template_name,
        context,
        from_email,
        to_email,
        html_email_template_name=None,
    ):
        from django.template import loader

        from apps.notifications import services as notifications

        subject = "".join(loader.render_to_string(subject_template_name, context).splitlines())
        body = loader.render_to_string(email_template_name, context)
        notifications.email_user(to_email, subject, body)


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

    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if not user.is_superuser:
            raise self.get_invalid_login_error()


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


# --- Espace entreprise : comptes créés par un administrateur (RG-ACC-01) --------------------


def _function_groups():
    from django.contrib.auth.models import Group

    from .groupes import DESCRIPTIONS, FUNCTIONS

    groups = {g.name: g for g in Group.objects.filter(name__in=FUNCTIONS)}
    return [(groups[name].pk, f"{name} — {DESCRIPTIONS[name]}") for name in FUNCTIONS if name in groups]


class AccessFormMixin:
    """Rôle et fonctions d'un compte de l'équipe, avec deux garde-fous :
    seul un administrateur (super-utilisateur) nomme un administrateur ou donne la fonction
    Administration ; personne ne change ses propres droits."""

    def setup_access(self, actor):
        from .groupes import ADMINISTRATION

        self.actor = actor
        roles = [User.Role.SUPPLIER, User.Role.MANAGER]
        if actor.is_superuser:
            roles.append(User.Role.ADMIN)
        self.fields["role"].choices = [(r.value, r.label) for r in roles]
        choices = _function_groups()
        if not actor.is_superuser:
            from django.contrib.auth.models import Group

            admin_group = Group.objects.filter(name=ADMINISTRATION).first()
            choices = [c for c in choices if not admin_group or c[0] != admin_group.pk]
        self.fields["functions"].choices = choices

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("role") != User.Role.MANAGER and cleaned.get("functions"):
            self.add_error("functions", "Les fonctions ne s'appliquent qu'aux comptes « Entreprise ».")
        if cleaned.get("role") == User.Role.MANAGER and not cleaned.get("functions"):
            self.add_error(
                "functions", "Choisissez au moins une fonction : sans elle, le compte n'a accès à rien."
            )
        return cleaned


class CompanyUserCreateForm(FieldClassMixin, AccessFormMixin, PhoneMixin, forms.Form):
    instance_pk = None
    first_name = forms.CharField(label="Prénom", max_length=150)
    last_name = forms.CharField(label="Nom", max_length=150)
    email = forms.EmailField(
        label="E-mail", max_length=254, help_text="Le lien pour choisir le mot de passe y sera envoyé."
    )
    phone = PhoneField()
    role = forms.ChoiceField(label="Rôle")
    functions = forms.TypedMultipleChoiceField(
        label="Fonctions", coerce=int, required=False, widget=forms.CheckboxSelectMultiple
    )

    def __init__(self, *args, actor, **kwargs):
        super().__init__(*args, **kwargs)
        self.setup_access(actor)
        self.fields["functions"].widget.attrs.pop("class", None)

    def save(self):
        data = self.cleaned_data
        user = User.objects.create_user(
            phone=data["phone"],
            email=data["email"],
            first_name=data["first_name"],
            last_name=data["last_name"],
            role=data["role"],
        )  # sans mot de passe : la personne le choisit par le lien reçu
        user.groups.set(data["functions"])
        return user


class UserAccessForm(FieldClassMixin, AccessFormMixin, forms.Form):
    role = forms.ChoiceField(label="Rôle")
    functions = forms.TypedMultipleChoiceField(
        label="Fonctions", coerce=int, required=False, widget=forms.CheckboxSelectMultiple
    )
    is_active = forms.BooleanField(label="Compte actif", required=False)

    def __init__(self, *args, actor, target, **kwargs):
        initial = {
            "role": target.role,
            "functions": list(target.groups.values_list("pk", flat=True)),
            "is_active": target.is_active,
        }
        super().__init__(*args, initial=initial, **kwargs)
        self.target = target
        self.setup_access(actor)
        for name in ("functions", "is_active"):
            self.fields[name].widget.attrs.pop("class", None)

    def clean(self):
        # Les fonctions existantes que l'auteur ne peut pas donner (Administration) sont conservées.
        hidden = set(self.initial["functions"]) - {pk for pk, _ in self.fields["functions"].choices}
        if hidden and self.cleaned_data.get("role") == User.Role.MANAGER:
            self.cleaned_data["functions"] = sorted(set(self.cleaned_data.get("functions") or []) | hidden)
        cleaned = super().clean()
        if self.target.pk == self.actor.pk:
            raise forms.ValidationError(
                "Vous ne pouvez pas modifier vos propres droits : demandez à un autre administrateur."
            )
        if (self.target.is_superuser or self.target.role == User.Role.ADMIN) and not self.actor.is_superuser:
            raise forms.ValidationError("Seul un administrateur peut modifier le compte d'un administrateur.")
        return cleaned


class VerifiedSetPasswordForm(FieldClassMixin, SetPasswordForm):
    """Nouveau mot de passe par le lien reçu : ouvrir ce lien prouve aussi l'accès à l'e-mail."""

    def save(self, commit=True):
        user = super().save(commit=False)
        if not user.email_verified_at:
            user.email_verified_at = timezone.now()
        if commit:
            user.save()
        return user
