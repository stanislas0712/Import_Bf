"""Espace entreprise : paramètres de prix datés et simulation (cahier v2, § 5 et § 8).

RG-PRX-01 : un paramètre n'est jamais écrasé ; chaque enregistrement ajoute une version datée,
qui recalcule le catalogue (RG-PRX-02 : au-delà du seuil, le nouveau prix attend une validation).

Droits : voir et simuler `backoffice.view_pricingsettings` ; ajouter une version
`backoffice.add_<modèle>` (domaine « prix » en écriture : Responsable commercial, Administration).
"""

from decimal import Decimal

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.forms.models import model_to_dict
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render

from apps.catalogue.models import Category
from apps.catalogue.pricing import PricingContext, PricingError, compute_price
from apps.comptes.acces import company_required
from apps.journal import services as journal

from .models import DeliveryZone, DutyRate, ExchangeRate, FreightMode, FreightRate, HSCode, PricingSettings

META = {"id", "created_at", "created_by", "note"}


def _version_fields(model):
    """Champs saisis d'une version (liste explicite : rien d'autre ne peut être posté)."""
    return [f.name for f in model._meta.concrete_fields if f.editable and f.name not in META] + ["note"]


def _styled(form):
    for field in form.fields.values():
        if not isinstance(field.widget, forms.CheckboxInput):
            field.widget.attrs.setdefault("class", "field")
    return form


