from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.db import models
from django.db.models.functions import Lower
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class UserManager(BaseUserManager):
    use_in_migrations = True

    def _create_user(self, phone, password, **extra_fields):
        if not phone:
            raise ValueError("Le numéro de téléphone est obligatoire.")
        user = self.model(phone=phone, **extra_fields)
        if password:
            user.set_password(password)
        else:
            # Les clients se connectent par OTP SMS : pas de mot de passe.
            user.set_unusable_password()
        user.save(using=self._db)
        return user

    def create_user(self, phone, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        return self._create_user(phone, password, **extra_fields)

    def create_superuser(self, phone, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("role", User.Role.ADMIN)
        if not extra_fields["is_staff"] or not extra_fields["is_superuser"]:
            raise ValueError("Un super-utilisateur doit avoir is_staff et is_superuser.")
        return self._create_user(phone, password, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin):
    """Compte de la plateforme (cahier des charges v2, § 2).

    Connexion par e-mail et mot de passe ; le numéro de téléphone, unique, sert au paiement
    Mobile Money, aux SMS, à la remise et à la connexion de secours par code SMS (clients).
    Le visiteur n'a pas de compte : c'est un utilisateur anonyme.
    """

    class Role(models.TextChoices):
        # Quatre rôles de compte ; les accès (is_staff, is_superuser) en découlent, voir save().
        # Les fonctions internes de l'entreprise sont des groupes Django (apps/comptes/groupes.py).
        CLIENT = "client", _("Client")
        SUPPLIER = "supplier", _("Fournisseur")  # partenaire en Chine : propositions, missions, colis
        MANAGER = "manager", _("Entreprise")  # équipe au Burkina, droits selon ses groupes
        ADMIN = "admin", _("Administrateur")  # tous les droits : utilisateurs, paramètres, audit

    phone = models.CharField(
        _("téléphone"),
        max_length=20,
        unique=True,
        help_text=_("Format international, ex. +22670000000"),
    )
    email = models.EmailField(
        _("e-mail"),
        blank=True,
        help_text=_("Identifiant de connexion. Obligatoire pour tout nouveau compte."),
    )
    email_verified_at = models.DateTimeField(_("e-mail vérifié le"), null=True, blank=True)
    first_name = models.CharField(_("prénom"), max_length=150, blank=True)
    last_name = models.CharField(_("nom"), max_length=150, blank=True)
    role = models.CharField(
        _("rôle"),
        max_length=20,
        choices=Role.choices,
        default=Role.CLIENT,
        help_text=_(
            "Client : achète sur le site. Fournisseur : partenaire en Chine, ne voit ni les clients ni "
            "les prix de vente. Entreprise : équipe au Burkina, droits donnés par ses groupes. "
            "Administrateur : tous les droits."
        ),
    )
    preferred_language = models.CharField(_("langue"), max_length=10, default="fr")
    sms_notifications = models.BooleanField(
        _("SMS de suivi de commande"),
        default=True,
        help_text=_("Le client peut les désactiver ; les codes (connexion, remise) sont toujours envoyés."),
    )

    is_active = models.BooleanField(_("actif"), default=True)
    is_staff = models.BooleanField(_("accès admin"), default=False)
    date_joined = models.DateTimeField(_("inscrit le"), default=timezone.now)

    objects = UserManager()

    USERNAME_FIELD = "phone"
    # Demandé par createsuperuser : l'administrateur se connecte avec son e-mail.
    REQUIRED_FIELDS = ["email"]

    class Meta:
        verbose_name = _("utilisateur")
        verbose_name_plural = _("utilisateurs")
        constraints = [
            # Un e-mail ouvre l'administration : il ne désigne qu'un seul compte (majuscules ignorées).
            models.UniqueConstraint(
                Lower("email"),
                condition=~models.Q(email=""),
                name="email_unique_si_renseigne",
                violation_error_message=_("Cet e-mail est déjà utilisé par un autre compte."),
            )
        ]

    def __str__(self):
        return self.get_full_name() or self.phone

    def get_full_name(self):
        return f"{self.first_name} {self.last_name}".strip()

    def get_short_name(self):
        return self.first_name or self.phone

    def save(self, *args, **kwargs):
        self.email = (self.email or "").strip()
        # Le rôle décide seul des accès : un client n'entre jamais dans l'administration,
        # seul l'administrateur a tous les droits.
        self.is_staff = self.role in (self.Role.MANAGER, self.Role.ADMIN)
        self.is_superuser = self.role == self.Role.ADMIN
        update_fields = kwargs.get("update_fields")
        if update_fields is not None and "role" in update_fields:
            kwargs["update_fields"] = {*update_fields, "is_staff", "is_superuser"}
        super().save(*args, **kwargs)

    @property
    def is_manager(self):
        return self.role == self.Role.MANAGER

    @property
    def is_supplier(self):
        return self.role == self.Role.SUPPLIER

    @property
    def is_company(self):
        """Membre de l'entreprise ou administrateur : seuls comptes à recevoir des droits internes."""
        return self.role in (self.Role.MANAGER, self.Role.ADMIN)

    @property
    def email_verified(self):
        return bool(self.email and self.email_verified_at)

    @property
    def is_agency_staff(self):
        """Vérifie et publie les fiches : l'administrateur."""
        return self.role == self.Role.ADMIN


class PhoneOTP(models.Model):
    """Code à usage unique envoyé par SMS pour la connexion des clients.

    Seul le haché du code est stocké ; le code expire et le nombre d'essais est limité.
    """

    phone = models.CharField(_("téléphone"), max_length=20, db_index=True)
    code_hash = models.CharField(max_length=128)
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("code OTP")
        verbose_name_plural = _("codes OTP")
        ordering = ["-created_at"]

    def __str__(self):
        return f"OTP {self.phone} ({self.created_at:%d/%m %H:%M})"


class OfferedRight(models.Model):
    """Droit déjà donné à une fonction par la matrice de départ (apps/comptes/groupes.py).

    `sync_groups` ne redonne jamais un droit noté ici : un droit retiré par l'administrateur dans
    « Fonctions et droits » reste retiré après les migrations suivantes.
    """

    group = models.ForeignKey("auth.Group", on_delete=models.CASCADE, related_name="+")
    permission = models.ForeignKey("auth.Permission", on_delete=models.CASCADE, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("droit proposé à une fonction")
        verbose_name_plural = _("droits proposés aux fonctions")
        constraints = [models.UniqueConstraint(fields=["group", "permission"], name="droit_propose_unique")]

    def __str__(self):
        return f"{self.group} : {self.permission.codename}"
