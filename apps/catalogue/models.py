import secrets

from django.conf import settings
from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVector
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator, MinValueValidator, RegexValidator
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.backoffice.models import RATE_VALIDATORS

MAX_IMAGE_SIZE = 5 * 1024 * 1024


def validate_image_size(file):
    if file.size > MAX_IMAGE_SIZE:
        raise ValidationError(_("Image trop lourde (5 Mo maximum)."))


class Category(models.Model):
    name = models.CharField(_("nom"), max_length=100)
    slug = models.SlugField(_("slug"), max_length=120, unique=True)
    parent = models.ForeignKey(
        "self",
        verbose_name=_("catégorie parente"),
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="children",
    )
    position = models.PositiveSmallIntegerField(_("ordre d’affichage"), default=0)
    is_active = models.BooleanField(_("active"), default=True)
    # Surcharges facultatives de la formule de prix (héritées des catégories parentes).
    customs_rate = models.DecimalField(
        _("d · dédouanement spécifique"),
        max_digits=5,
        decimal_places=4,
        null=True,
        blank=True,
        validators=RATE_VALIDATORS,
        help_text=_("Vide = taux de la catégorie parente, sinon taux par défaut."),
    )
    margin_rate = models.DecimalField(
        _("m · marge spécifique"),
        max_digits=5,
        decimal_places=4,
        null=True,
        blank=True,
        validators=RATE_VALIDATORS,
        help_text=_("Vide = marge de la catégorie parente, sinon marge par défaut."),
    )

    class Meta:
        verbose_name = _("catégorie")
        verbose_name_plural = _("catégories")
        ordering = ["position", "name"]

    def __str__(self):
        return f"{self.parent} › {self.name}" if self.parent_id else self.name

    def clean(self):
        ancestor = self.parent
        while ancestor is not None:
            if ancestor.pk == self.pk:
                raise ValidationError({"parent": _("Une catégorie ne peut pas être sa propre parente.")})
            ancestor = ancestor.parent

    def inherited(self, field):
        """Valeur du champ sur cette catégorie ou la plus proche parente, sinon None."""
        category = self
        while category is not None:
            value = getattr(category, field)
            if value is not None:
                return value
            category = category.parent
        return None


# Référence publique : pas de caractères ambigus (0/O, 1/I/L), pas d'identifiant de base.
REFERENCE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"


def new_product_reference() -> str:
    return "IF-" + "".join(secrets.choice(REFERENCE_ALPHABET) for _ in range(6))


