"""Espace entreprise : expéditions, colis, douane, réception et livraisons (lot 6).

Droits (domaine « logistique ») : voir `shipments.view_*` ; créer et faire avancer une
expédition, déclarer, réceptionner `shipments.add_` / `change_shipment` ; préparer une
livraison `shipments.add_delivery` / `change_delivery` ; remettre contre le code du client
`orders.peut_remettre`. Chaque refus est vérifié côté serveur.
"""

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.achats.entreprise import serve_file
from apps.backoffice.models import FreightMode
from apps.commandes.models import Order
from apps.comptes.acces import company_required

from . import livraisons, services
from .models import Delivery, Parcel, ParcelPhoto, Shipment

S = Shipment.Status
PAGE_SIZE = 30
VIEW = "shipments.view_shipment"
CHANGE = "shipments.change_shipment"


def _need(request, perm):
    if not request.user.has_perm(perm):
        raise PermissionDenied


# --- Expéditions -------------------------------------------------------------------------------


@company_required(VIEW)
def shipments(request):
    status = request.GET.get("statut", "")
    queryset = Shipment.objects.prefetch_related("parcels")
    if status in S.values:
        queryset = queryset.filter(status=status)
    else:
        status = ""
    return render(
        request,
        "entreprise/expeditions.html",
        {
            "page": Paginator(queryset, PAGE_SIZE).get_page(request.GET.get("page")),
            "status": status,
            "statuses": S.choices,
            "modes": FreightMode.choices,
            "free_parcels": Parcel.objects.filter(shipment=None).select_related("supplier"),
        },
    )


@require_POST
@company_required(VIEW)
def shipment_create(request):
    _need(request, "shipments.add_shipment")
    mode = request.POST.get("mode")
    if mode not in FreightMode.values:
        messages.error(request, "Choisissez le transport : avion ou bateau.")
        return redirect("company:shipments")
    shipment = services.create_shipment(
        request.user,
        mode=mode,
        carrier=request.POST.get("carrier", ""),
        tracking=request.POST.get("tracking", ""),
    )
    messages.success(request, f"Expédition {shipment.number} créée : ajoutez-y les colis prêts.")
    return redirect("company:shipment", pk=shipment.pk)


@company_required(VIEW)
def shipment_detail(request, pk):
    shipment = get_object_or_404(Shipment.objects.select_related("created_by"), pk=pk)
    return render(
        request,
        "entreprise/expedition.html",
        {
            "shipment": shipment,
            "parcels": shipment.parcels.select_related("supplier").prefetch_related("items", "photos"),
            "free_parcels": Parcel.objects.filter(shipment=None).select_related("supplier")
            if shipment.status == S.BUILDING
            else [],
            "next_statuses": [(s, S(s).label) for s in services.TRANSITIONS[S(shipment.status)]],
            "customs": getattr(shipment, "customs", None),
            "events": shipment.events.select_related("by"),
        },
    )


@require_POST
@company_required(VIEW)
def shipment_action(request, pk):
    _need(request, CHANGE)
    shipment = get_object_or_404(Shipment, pk=pk)
    action = request.POST.get("action")
    try:
        if action == "ajouter":
            parcels = Parcel.objects.filter(pk__in=request.POST.getlist("parcels"))
            added = services.add_parcels(shipment, parcels, request.user)
            if added:
                messages.success(request, f"{len(added)} colis ajouté(s).")
            else:
                messages.error(request, "Cochez au moins un colis à ajouter.")
        elif action == "retirer":
            parcel = get_object_or_404(Parcel, pk=request.POST.get("parcel"))
            services.remove_parcel(shipment, parcel, request.user)
            messages.info(request, f"Colis {parcel.number} retiré de l’expédition.")
        elif action == "avancer":
            to_status = request.POST.get("to_status")
            if to_status not in S.values:
                raise Http404
            services.advance(shipment, to_status, request.user, request.POST.get("note", ""))
            messages.success(request, f"Expédition {shipment.number} : « {S(to_status).label} ».")
        elif action == "douane":
            services.declare_customs(
                shipment,
                request.user,
                reference=request.POST.get("reference", ""),
                duties_xof=request.POST.get("duties_xof", ""),
                document=request.FILES.get("document"),
            )
            messages.success(request, "Déclaration en douane enregistrée.")
        elif action == "reception":
            result = services.receive_shipment(
                shipment, request.user, received_parcels=request.POST.getlist("received")
            )
            text = f"Réception enregistrée : {len(result['ready'])} commande(s) prête(s) à livrer."
            if result["missing"]:
                text += f" Colis manquant(s) : {', '.join(result['missing'])}."
            messages.success(request, text)
        else:
            raise Http404
    except services.ShipmentError as exc:
        messages.error(request, str(exc))
    return redirect("company:shipment", pk=shipment.pk)


