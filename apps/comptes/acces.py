"""Contrôles d'accès des espaces, côté serveur (RG-ACC-05).

- Espace entreprise : comptes « entreprise » et administrateurs ; les autres reçoivent une 404,
  pour ne pas révéler l'existence des pages. Un membre de l'équipe sans le droit demandé reçoit
  une 403 (« demandez ce droit à un administrateur »).
- Espace fournisseur : comptes fournisseur seulement (404 pour les autres).
"""

from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.http import Http404


def company_required(perm=None):
    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            user = request.user
            if not user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            if not user.is_company:
                raise Http404
            if perm and not user.has_perm(perm):
                raise PermissionDenied
            return view(request, *args, **kwargs)

        return wrapper

    return decorator


def supplier_required(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        user = request.user
        if not user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not user.is_supplier:
            raise Http404
        return view(request, *args, **kwargs)

    return wrapper