class Product(models.Model):
    """Fiche produit, de la proposition du gestionnaire à la publication.

    Le gestionnaire remplit les champs « original » et les données physiques ;
    l'agent catalogue traduit (name, description), catégorise et publie.
    Le gestionnaire ne doit jamais voir les prix de vente (price_xof…).
    """

    class Status(models.TextChoices):
        PROPOSED = "proposed", _("Proposée")
        IN_REVIEW = "in_review", _("En révision")
        PRICED = "priced", _("Prix calculé")
        PUBLISHED = "published", _("Publiée")
        SUSPENDED = "suspended", _("Suspendue")
        REJECTED = "rejected", _("Refusée")
        WITHDRAWN = "withdrawn", _("Retirée")

    supplier = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("fournisseur"),
        on_delete=models.PROTECT,
        related_name="proposed_products",
        # Fournisseur (cahier v2) ; les fiches saisies par l'entreprise dans l'espace gestionnaire
        # gardent leur auteur.
        limit_choices_to={"role__in": ["supplier", "manager"]},
    )
    status = models.CharField(
        _("statut"), max_length=20, choices=Status.choices, default=Status.PROPOSED, db_index=True
    )

    # Saisie du gestionnaire (nom et description tels que chez le fournisseur)
    name_original = models.CharField(_("nom d’origine"), max_length=255)
    description_original = models.TextField(_("description d’origine"), blank=True)
    price_cny = models.DecimalField(
        _("prix d’achat (CNY)"), max_digits=10, decimal_places=2, validators=[MinValueValidator(0)]
    )
    weight_kg = models.DecimalField(
        _("poids (kg)"), max_digits=8, decimal_places=3, validators=[MinValueValidator(0)]
    )
    length_cm = models.DecimalField(_("longueur (cm)"), max_digits=7, decimal_places=1, null=True, blank=True)
    width_cm = models.DecimalField(_("largeur (cm)"), max_digits=7, decimal_places=1, null=True, blank=True)
    height_cm = models.DecimalField(_("hauteur (cm)"), max_digits=7, decimal_places=1, null=True, blank=True)
    min_order_qty = models.PositiveIntegerField(_("quantité minimale"), default=1)
    stock = models.PositiveIntegerField(_("stock déclaré"), default=0)

    # Révision agence (français)
    name = models.CharField(_("nom (fr)"), max_length=255, blank=True)
    description = models.TextField(_("description (fr)"), blank=True)
    slug = models.SlugField(_("slug"), max_length=280, unique=True, null=True, blank=True)
    reference = models.CharField(_("référence"), max_length=12, unique=True, editable=False)
    # Ancienne adresse (…-<id>) : redirigée en 301 vers la nouvelle.
    legacy_slug = models.SlugField(
        _("ancien slug"), max_length=280, unique=True, null=True, blank=True, editable=False
    )
    category = models.ForeignKey(
        Category,
        verbose_name=_("catégorie"),
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="products",
    )
    hs_code = models.CharField(
        _("code SH"),
        max_length=12,
        blank=True,
        validators=[RegexValidator(r"^\d{4,10}$", _("De 4 à 10 chiffres, sans point ni espace."))],
        help_text=_("Système harmonisé des douanes, choisi par l'entreprise."),
    )
    china_transport_cny = models.DecimalField(
        _("transport intérieur en Chine (CNY par unité)"),
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(0)],
        help_text=_("Vide : valeur par défaut des paramètres de prix."),
    )
    # Nouveau prix calculé au-delà du seuil de variation : attend la validation (RG-PRX-02).
    pending_pricing = models.JSONField(_("nouveau prix à valider"), default=dict, blank=True, editable=False)
    # Disponibilité d'un produit sans variante (sinon : par variante, RG-CAT-03).
    confirmed_at = models.DateTimeField(_("disponibilité confirmée le"), null=True, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("revu par"),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_products",
    )
    status_reason = models.CharField(
        _("motif"), max_length=255, blank=True, help_text=_("Motif du refus, du renvoi ou de la suspension.")
    )

    # Prix calculé (jamais visible par le gestionnaire)
    price_xof = models.PositiveIntegerField(_("prix de vente (FCFA)"), null=True, blank=True)
    estimated_cost_xof = models.PositiveIntegerField(
        _("coût de revient estimé (FCFA)"), null=True, blank=True
    )
    pricing_breakdown = models.JSONField(_("détail du calcul"), default=dict, blank=True, editable=False)
    priced_at = models.DateTimeField(_("prix calculé le"), null=True, blank=True)
    price_alert = models.BooleanField(
        _("alerte prix"), default=False, help_text=_("Le dernier recalcul a dépassé le seuil de variation.")
    )
    estimated_days_min = models.PositiveSmallIntegerField(_("délai min (jours)"), null=True, blank=True)
    estimated_days_max = models.PositiveSmallIntegerField(_("délai max (jours)"), null=True, blank=True)

    created_at = models.DateTimeField(_("proposée le"), auto_now_add=True)
    updated_at = models.DateTimeField(_("modifiée le"), auto_now=True)
    published_at = models.DateTimeField(_("publiée le"), null=True, blank=True)

    class Meta:
        verbose_name = _("produit")
        verbose_name_plural = _("produits")
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "category"]),
            GinIndex(
                SearchVector("name", "description", config="french"),
                name="product_search_fr_idx",
            ),
        ]

    def __str__(self):
        return self.name or self.name_original

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = new_product_reference()
            while Product.objects.filter(reference=self.reference).exists():
                self.reference = new_product_reference()
        super().save(*args, **kwargs)

    @property
    def is_visible(self):
        return self.status == self.Status.PUBLISHED


