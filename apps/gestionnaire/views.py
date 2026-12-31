"""Espace gestionnaire (option C du cahier des charges).

Le gestionnaire saisit les fiches (à l'écran ou par import Excel) avec leurs photos,
suit leur statut, met à jour le stock et signale les ruptures. L'administrateur vérifie,
fixe le prix et publie : le gestionnaire ne voit ni les clients ni les prix de vente.
"""

from functools import wraps

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.html import format_html
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_POST
from django.views.generic import RedirectView

from apps.catalogue.images import to_webp
from apps.catalogue.models import Product, ProductImage, ProductStatusLog
from apps.catalogue.services import TransitionError, change_status
from apps.catalogue.templatetags.store import PRODUCT_STATUS_ICONS, icon
from apps.comptes.models import User

from . import excel
from .forms import MAX_PHOTOS, ImportForm, ProductForm, VariantFormSet

S = Product.Status

# Libellés vus par le gestionnaire : « Prix calculé » devient « Validée » (il ne voit pas le prix).
STATUS_LABELS = {  # traduits : l'espace fournisseur les affiche aussi
    S.PROPOSED: gettext_lazy("Proposée"),
    S.IN_REVIEW: gettext_lazy("En révision"),
    S.PRICED: gettext_lazy("Validée"),
    S.PUBLISHED: gettext_lazy("En ligne"),
    S.SUSPENDED: gettext_lazy("Suspendue"),
    S.REJECTED: gettext_lazy("Refusée"),
    S.WITHDRAWN: gettext_lazy("Retirée"),
}
EDITABLE = (S.PROPOSED, S.REJECTED)


