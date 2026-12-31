"""Espace fournisseur : colis des missions achetées (RG-EXP-01).

Le fournisseur ne voit que ses colis, sans aucune donnée client (RG-ACC-02) : un colis d'un
autre fournisseur donne 404.
"""

from django.contrib import messages
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.achats.entreprise import serve_file
from apps.comptes.acces import supplier_required

from . import services
from .models import Parcel, ParcelPhoto


def _mine(request, pk):
    return get_object_or_404(Parcel.objects.select_related("shipment"), pk=pk, supplier=request.user)


@supplier_required
def parcels(request):
    return render(
        request,
        "fournisseur/colis.html",
        {
            "to_pack": services.lines_to_pack(request.user),
            "parcels": Parcel.objects.filter(supplier=request.user)
            .select_related("shipment")
            .prefetch_related("items__mission_line", "photos")[:50],
        },
    )


@require_POST
@supplier_required
def parcel_create(request):
    quantities = {
        key.removeprefix("qty-"): value.strip()
        for key, value in request.POST.items()
        if key.startswith("qty-") and value.strip()
    }
    try:
        for value in quantities.values():
            int(value)
        parcel = services.create_parcel(
            request.user,
            supplier=request.user,
            quantities=quantities,
            weight_kg=request.POST.get("weight_kg"),
            length_cm=request.POST.get("length_cm"),
            width_cm=request.POST.get("width_cm"),
            height_cm=request.POST.get("height_cm"),
        )
    except ValueError:
        messages.error(request, _("Quantité invalide : indiquez un nombre entier de pièces."))
    except services.ShipmentError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(
            request, _("Colis %(number)s créé : ajoutez au moins une photo.") % {"number": parcel.number}
        )
        return redirect("supplier:parcel", pk=parcel.pk)
    return redirect("supplier:parcels")


@supplier_required
def parcel_detail(request, pk):
    parcel = _mine(request, pk)
    return render(
        request,
        "fournisseur/colis_detail.html",
        {
            "parcel": parcel,
            "items": parcel.items.select_related("mission_line"),
            "photos": parcel.photos.all(),
        },
    )


@require_POST
@supplier_required
def parcel_action(request, pk):
    parcel = _mine(request, pk)
    action = request.POST.get("action")
    try:
        if action == "photo":
            upload = request.FILES.get("file")
            if upload is None:
                messages.error(request, _("Choisissez la photo à envoyer."))
            else:
                services.add_parcel_photo(parcel, request.user, upload)
                messages.success(request, _("Photo ajoutée."))
        elif action == "supprimer":
            services.delete_parcel(parcel, request.user)
            messages.info(request, _("Colis supprimé : ses pièces sont de nouveau à mettre en colis."))
            return redirect("supplier:parcels")
        else:
            raise Http404
    except services.ShipmentError as exc:
        messages.error(request, str(exc))
    return redirect("supplier:parcel", pk=parcel.pk)


@supplier_required
def parcel_photo(request, pk, photo_id):
    parcel = _mine(request, pk)
    return serve_file(get_object_or_404(ParcelPhoto, pk=photo_id, parcel=parcel).file)