def product_image_path(instance, filename):
    return f"products/{instance.product_id}/{filename}"


def product_thumb_path(instance, filename):
    return f"products/{instance.product_id}/thumbs/{filename}"


class ProductImage(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="images")
    image = models.ImageField(
        _("photo"),
        upload_to=product_image_path,
        validators=[
            FileExtensionValidator(["jpg", "jpeg", "png", "webp"]),
            validate_image_size,
        ],
    )
    thumbnail = models.ImageField(_("miniature"), upload_to=product_thumb_path, blank=True, editable=False)
    alt_text = models.CharField(_("texte alternatif"), max_length=255, blank=True)
    position = models.PositiveSmallIntegerField(_("ordre"), default=0)

    class Meta:
        verbose_name = _("photo")
        verbose_name_plural = _("photos")
        ordering = ["position", "pk"]

    def __str__(self):
        return f"Photo {self.position} – {self.product}"

    def save(self, *args, **kwargs):
        """Convertit toute nouvelle photo en WebP 1200 px et (re)crée sa miniature 600 px.

        Couvre aussi les photos ajoutées depuis l'admin. Une image illisible est
        gardée telle quelle, sans miniature : les vignettes affichent alors la photo.
        """
        from .images import make_thumbnail, to_webp

        is_new_file = bool(self.image) and not self.image._committed
        if is_new_file:
            try:
                self.image = to_webp(self.image.file)
            except ValidationError:
                pass
        if self.image and (is_new_file or not self.thumbnail):
            try:
                self.image.open("rb")
                self.thumbnail = make_thumbnail(self.image.file, self.image.name)
            except (ValidationError, OSError):
                self.thumbnail = ""
            finally:
                if not is_new_file:
                    self.image.close()
            if kwargs.get("update_fields") is not None:
                kwargs["update_fields"] = {*kwargs["update_fields"], "image", "thumbnail"}
        super().save(*args, **kwargs)

    @property
    def thumb_url(self):
        """URL de la miniature (vignettes), ou de la photo si la miniature manque."""
        return (self.thumbnail or self.image).url


class ProductVariant(models.Model):
    """Déclinaison (couleur, taille…). Hérite du prix et du poids du produit s'ils sont vides.

    Disponibilité, poids, prix d'achat et prix de vente se gèrent par variante (RG-CAT-03).
    `is_active` est la décision de l'entreprise ; `out_of_stock` la rupture signalée par le
    fournisseur, qui arrête aussitôt la vente de la variante (RG-CAT-05).
    """

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="variants")
    label_original = models.CharField(_("libellé d’origine"), max_length=120)
    label = models.CharField(_("libellé (fr)"), max_length=120, blank=True)
    sku = models.CharField(_("référence"), max_length=64, blank=True)
    price_cny = models.DecimalField(
        _("prix d’achat spécifique (CNY)"),
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(0)],
    )
    weight_kg = models.DecimalField(
        _("poids propre (kg)"),
        max_digits=8,
        decimal_places=3,
        null=True,
        blank=True,
        validators=[MinValueValidator(0)],
    )
    stock = models.PositiveIntegerField(_("stock déclaré"), default=0)
    price_xof = models.PositiveIntegerField(_("prix de vente (FCFA)"), null=True, blank=True)
    is_active = models.BooleanField(_("active"), default=True)
    out_of_stock = models.BooleanField(_("en rupture"), default=False)
    confirmed_at = models.DateTimeField(_("disponibilité confirmée le"), null=True, blank=True)

    class Meta:
        verbose_name = _("variante")
        verbose_name_plural = _("variantes")
        ordering = ["pk"]

    def __str__(self):
        return self.label or self.label_original

    @property
    def effective_price_xof(self):
        return self.price_xof if self.price_xof is not None else self.product.price_xof

    @property
    def can_be_sold(self):
        return self.is_active and not self.out_of_stock