@company_required("shipments.view_parcel")
def parcel_photo(request, pk, photo_id):
    return serve_file(get_object_or_404(ParcelPhoto, pk=photo_id, parcel_id=pk).file)


@company_required("shipments.view_customsdeclaration")
def customs_document(request, pk):
    shipment = get_object_or_404(Shipment, pk=pk)
    customs = getattr(shipment, "customs", None)
    if customs is None or not customs.document:
        raise Http404
    return serve_file(customs.document)


# --- Livraisons ----------------------------------------------------------------------------------


@company_required("shipments.view_delivery")
def deliveries(request):
    to_deliver = [
        order
        for order in Order.objects.filter(status__in=livraisons.DELIVERABLE_ORDERS).prefetch_related("items")
        if any(livraisons.deliverable(item) for item in order.items.all())
    ]
    open_deliveries = Delivery.objects.exclude(status=Delivery.Status.DELIVERED).select_related("order")
    return render(
        request,
        "entreprise/livraisons.html",
        {"to_deliver": to_deliver, "open_deliveries": open_deliveries},
    )


@company_required("shipments.view_delivery")
def order_deliveries(request, number):
    order = get_object_or_404(Order.objects.select_related("client"), number=number)
    rows = services.order_progress(order)
    for row in rows:
        row["deliverable"] = max(0, row["received"] - row["reserved"])
    return render(
        request,
        "entreprise/livraison.html",
        {
            "order": order,
            "rows": rows,
            "can_create": order.status in livraisons.DELIVERABLE_ORDERS
            and any(r["deliverable"] for r in rows),
            "deliveries": order.deliveries.prefetch_related("items__order_item"),
            "parcels": services.parcels_for_order(order),
        },
    )


@require_POST
@company_required("shipments.view_delivery")
def delivery_create(request, number):
    _need(request, "shipments.add_delivery")
    order = get_object_or_404(Order, number=number)
    quantities = {
        key.removeprefix("qty-"): value for key, value in request.POST.items() if key.startswith("qty-")
    }
    try:
        delivery = livraisons.create_delivery(order, request.user, quantities, request.POST.get("note", ""))
    except livraisons.DeliveryError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(
            request, f"Livraison {delivery.number} préparée : le code est parti par SMS au client."
        )
    return redirect("company:order_deliveries", number=order.number)


@require_POST
@company_required("shipments.view_delivery")
def delivery_action(request, pk):
    delivery = get_object_or_404(Delivery.objects.select_related("order"), pk=pk)
    action = request.POST.get("action")
    try:
        if action == "remettre":
            _need(request, "orders.peut_remettre")
            livraisons.confirm(delivery, request.POST.get("code"), request.user)
            messages.success(request, f"Livraison {delivery.number} remise au client.")
        elif action in ("partir", "echec", "replanifier", "code"):
            _need(request, "shipments.change_delivery")
            if action == "partir":
                livraisons.start(delivery, request.user)
                messages.success(request, "Livraison en cours.")
            elif action == "echec":
                livraisons.fail(delivery, request.user, request.POST.get("note", ""))
                messages.info(request, "Échec enregistré : replanifiez la livraison.")
            elif action == "replanifier":
                livraisons.replan(delivery, request.user)
                messages.success(request, "Livraison replanifiée ; le code reste valable.")
            else:
                livraisons.resend_code(delivery, request.user)
                messages.success(request, "Nouveau code envoyé par SMS au client.")
        else:
            raise Http404
    except livraisons.DeliveryError as exc:
        messages.error(request, str(exc))
    return redirect("company:order_deliveries", number=delivery.order.number)