def manager_required(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        user = request.user
        if not user.is_authenticated:
            return redirect(f"{reverse('accounts:login')}?next={request.path}")
        # Saisie des fiches : comptes « entreprise » de la fonction Catalogue (ou qui en ont le droit).
        if user.role != User.Role.MANAGER or not user.has_perm("catalog.change_product"):
            return HttpResponse("Réservé aux membres de l'entreprise chargés du catalogue.", status=403)
        return view(request, *args, **kwargs)

    wrapper.access = ("manager", "catalog.change_product")
    return wrapper


class ManagerLoginView(RedirectView):
    """Ancienne page de connexion (téléphone + mot de passe) : renvoie vers la connexion commune
    par e-mail et mot de passe (cahier v2, § 2), puis vers l'espace gestionnaire."""

    permanent = False

    def get_redirect_url(self, *args, **kwargs):
        return f"{reverse('accounts:login')}?next={reverse('manager:dashboard')}"


def _decorate(products):
    for product in products:
        product.label = STATUS_LABELS[S(product.status)]
        product.status_icon = PRODUCT_STATUS_ICONS[product.status]
        imgs = list(product.images.all())
        product.cover = imgs[0] if imgs else None
        product.editable = product.status in EDITABLE
    return products


@manager_required
def dashboard(request):
    mine = Product.objects.filter(supplier=request.user)
    counts = dict(mine.values_list("status").annotate(n=Count("pk")))
    status = request.GET.get("status")
    products = mine.prefetch_related("images").order_by("-updated_at")
    if status in S.values:
        products = products.filter(status=status)
    q = request.GET.get("q", "").strip()[:100]
    if q:
        products = products.filter(name_original__icontains=q)
    tiles = [
        {
            "value": s.value,
            "label": label,
            "count": counts.get(s.value, 0),
            "icon": PRODUCT_STATUS_ICONS[s.value],
        }
        for s, label in STATUS_LABELS.items()
    ]
    return render(
        request,
        "gestionnaire/dashboard.html",
        {
            "products": _decorate(list(products[:200])),
            "tiles": tiles,
            "total": sum(counts.values()),
            "status": status,
            "q": q,
            "to_fix": mine.filter(status=S.REJECTED).count()
            + mine.filter(status=S.PROPOSED).exclude(status_reason="").count(),
        },
    )


def _save_photos(request, product, errors):
    files = request.FILES.getlist("photos")
    existing = product.images.count() if product.pk else 0
    if existing + len(files) > MAX_PHOTOS:
        errors.append(f"{MAX_PHOTOS} photos au maximum.")
        return []
    converted = []
    for f in files:
        try:
            converted.append(to_webp(f))
        except ValidationError as exc:
            errors.extend(exc.messages)
    return converted


@manager_required
def product_form(request, pk=None):
    product = (
        get_object_or_404(Product, pk=pk, supplier=request.user) if pk else Product(supplier=request.user)
    )
    if pk and product.status not in EDITABLE:
        return redirect("manager:detail", pk=pk)
    form = ProductForm(request.POST or None, instance=product)
    formset = VariantFormSet(request.POST or None, instance=product, prefix="v")
    errors = []
    if request.method == "POST":
        photos = _save_photos(request, product, errors)
        has_photo = bool(photos) or (product.pk and product.images.exists())
        if not has_photo:
            errors.append("Ajoutez au moins une vraie photo du produit.")
        if form.is_valid() and formset.is_valid() and not errors:
            with transaction.atomic():
                is_new = product.pk is None
                product = form.save()
                formset.instance = product
                formset.save()
                start = product.images.count()
                for i, content in enumerate(photos):
                    ProductImage.objects.create(product=product, image=content, position=start + i)
                if is_new:
                    ProductStatusLog.objects.create(
                        product=product, to_status=product.status, changed_by=request.user
                    )
                elif product.status == S.REJECTED:
                    change_status(product, S.PROPOSED, by=request.user)
                elif product.status_reason:
                    # Fiche renvoyée par l'administrateur puis corrigée : elle n'est plus « à revoir ».
                    product.status_reason = ""
                    product.save(update_fields=["status_reason", "updated_at"])
            messages.success(request, "Fiche enregistrée et envoyée à l'administrateur pour vérification.")
            return redirect("manager:detail", pk=product.pk)
    return render(
        request,
        "gestionnaire/product_form.html",
        {"form": form, "formset": formset, "product": product, "errors": errors, "max_photos": MAX_PHOTOS},
    )


@manager_required
def product_detail(request, pk):
    product = get_object_or_404(
        Product.objects.prefetch_related("images", "variants", "status_logs"), pk=pk, supplier=request.user
    )
    _decorate([product])
    history = [{"log": log, "label": STATUS_LABELS[S(log.to_status)]} for log in product.status_logs.all()]
    return render(request, "gestionnaire/product_detail.html", {"product": product, "history": history})


@manager_required
@require_POST
def delete_photo(request, pk, image_id):
    product = get_object_or_404(Product, pk=pk, supplier=request.user, status__in=EDITABLE)
    image = get_object_or_404(ProductImage, pk=image_id, product=product)
    image.image.delete(save=False)
    image.delete()
    return redirect("manager:edit", pk=pk)


@manager_required
@require_POST
def update_stock(request, pk):
    product = get_object_or_404(Product, pk=pk, supplier=request.user)
    try:
        stock = int(request.POST.get("stock", ""))
        if stock < 0:
            raise ValueError
    except ValueError:
        if request.htmx:
            # Affiché à côté du champ (htmx remplace aussi les réponses 400, voir base.html).
            return HttpResponse(
                format_html('<span class="bad with-icon">{}Stock invalide</span>', icon("xmark", "icon-sm")),
                status=400,
            )
        return HttpResponse("Stock invalide", status=400)
    product.stock = stock
    product.save(update_fields=["stock", "updated_at"])
    if request.htmx:
        return HttpResponse(
            format_html('<span class="good with-icon">{}Enregistré</span>', icon("check", "icon-sm"))
        )
    messages.success(request, "Stock mis à jour.")
    back = request.POST.get("back")
    if back and url_has_allowed_host_and_scheme(back, {request.get_host()}, request.is_secure()):
        return redirect(back)
    return redirect("manager:dashboard")


@manager_required
@require_POST
def report_out_of_stock(request, pk):
    """Rupture : le produit publié est suspendu, l'administrateur est prévenu par l'historique."""
    product = get_object_or_404(Product, pk=pk, supplier=request.user, status=S.PUBLISHED)
    product.stock = 0
    product.save(update_fields=["stock", "updated_at"])
    try:
        change_status(product, S.SUSPENDED, by=request.user, note="Rupture signalée par le gestionnaire")
    except TransitionError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "Produit suspendu, l'administrateur est prévenu.")
    return redirect("manager:detail", pk=pk)


@manager_required
def import_excel(request):
    form = ImportForm(request.POST or None, request.FILES or None)
    errors = []
    if request.method == "POST" and form.is_valid():
        try:
            created = excel.import_products(form.cleaned_data["file"], request.user)
        except excel.ImportError_ as exc:
            errors = exc.errors
        else:
            messages.success(
                request,
                f"{len(created)} produit(s) importé(s). Ajoutez maintenant les photos de chacun.",
            )
            return redirect(f"{reverse('manager:dashboard')}?status={S.PROPOSED}")
    return render(
        request, "gestionnaire/import.html", {"form": form, "errors": errors[:50], "more": len(errors) > 50}
    )


@manager_required
def excel_template(request):
    response = HttpResponse(
        excel.template_workbook(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = 'attachment; filename="modele-produits.xlsx"'
    return response