class ProductStatusLog(models.Model):
    """Historique des statuts : visible par le gestionnaire pour suivre ses propositions."""

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="status_logs")
    from_status = models.CharField(max_length=20, choices=Product.Status.choices, blank=True)
    to_status = models.CharField(max_length=20, choices=Product.Status.choices)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    note = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("changement de statut")
        verbose_name_plural = _("historique des statuts")
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return f"{self.product} : {self.from_status or '—'} → {self.to_status}"


class ProductPriceTier(models.Model):
    """Prix dégressif par quantité pour les revendeurs (cahier des charges, § 9).

    Le palier s'applique dès `min_qty` pièces : prix unitaire = prix de vente × (1 − réduction).
    """

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="price_tiers")
    min_qty = models.PositiveIntegerField(_("à partir de (pièces)"), validators=[MinValueValidator(2)])
    discount_rate = models.DecimalField(
        _("réduction"),
        max_digits=4,
        decimal_places=3,
        validators=[MinValueValidator(0)],
        help_text=_("En fraction : 0,05 = 5 % de réduction."),
    )

    class Meta:
        verbose_name = _("palier de prix")
        verbose_name_plural = _("paliers de prix (revendeurs)")
        ordering = ["min_qty"]
        constraints = [models.UniqueConstraint(fields=["product", "min_qty"], name="unique_tier_per_qty")]

    def __str__(self):
        return f"≥ {self.min_qty} pièces : −{self.discount_rate:.0%}"

    def clean(self):
        if self.discount_rate is not None and self.discount_rate >= 1:
            raise ValidationError({"discount_rate": _("La réduction doit être inférieure à 100 %.")})
        if self.discount_rate is not None and self.product_id and self.product.pricing_breakdown:
            from .storefront import max_discount

            limit = max_discount(self.product)
            if self.discount_rate > limit:
                raise ValidationError(
                    {
                        "discount_rate": _(
                            "Réduction maximale %(max)s : au-delà, le produit "
                            "serait vendu sous son coût de revient."
                        )
                        % {"max": f"{limit:.1%}"}
                    }
                )


class PriceHistoryLocked(Exception):
    """Un prix enregistré ne se modifie ni ne se supprime (RG-CAT-04)."""


class PriceHistory(models.Model):
    """Chaque prix d'achat (CNY) et de vente (FCFA), avec sa date et son auteur (RG-CAT-04).

    Une ligne par nouveau prix ; la ligne précédente donne l'ancien. Rien ne se modifie.
    `variant` vide : prix du produit lui-même.
    """

    class Source(models.TextChoices):
        PROPOSAL = "proposal", _("Proposition du fournisseur")
        SUPPLIER = "supplier", _("Prix du fournisseur accepté")
        COMPANY = "company", _("Saisie de l'entreprise")
        CALCULATION = "calculation", _("Calcul du prix")
        IMPORT = "import", _("Reprise de l'existant")

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="price_history")
    variant = models.ForeignKey(
        ProductVariant, on_delete=models.CASCADE, null=True, blank=True, related_name="price_history"
    )
    price_cny = models.DecimalField(_("prix d’achat (CNY)"), max_digits=10, decimal_places=2, null=True)
    price_xof = models.PositiveIntegerField(_("prix de vente (FCFA)"), null=True)
    source = models.CharField(_("origine"), max_length=20, choices=Source.choices)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("auteur"),
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    note = models.CharField(_("motif"), max_length=255, blank=True)
    created_at = models.DateTimeField(_("date"), auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = _("prix (historique)")
        verbose_name_plural = _("historique des prix")
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(price_cny__isnull=False) | models.Q(price_xof__isnull=False),
                name="price_history_has_a_price",
            )
        ]

    def __str__(self):
        return f"{self.product} – {self.created_at:%d/%m/%Y}"

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise PriceHistoryLocked("Un prix enregistré ne se modifie pas.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PriceHistoryLocked("Un prix enregistré ne se supprime pas.")
