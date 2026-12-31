"""Réglages de production (Render : voir render.yaml et docs/deploiement-render.md)."""

from django.core.exceptions import ImproperlyConfigured

from .base import *  # noqa: F401,F403
from .base import MIDDLEWARE, SITE_NAME, env

DEBUG = False
IS_PRODUCTION = True  # contrôles de démarrage (apps/paiements/checks.py)
CINETPAY_MODE = env("CINETPAY_MODE", default="live")
OTP_SHOW_CODE = False  # jamais de code SMS affiché à l'écran en production

# Paiements réels : l'agrégateur simulé n'est jamais disponible en production.
PAYMENT_PROVIDER = env("PAYMENT_PROVIDER", default="cinetpay")
if PAYMENT_PROVIDER == "simulated":
    raise ImproperlyConfigured("PAYMENT_PROVIDER=simulated est interdit en production.")

# SMS réels : avec la passerelle « console », aucun client ne recevrait son code de connexion.
SMS_GATEWAY = env("SMS_GATEWAY", default="orange")
if SMS_GATEWAY == "console":
    raise ImproperlyConfigured("SMS_GATEWAY=console est interdit en production.")

# HTTPS partout (Nginx termine TLS et transmet X-Forwarded-Proto).
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = True
# Contrôle de santé de l'hébergeur, fait en HTTP sur le réseau interne : réponse 200 directe.
SECURE_REDIRECT_EXEMPT = [r"^health/$"]
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_HSTS_SECONDS = 60 * 60 * 24 * 30
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_CONTENT_TYPE_NOSNIFF = True
CSRF_TRUSTED_ORIGINS = env.list("DJANGO_CSRF_TRUSTED_ORIGINS", default=[])

# Nginx devant Gunicorn : il doit transmettre
#   proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
NUM_PROXIES = env.int("NUM_PROXIES", default=1)

# Fichiers statiques servis par Django (WhiteNoise, juste après SecurityMiddleware) : pas de Nginx
# sur Render.
MIDDLEWARE = [MIDDLEWARE[0], "whitenoise.middleware.WhiteNoiseMiddleware", *MIDDLEWARE[1:]]

# Stockage objets S3 / MinIO.
# Photos produits : publiques. Factures et documents de douane : privés,
# servis par URL signée à durée limitée (voir STORAGES["private"]).
_S3_OPTIONS = {
    "access_key": env("S3_ACCESS_KEY"),
    "secret_key": env("S3_SECRET_KEY"),
    "endpoint_url": env("S3_ENDPOINT_URL", default=None),
    "region_name": env("S3_REGION", default=None),
}
STORAGES = {
    "default": {
        "BACKEND": "storages.backends.s3.S3Storage",
        "OPTIONS": {
            **_S3_OPTIONS,
            "bucket_name": env("S3_PUBLIC_BUCKET"),
            "querystring_auth": False,
            "default_acl": None,
            # Domaine public des photos, si S3_ENDPOINT_URL est une adresse interne (ex. http://minio:9000).
            "custom_domain": env("S3_PUBLIC_DOMAIN", default=None),
        },
    },
    "private": {
        "BACKEND": "storages.backends.s3.S3Storage",
        "OPTIONS": {
            **_S3_OPTIONS,
            "bucket_name": env("S3_PRIVATE_BUCKET"),
            "querystring_auth": True,
            "querystring_expire": 600,
        },
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
    # Sauvegardes : un bucket à part, idéalement chez un autre fournisseur ou sur un autre compte,
    # avec des identifiants dédiés (écriture et lecture, pas de suppression si possible) et le
    # versionnage activé. Une panne ou une fuite des identifiants du site n'atteint pas les copies.
    "backups": {
        "BACKEND": "storages.backends.s3.S3Storage",
        "OPTIONS": {
            "access_key": env("BACKUP_S3_ACCESS_KEY", default=_S3_OPTIONS["access_key"]),
            "secret_key": env("BACKUP_S3_SECRET_KEY", default=_S3_OPTIONS["secret_key"]),
            "endpoint_url": env("BACKUP_S3_ENDPOINT_URL", default=_S3_OPTIONS["endpoint_url"]),
            "region_name": env("BACKUP_S3_REGION", default=_S3_OPTIONS["region_name"]),
            "bucket_name": env("BACKUP_S3_BUCKET", default=""),
            "querystring_auth": True,
            "default_acl": None,
            "file_overwrite": True,
        },
    },
}

EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
EMAIL_HOST = env("EMAIL_HOST", default="")
EMAIL_PORT = env.int("EMAIL_PORT", default=587)
EMAIL_HOST_USER = env("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", default="")
EMAIL_USE_TLS = True
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default=f"{SITE_NAME} <ne-pas-repondre@localhost>")
SERVER_EMAIL = DEFAULT_FROM_EMAIL

# Suivi des erreurs (Sentry) : actif si SENTRY_DSN est renseigné, sans données personnelles
# (config/suivi.py). Sans lui, `check --deploy` le signale (suivi.W001).
from config import suivi  # noqa: E402

SENTRY_DSN = env("SENTRY_DSN", default="")
suivi.setup(
    SENTRY_DSN,
    environment=env("SENTRY_ENVIRONMENT", default="production"),
    release=env("SENTRY_RELEASE", default=""),
    # Part des requêtes mesurées (performances) : 0 par défaut, par exemple 0.05 pour 5 %.
    traces_sample_rate=env.float("SENTRY_TRACES_SAMPLE_RATE", default=0.0),
)
