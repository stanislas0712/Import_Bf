"""Messages dans l'espace (lot 8) : chacun ne voit que les siens, quel que soit son espace.

Le lien d'un message est un chemin interne : ouvrir un message ne renvoie jamais vers un autre
site, même si une adresse externe s'était glissée dans la base.
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import ngettext
from django.views.decorators.http import require_POST

from .models import Notification

PAGE_SIZE = 30


def _base(user) -> str:
    if user.is_company:
        return "entreprise/base.html"
    if user.is_supplier:
        return "fournisseur/base.html"
    return "base.html"


@login_required
def inbox(request):
    queryset = Notification.objects.filter(user=request.user)
    page = Paginator(queryset, PAGE_SIZE).get_page(request.GET.get("page"))
    return render(
        request,
        "notifications/messages.html",
        {
            "page": page,
            "base_template": _base(request.user),
            "unread": queryset.filter(read_at__isnull=True).count(),
        },
    )


@login_required
def open_message(request, pk):
    message = get_object_or_404(Notification, pk=pk, user=request.user)
    if message.read_at is None:
        message.read_at = timezone.now()
        message.save(update_fields=["read_at"])
    url = message.url
    safe = (
        url.startswith("/")
        and not url.startswith("//")
        and url_has_allowed_host_and_scheme(url, allowed_hosts={request.get_host()})
    )
    return redirect(url if safe else "notifications:inbox")


@require_POST
@login_required
def read_all(request):
    count = Notification.objects.filter(user=request.user, read_at__isnull=True).update(
        read_at=timezone.now()
    )
    if count:
        messages.success(
            request,
            ngettext("%(count)d message marqué comme lu.", "%(count)d messages marqués comme lus.", count)
            % {"count": count},
        )
    return redirect("notifications:inbox")
