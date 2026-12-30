"""Contrôles d'accès des espaces, côté serveur (RG-ACC-05).

- Espace entreprise : comptes « entreprise » et administrateurs ; les autres reçoivent une 404,
  pour ne pas révéler l'existence des pages. Un membre de l'équipe sans le droit demandé reçoit
  une 403 (« demandez ce droit à un administrateur »).
- Utilisateurs, journal d'audit et administration Django : administrateur seul (404 pour les autres, équipe
  comprise), quels que soient les droits ou les fonctions du compte.
- Espace fournisseur : comptes fournisseur seulement (404 pour les autres).

Chaque décorateur marque sa vue (`view.access`) : apps/comptes/tests/test_acces_vues.py vérifie
qu'aucune adresse des espaces n'échappe à un contrôle d'accès.
"""

from functools import wraps

from django.conf import settings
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

        wrapper.access = ("company", perm)
        return wrapper

    return decorator


def is_admin(user) -> bool:
    return user.is_authenticated and user.is_active and user.is_superuser


def admin_required(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not is_admin(request.user):
            raise Http404
        return view(request, *args, **kwargs)

    wrapper.access = ("admin", None)
    return wrapper


class AdminOnlyMiddleware:
    """L'administration Django n'existe que pour l'administrateur.

    Restent ouverts : la connexion, la déconnexion et la double authentification de l'équipe,
    qui vivent sous la même adresse. Second verrou : admin.site.has_permission (config/urls.py).
    """

    OPEN = ("login/", "logout/", "securite/")

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        prefix = f"/{settings.ADMIN_URL}"
        if (
            request.path.startswith(prefix)
            and request.user.is_authenticated
            and not is_admin(request.user)
            and not request.path.startswith(tuple(prefix + path for path in self.OPEN))
        ):
            raise Http404
        return self.get_response(request)


def supplier_required(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        user = request.user
        if not user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not user.is_supplier:
            raise Http404
        return view(request, *args, **kwargs)

    wrapper.access = ("supplier", None)
    return wrapper
