"""En-têtes de sécurité HTTP ajoutés à toutes les réponses.

Content-Security-Policy : scripts uniquement servis par le site (HTMX compris, plus
aucun CDN), aucun script en ligne, pas de plugin, pas d'intégration dans un cadre.
Les styles en ligne restent permis (attributs style="…" des templates et de l'admin).
"""

from urllib.parse import urlsplit

from django.conf import settings
from django.core.files.storage import default_storage


def _origin(url: str) -> str | None:
    parts = urlsplit(url or "")
    return f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else None


def build_csp() -> str:
    # Photos servies depuis S3/MinIO en production : leur origine doit être autorisée. On la
    # demande au stockage lui-même, car MEDIA_URL ne décrit que le stockage local.
    urls = (default_storage.url("photo.webp"), settings.MEDIA_URL, settings.STATIC_URL)
    media = " ".join(sorted(filter(None, {_origin(url) for url in urls})))
    directives = {
        "default-src": "'self'",
        "script-src": "'self'",
        "style-src": "'self' 'unsafe-inline'",
        "img-src": f"'self' data: {media}".strip(),
        "font-src": "'self'",
        "connect-src": "'self'",
        "object-src": "'none'",
        "base-uri": "'self'",
        # Après « Payer », le site redirige vers la page de l'agrégateur : Chrome applique
        # form-action à cette redirection.
        "form-action": " ".join(["'self'", *(f"https://{host}" for host in settings.PAYMENT_REDIRECT_HOSTS)]),
        "frame-ancestors": "'none'",
    }
    return "; ".join(f"{k} {v}" for k, v in directives.items())


PERMISSIONS_POLICY = "camera=(), microphone=(), geolocation=(), payment=(), usb=()"


class SecurityHeadersMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response
        self.csp = build_csp()

    def __call__(self, request):
        response = self.get_response(request)
        response.setdefault("Content-Security-Policy", self.csp)
        response.setdefault("Permissions-Policy", PERMISSIONS_POLICY)
        return response