class VersionForm(forms.ModelForm):
    """Nouvelle version d'un paramètre : le motif est obligatoire (historique lisible)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["note"].required = True
        self.fields["note"].label = "Motif du changement"
        _styled(self)


class SettingsForm(VersionForm):
    class Meta:
        model = PricingSettings
        fields = _version_fields(PricingSettings)


class RateForm(VersionForm):
    class Meta:
        model = ExchangeRate
        fields = ["cny_to_xof", "source", "note"]


class FreightForm(VersionForm):
    class Meta:
        model = FreightRate
        fields = _version_fields(FreightRate)


class DutyForm(VersionForm):
    class Meta:
        model = DutyRate
        fields = ["hs_code", "rate", "source", "note"]


class HSCodeForm(forms.ModelForm):
    rate = forms.DecimalField(
        label="Droits et taxes (fraction de la valeur en douane)",
        min_value=0,
        max_value=5,
        max_digits=5,
        decimal_places=4,
        help_text="0,30 = 30 %. D'après le transitaire.",
    )
    source = forms.CharField(label="Source", max_length=100, required=False)

    class Meta:
        model = HSCode
        fields = ["code", "label"]
        labels = {"code": "Code SH", "label": "Désignation"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _styled(self)


class ZoneForm(forms.ModelForm):
    """Zone de livraison (RG-PRX-07) : ses frais sont copiés dans chaque commande, la modifier
    ne change aucun montant déjà figé."""

    class Meta:
        model = DeliveryZone
        fields = ["name", "fee_xof", "is_active", "position"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _styled(self)


class SimulationForm(forms.Form):
    price_cny = forms.DecimalField(label="Prix d'achat (CNY)", min_value=0, max_digits=10, decimal_places=2)
    weight_kg = forms.DecimalField(
        label="Poids d'une unité (kg)", min_value=0, max_digits=8, decimal_places=3
    )
    length_cm = forms.DecimalField(label="Longueur (cm)", min_value=0, required=False)
    width_cm = forms.DecimalField(label="Largeur (cm)", min_value=0, required=False)
    height_cm = forms.DecimalField(label="Hauteur (cm)", min_value=0, required=False)
    hs_code = forms.ModelChoiceField(
        label="Code SH",
        queryset=HSCode.objects.all(),
        required=False,
        empty_label="Sans code SH (estimation)",
    )
    category = forms.ModelChoiceField(
        label="Catégorie (marge)", queryset=Category.objects.filter(is_active=True), required=False
    )
    china_transport_cny = forms.DecimalField(
        label="Transport intérieur en Chine (CNY)",
        min_value=0,
        required=False,
        help_text="Vide : valeur par défaut.",
    )
    mode = forms.ChoiceField(label="Fret", choices=FreightMode.choices, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _styled(self)


FORMS = {
    "parametres": (SettingsForm, "backoffice.add_pricingsettings", "Paramètres enregistrés"),
    "taux": (RateForm, "backoffice.add_exchangerate", "Taux de change enregistré"),
    "fret": (FreightForm, "backoffice.add_freightrate", "Tarif de fret enregistré"),
    "douane": (DutyForm, "backoffice.add_dutyrate", "Taux de douane enregistré"),
}


def _initial(model, **filters):
    current = model.current(**filters)
    return {k: v for k, v in model_to_dict(current).items() if k not in META} if current else {}


def _hs_codes():
    codes = list(HSCode.objects.prefetch_related("duty_rates"))
    for hs in codes:
        hs.current = max(hs.duty_rates.all(), key=lambda d: (d.created_at, d.pk), default=None)
    return codes


def _settings_fields(settings):
    """Paramètres en vigueur, lisibles : taux en %, montants en FCFA, durées en clair."""
    from apps.catalogue.formats import fcfa
    from apps.catalogue.templatetags.store import num, pct

    if settings is None:
        return []
    rows = []
    for field in PricingSettings._meta.concrete_fields:
        if field.name in META:
            continue
        value = getattr(settings, field.name)
        if getattr(field, "decimal_places", None) == 4:  # fractions : 0,05 = 5 %
            shown = pct(value)
        elif field.name.endswith("_xof"):
            shown = fcfa(value) if not isinstance(value, Decimal) else f"{num(value)}\u00a0FCFA"
        elif field.choices:
            shown = getattr(settings, f"get_{field.name}_display")()
        elif field.name.endswith("_cny"):
            shown = f"{num(value)} CNY"
        elif isinstance(value, Decimal):
            shown = num(value)
        else:
            shown = value
        rows.append((field.verbose_name, shown))
    return rows


@company_required("backoffice.view_pricingsettings")
def settings_page(request):
    forms_ = {
        "parametres": SettingsForm(initial=_initial(PricingSettings), prefix="parametres"),
        "taux": RateForm(initial=_initial(ExchangeRate), prefix="taux"),
        "fret": FreightForm(initial=_initial(FreightRate, mode=FreightMode.AIR), prefix="fret"),
        "douane": DutyForm(prefix="douane"),
        "code_sh": HSCodeForm(prefix="code_sh"),
        "zone": ZoneForm(prefix="zone"),
    }
    if request.method == "POST":
        kind = request.POST.get("kind", "")
        if kind == "zone":
            zone = None
            if request.POST.get("zone_id"):
                zone = get_object_or_404(DeliveryZone, pk=request.POST["zone_id"])
            if not request.user.has_perm(
                "backoffice.change_deliveryzone" if zone else "backoffice.add_deliveryzone"
            ):
                raise PermissionDenied
            before = model_to_dict(zone, fields=ZoneForm.Meta.fields) if zone else {}
            form = ZoneForm(request.POST, instance=zone, prefix="zone")
            if form.is_valid():
                zone = form.save()
                journal.record(
                    journal.Action.PRICING_SETTING,
                    actor=request.user,
                    obj=zone,
                    changes=journal.diff(before, model_to_dict(zone, fields=ZoneForm.Meta.fields)),
                    note="Zone de livraison",
                )
                messages.success(
                    request, f"Zone « {zone} » enregistrée. Les commandes déjà passées gardent leurs frais."
                )
                return redirect("company:pricing")
            forms_["zone"] = form
        elif kind == "code_sh":
            if not request.user.has_perm("backoffice.add_hscode"):
                raise PermissionDenied
            form = HSCodeForm(request.POST, prefix="code_sh")
            if form.is_valid():
                with transaction.atomic():
                    hs = form.save()
                    DutyRate.objects.create(
                        hs_code=hs,
                        rate=form.cleaned_data["rate"],
                        source=form.cleaned_data["source"],
                        created_by=request.user,
                        note="Création du code SH",
                    )
                messages.success(request, f"Code SH {hs.code} ajouté avec son taux.")
                return redirect("company:pricing")
            forms_["code_sh"] = form
        elif kind in FORMS:
            form_class, perm, done = FORMS[kind]
            if not request.user.has_perm(perm):
                raise PermissionDenied
            form = form_class(request.POST, prefix=kind)
            if form.is_valid():
                version = form.save(commit=False)
                version.created_by = request.user
                version.save()  # ajout d'une version : jamais de modification (RG-PRX-01)
                messages.success(
                    request,
                    f"{done}. Le catalogue est recalculé ; les fortes variations attendent votre validation.",
                )
                return redirect("company:pricing")
            forms_[kind] = form
        else:
            raise Http404
    return render(
        request,
        "entreprise/prix.html",
        {
            "forms": forms_,
            "settings": PricingSettings.current(),
            "settings_history": PricingSettings.objects.select_related("created_by")[:10],
            "rate": ExchangeRate.current(),
            "rate_history": ExchangeRate.objects.select_related("created_by")[:10],
            "freight": [FreightRate.current(mode=mode) for mode in FreightMode.values],
            "hs_codes": _hs_codes(),
            "zones": DeliveryZone.objects.all(),
            "settings_fields": _settings_fields(PricingSettings.current()),
        },
    )


@company_required("backoffice.view_pricingsettings")
def simulation(request):
    form = SimulationForm(request.GET or None)
    result, error = None, None
    if form.is_valid():
        data = form.cleaned_data
        try:
            result = compute_price(
                price_cny=data["price_cny"],
                weight_kg=data["weight_kg"],
                dimensions_cm=(data["length_cm"], data["width_cm"], data["height_cm"]),
                category=data["category"],
                ctx=PricingContext.load(),
                mode=data["mode"] or None,
                hs_code=data["hs_code"].code if data["hs_code"] else "",
                china_transport_cny=data["china_transport_cny"],
            )
        except PricingError as exc:
            error = str(exc)
    return render(
        request,
        "entreprise/simulation.html",
        {"form": form, "result": result, "error": error, "zero": Decimal("0")},
    )
