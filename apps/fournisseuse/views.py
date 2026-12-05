"""Espace fournisseuse (option C du cahier des charges).

Elle propose ses produits (saisie ou import Excel), suit leur statut, met à jour
son stock et signale les ruptures. Elle ne voit ni les clients ni les prix de vente.
"""

from functools import wraps

from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.html import format_html
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from apps.catalogue.images import to_webp
from apps.catalogue.models import Product, ProductImage, ProductStatusLog
from apps.catalogue.services import TransitionError, change_status
from apps.catalogue.templatetags.store import icon
from apps.comptes.models import User
from apps.comptes.net import client_ip

from . import excel
from .forms import MAX_PHOTOS, ImportForm, ProductForm, SupplierLoginForm, VariantFormSet

S = Product.Status

# Libellés vus par la fournisseuse : « Prix calculé » devient « Approuvé » (elle ne voit pas le prix).
STATUS_LABELS = {
    S.PROPOSED: ("Submitted", "已提交"),
    S.IN_REVIEW: ("In review", "审核中"),
    S.PRICED: ("Approved", "已批准"),
    S.PUBLISHED: ("Online", "已上架"),
    S.SUSPENDED: ("Suspended", "已暂停"),
    S.REJECTED: ("Rejected", "已拒绝"),
}
EDITABLE = (S.PROPOSED, S.REJECTED)

LOGIN_MAX_FAILURES = 5
LOGIN_WINDOW = 15 * 60


