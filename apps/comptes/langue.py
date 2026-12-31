"""Langue des pages et des messages, selon le rôle (cahier v2, § 10).

Clients et entreprise : français. Fournisseur, en Chine : SUPPLIER_LANGUAGE (anglais), quelle
que soit la langue de son navigateur. Les textes source restent en français ; leur traduction
est dans locale/<langue>/LC_MESSAGES/django.po (voir `manage.py compiler_traductions`).
"""

from django.conf import settings
from django.utils import translation


def language_of(user) -> str:
    """Langue dans laquelle on parle à cet utilisateur : pages, e-mails et messages."""
    if user is not None and getattr(user, "is_authenticated", False) and getattr(user, "is_supplier", False):
        return settings.SUPPLIER_LANGUAGE
    return settings.LANGUAGE_CODE


def speaking_to(user):
    """`with speaking_to(user):` rédige un e-mail ou un message dans la langue de son destinataire."""
    return translation.override(language_of(user))


class UserLanguageMiddleware:
    """Après l'authentification : la langue découle du rôle, jamais de l'en-tête Accept-Language."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        language = language_of(getattr(request, "user", None))
        translation.activate(language)
        request.LANGUAGE_CODE = language
        return self.get_response(request)
