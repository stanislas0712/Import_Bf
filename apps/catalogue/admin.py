import json

from django import forms
from django.contrib import admin, messages
from django.template.response import TemplateResponse
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _

from apps.journal import services as journal

from .models import Category, Product, ProductImage, ProductPriceTier, ProductStatusLog, ProductVariant
from .services import TransitionError, change_status

S = Product.Status


def _plain(values):
    """Valeurs lisibles dans le journal (objets liés → leur identifiant)."""
    return {k: (v.pk if hasattr(v, "pk") else v) for k, v in values.items()}


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ["__str__", "position", "is_active", "customs_rate", "margin_rate"]
    list_editable = ["position", "is_active"]
    list_filter = ["is_active", "parent"]
    search_fields = ["name"]
    prepopulated_fields = {"slug": ["name"]}


class ProductImageInline(admin.TabularInline):
    model = ProductImage
    extra = 1
    fields = ["image", "preview", "alt_text", "position"]
    readonly_fields = ["preview"]

    @admin.display(description=_("aperçu"))
    def preview(self, obj):
        if obj.pk and obj.image:
            return format_html('<img src="{}" style="height:60px">', obj.thumb_url)
        return "—"


class ProductVariantInline(admin.TabularInline):
    model = ProductVariant
    extra = 0
    fields = ["label_original", "label", "sku", "price_cny", "price_xof", "stock", "is_active"]
    readonly_fields = ["price_xof"]


class ProductPriceTierInline(admin.TabularInline):
    model = ProductPriceTier
    extra = 0
    fields = ["min_qty", "discount_rate"]


class ProductStatusLogInline(admin.TabularInline):
    model = ProductStatusLog
    extra = 0
    fields = ["created_at", "from_status", "to_status", "changed_by", "note"]
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


def _transition_action(to_status, description):
    @admin.action(description=description)
    def action(modeladmin, request, queryset):
        done, errors = 0, []
        for product in queryset:
            try:
                change_status(product, to_status, by=request.user)
                done += 1
            except TransitionError as exc:
                errors.append(f"{product} : {exc}")
        if done:
            modeladmin.message_user(request, f"{done} produit(s) : {S(to_status).label}.", messages.SUCCESS)
        for error in errors:
            modeladmin.message_user(request, error, messages.ERROR)

    action.__name__ = f"to_{to_status}"
    return action


class ReasonForm(forms.Form):
    reason = forms.CharField(
        label=_("Motif (visible par la fournisseuse)"),
        max_length=255,
        widget=forms.Textarea(attrs={"rows": 3, "cols": 60}),
        help_text=_("Expliquez quoi corriger : photos, prix, dimensions, description…"),
    )


def _reason_action(to_status, description):
    """Action avec page intermédiaire : le motif est obligatoire."""

    @admin.action(description=description)
    def action(modeladmin, request, queryset):
        form = ReasonForm(request.POST if "apply" in request.POST else None)
        if form.is_bound and form.is_valid():
            reason = form.cleaned_data["reason"].strip()
            done, errors = 0, []
            for product in queryset:
                try:
                    change_status(product, to_status, by=request.user, note=reason)
                    done += 1
                except TransitionError as exc:
                    errors.append(f"{product} : {exc}")
            if done:
                modeladmin.message_user(
                    request, f"{done} produit(s) : {S(to_status).label}.", messages.SUCCESS
                )
            for error in errors:
                modeladmin.message_user(request, error, messages.ERROR)
            return None
        context = {
            **modeladmin.admin_site.each_context(request),
            "title": description,
            "opts": modeladmin.model._meta,
            "products": queryset,
            "form": form,
            "action_name": action.__name__,
            "select_across": request.POST.get("select_across", "0"),
            "action_checkbox_name": admin.helpers.ACTION_CHECKBOX_NAME,
        }
        return TemplateResponse(request, "admin/catalog/product/motif.html", context)

    action.__name__ = f"to_{to_status}_with_reason"
    return action


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = [
        "__str__",
        "supplier",
        "category",
        "status",
        "price_cny",
        "price_xof",
        "price_alert",
        "stock",
        "created_at",
    ]
    list_filter = ["status", "price_alert", "category", "supplier"]
    search_fields = ["name", "name_original", "variants__sku"]
    list_select_related = ["category", "supplier"]
    date_hierarchy = "created_at"
    inlines = [ProductImageInline, ProductVariantInline, ProductPriceTierInline, ProductStatusLogInline]
    actions = [
        _transition_action(S.IN_REVIEW, _("Mettre en révision")),
        _transition_action(S.PRICED, _("Calculer le prix")),
        _transition_action(S.PUBLISHED, _("Publier")),
        _reason_action(S.SUSPENDED, _("Suspendre (avec motif)")),
        _reason_action(S.PROPOSED, _("Renvoyer à la fournisseuse (avec motif)")),
        _reason_action(S.REJECTED, _("Refuser (avec motif)")),
    ]
    readonly_fields = [
        "status",
        "status_reason",
        "slug",
        "price_xof",
        "estimated_cost_xof",
        "breakdown_display",
        "priced_at",
        "price_alert",
        "estimated_days_min",
        "estimated_days_max",
        "reviewed_by",
        "created_at",
        "updated_at",
        "published_at",
    ]
    fieldsets = [
        (_("Statut"), {"fields": ["status", "status_reason", "reviewed_by"]}),
        (
            _("Saisie de la fournisseuse"),
            {
                "fields": [
                    "supplier",
                    "name_original",
                    "description_original",
                    "price_cny",
                    ("weight_kg", "length_cm", "width_cm", "height_cm"),
                    ("min_order_qty", "stock"),
                ]
            },
        ),
        (_("Fiche en français"), {"fields": ["name", "description", "category", "slug"]}),
        (
            _("Prix"),
            {
                "fields": [
                    ("price_xof", "estimated_cost_xof", "price_alert"),
                    ("estimated_days_min", "estimated_days_max"),
                    "priced_at",
                    "breakdown_display",
                ]
            },
        ),
        (_("Dates"), {"fields": ["created_at", "updated_at", "published_at"]}),
    ]

    @admin.display(description=_("détail du calcul"))
    def breakdown_display(self, obj):
        if not obj.pricing_breakdown:
            return "—"
        return format_html("<pre>{}</pre>", json.dumps(obj.pricing_breakdown, indent=2, ensure_ascii=False))

    def save_model(self, request, obj, form, change):
        before = {name: form.initial.get(name) for name in form.changed_data} if change else {}
        super().save_model(request, obj, form, change)
        if not change:
            ProductStatusLog.objects.create(product=obj, to_status=obj.status, changed_by=request.user)
        elif form.changed_data:
            after = {name: form.cleaned_data.get(name) for name in form.changed_data}
            journal.record(
                journal.Action.PRODUCT_EDIT,
                actor=request.user,
                obj=obj,
                changes=journal.diff(_plain(before), _plain(after)),
                request=request,
            )