def supplier_required(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        user = request.user
        if not user.is_authenticated:
            return redirect(f"{reverse('supplier:login')}?next={request.path}")
        if user.role != User.Role.SUPPLIER:
            return HttpResponse("Réservé à la fournisseuse partenaire.", status=403)
        return view(request, *args, **kwargs)

    return wrapper


class SupplierLoginView(auth_views.LoginView):
    """Connexion par téléphone + mot de passe, avec blocage après trop d'échecs."""

    template_name = "fournisseuse/login.html"
    authentication_form = SupplierLoginForm

    def dispatch(self, request, *args, **kwargs):
        # Seule une fournisseuse déjà connectée est renvoyée vers son tableau de bord ;
        # un client connecté peut se connecter ici avec le compte fournisseuse.
        if request.user.is_authenticated and request.user.role == User.Role.SUPPLIER:
            return redirect("supplier:dashboard")
        return super().dispatch(request, *args, **kwargs)

    def _key(self):
        username = (self.request.POST.get("username") or "").strip()
        return f"supplier-login:{client_ip(self.request)}:{username}"

    def post(self, request, *args, **kwargs):
        if cache.get(self._key(), 0) >= LOGIN_MAX_FAILURES:
            form = self.get_form()
            form.errors.clear()
            form.add_error(
                None, "Too many attempts, try again in 15 minutes. · 尝试次数过多，请 15 分钟后再试。"
            )
            return self.form_invalid(form)
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        if self.request.method == "POST":
            key = self._key()
            cache.add(key, 0, LOGIN_WINDOW)
            try:
                cache.incr(key)
            except ValueError:
                cache.set(key, 1, LOGIN_WINDOW)
        return super().form_invalid(form)

    def form_valid(self, form):
        cache.delete(self._key())
        return super().form_valid(form)

    def get_default_redirect_url(self):
        return reverse("supplier:dashboard")


def _decorate(products):
    for product in products:
        product.label_en, product.label_zh = STATUS_LABELS[S(product.status)]
        imgs = list(product.images.all())
        product.cover = imgs[0] if imgs else None
        product.editable = product.status in EDITABLE
    return products


@supplier_required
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
        {"value": s.value, "en": en, "zh": zh, "count": counts.get(s.value, 0)}
        for s, (en, zh) in STATUS_LABELS.items()
    ]
    return render(
        request,
        "fournisseuse/dashboard.html",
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
        errors.append(f"{MAX_PHOTOS} photos maximum. · 最多 {MAX_PHOTOS} 张照片。")
        return []
    converted = []
    for f in files:
        try:
            converted.append(to_webp(f))
        except ValidationError as exc:
            errors.extend(exc.messages)
    return converted


@supplier_required
def product_form(request, pk=None):
    product = (
        get_object_or_404(Product, pk=pk, supplier=request.user) if pk else Product(supplier=request.user)
    )
    if pk and product.status not in EDITABLE:
        return redirect("supplier:detail", pk=pk)
    form = ProductForm(request.POST or None, instance=product)
    formset = VariantFormSet(request.POST or None, instance=product, prefix="v")
    errors = []
    if request.method == "POST":
        photos = _save_photos(request, product, errors)
        has_photo = bool(photos) or (product.pk and product.images.exists())
        if not has_photo:
            errors.append("Add at least one real photo. · 请至少上传一张实拍照片。")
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
            messages.success(request, "Saved and sent to the agency. · 已保存并提交给代理。")
            return redirect("supplier:detail", pk=product.pk)
    return render(
        request,
        "fournisseuse/product_form.html",
        {"form": form, "formset": formset, "product": product, "errors": errors, "max_photos": MAX_PHOTOS},
    )


@supplier_required
def product_detail(request, pk):
    product = get_object_or_404(
        Product.objects.prefetch_related("images", "variants", "status_logs"), pk=pk, supplier=request.user
    )
    _decorate([product])
    history = [{"log": log, "label": STATUS_LABELS[S(log.to_status)]} for log in product.status_logs.all()]
    return render(request, "fournisseuse/product_detail.html", {"product": product, "history": history})


@supplier_required
@require_POST
def delete_photo(request, pk, image_id):
    product = get_object_or_404(Product, pk=pk, supplier=request.user, status__in=EDITABLE)
    image = get_object_or_404(ProductImage, pk=image_id, product=product)
    image.image.delete(save=False)
    image.delete()
    return redirect("supplier:edit", pk=pk)


@supplier_required
@require_POST
def update_stock(request, pk):
    product = get_object_or_404(Product, pk=pk, supplier=request.user)
    try:
        stock = int(request.POST.get("stock", ""))
        if stock < 0:
            raise ValueError
    except ValueError:
        return HttpResponse("Invalid stock · 库存无效", status=400)
    product.stock = stock
    product.save(update_fields=["stock", "updated_at"])
    if request.htmx:
        return HttpResponse(
            format_html('<span class="good with-icon">{}Saved · 已保存</span>', icon("check", "icon-sm"))
        )
    messages.success(request, "Stock updated. · 库存已更新。")
    back = request.POST.get("back")
    if back and url_has_allowed_host_and_scheme(back, {request.get_host()}, request.is_secure()):
        return redirect(back)
    return redirect("supplier:dashboard")


@supplier_required
@require_POST
def report_out_of_stock(request, pk):
    """Rupture : le produit publié est suspendu, l'agence est prévenue par l'historique."""
    product = get_object_or_404(Product, pk=pk, supplier=request.user, status=S.PUBLISHED)
    product.stock = 0
    product.save(update_fields=["stock", "updated_at"])
    try:
        change_status(product, S.SUSPENDED, by=request.user, note="Rupture signalée par la fournisseuse")
    except TransitionError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "Product suspended, the agency is informed. · 产品已暂停，已通知代理。")
    return redirect("supplier:detail", pk=pk)


@supplier_required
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
                f"{len(created)} products imported. Add photos to each one. "
                f"· 已导入 {len(created)} 个产品，请为每个产品添加照片。",
            )
            return redirect(f"{reverse('supplier:dashboard')}?status={S.PROPOSED}")
    return render(
        request, "fournisseuse/import.html", {"form": form, "errors": errors[:50], "more": len(errors) > 50}
    )


@supplier_required
def excel_template(request):
    response = HttpResponse(
        excel.template_workbook(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = 'attachment; filename="products-template.xlsx"'
    return response
