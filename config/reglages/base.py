"""Réglages communs à tous les environnements.

Les valeurs propres à un environnement viennent des variables d'environnement
(fichier .env en local), lues avec django-environ.
"""

from pathlib import Path

import environ
from celery.schedules import crontab

BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = environ.Env()
environ.Env.read_env(BASE_DIR / ".env")

SECRET_KEY = env("DJANGO_SECRET_KEY")
DEBUG = env.bool("DJANGO_DEBUG", default=False)
ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS", default=[])

# ---------------------------------------------------------------------------
# Applications
# ---------------------------------------------------------------------------
DJANGO_APPS = [
    "jazzmin",  # thème de l'administration : avant django.contrib.admin
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.postgres",
]
THIRD_PARTY_APPS = [
    "rest_framework",
    "django_htmx",
    "storages",
    "axes",
    "django_otp",
    "django_otp.plugins.otp_totp",
]
LOCAL_APPS = [
    "apps.comptes",
    "apps.catalogue",
    "apps.commandes",
    "apps.paiements",
    "apps.sourcing",
    "apps.achats",
    "apps.expeditions",
    "apps.finance",
    "apps.reclamations",
    "apps.gestionnaire",
    "apps.backoffice",
    "apps.journal",
    "apps.notifications",
    "apps.sauvegardes",
    "apps.api",
]
INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "config.securite.SecurityHeadersMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # Langue selon le rôle : anglais pour le fournisseur, français pour les autres (§ 10).
    "apps.comptes.langue.UserLanguageMiddleware",
    # Double authentification de l'équipe : code TOTP exigé pour toute page de l'administration.
    "django_otp.middleware.OTPMiddleware",
    "apps.comptes.deux_facteurs.StaffTwoFactorMiddleware",
    # Administration Django : l'administrateur seul.
    "apps.comptes.acces.AdminOnlyMiddleware",
    "apps.comptes.confidentialite.PrivatePagesMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django_htmx.middleware.HtmxMiddleware",
    # Verrouillage après trop d'échecs de mot de passe : en dernier, comme le demande django-axes.
    "axes.middleware.AxesMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "apps.catalogue.context_processors.storefront",
            ],
        },
    },
]

# ---------------------------------------------------------------------------
# Boutique
# ---------------------------------------------------------------------------
# Nombre de proxys de confiance devant Django (Nginx = 1). Sert à lire la vraie IP
# du visiteur dans X-Forwarded-For pour les limites d'envoi d'OTP et de connexion.
NUM_PROXIES = env.int("NUM_PROXIES", default=0)

SITE_NAME = env("SITE_NAME", default="ImportFaso")
# Livraison locale : frais par zone, réglés dans « Prix et paramètres » (DeliveryZone, RG-PRX-07).
# Vendeur indiqué sur les factures (mentions légales : IFU et RCCM obligatoires en production).
INVOICE_SELLER = {
    "name": env("INVOICE_SELLER_NAME", default=SITE_NAME),
    "address": env("INVOICE_SELLER_ADDRESS", default="Ouagadougou, Burkina Faso"),
    "phone": env("INVOICE_SELLER_PHONE", default=""),
    "email": env("INVOICE_SELLER_EMAIL", default=""),
    "ifu": env("INVOICE_SELLER_IFU", default=""),
    "rccm": env("INVOICE_SELLER_RCCM", default=""),
}
# Durée de validité du code de remise envoyé une fois le solde payé.
HANDOVER_CODE_DAYS = env.int("HANDOVER_CODE_DAYS", default=30)
LOGIN_URL = "accounts:login"
# Lien de vérification de l'e-mail (avant la première commande) et lien « mot de passe oublié ».
EMAIL_VERIFICATION_MAX_AGE = env.int("EMAIL_VERIFICATION_MAX_AGE", default=3 * 86400)
PASSWORD_RESET_TIMEOUT = env.int("PASSWORD_RESET_TIMEOUT", default=2 * 3600)

# Adresse de l'administration. En production, choisir un chemin difficile à deviner
# (ex. « gestion-7f3k2/ ») : les robots qui essaient /admin/ tombent sur une 404.
ADMIN_URL = env("ADMIN_URL", default="admin/")

# ---------------------------------------------------------------------------
# Paiements Mobile Money (Orange Money, Moov Money)
# ---------------------------------------------------------------------------
# « simulated » en développement ; « cinetpay » en production (voir prod.py).
PAYMENT_PROVIDER = env("PAYMENT_PROVIDER", default="simulated")
# Adresse publique du site, pour les adresses de notification et de retour données
# à l'agrégateur (ex. https://importfaso.bf). Obligatoire : jamais déduite de la requête.
SITE_URL = env("SITE_URL", default="")
# Seuls hôtes vers lesquels le client peut être envoyé pour payer.
PAYMENT_REDIRECT_HOSTS = env.list("PAYMENT_REDIRECT_HOSTS", default=["checkout.cinetpay.com"])
# Un paiement resté en attente plus longtemps est déclaré expiré.
PAYMENT_EXPIRY_MINUTES = env.int("PAYMENT_EXPIRY_MINUTES", default=120)
# Notifications de l'agrégateur : adresses autorisées (vide = toutes, la signature et la
# re-vérification par l'API restant obligatoires), débit par IP, seuil d'alerte des signatures
# invalides sur 10 minutes.
PAYMENT_NOTIFY_IPS = env.list("PAYMENT_NOTIFY_IPS", default=[])
PAYMENT_NOTIFY_RATE_PER_MINUTE = env.int("PAYMENT_NOTIFY_RATE_PER_MINUTE", default=60)
PAYMENT_BAD_SIGNATURE_ALERT = env.int("PAYMENT_BAD_SIGNATURE_ALERT", default=5)
# Remboursements, avoirs et encaissements manuels : toujours validés par une seconde personne
# (RG-ACC-04, apps/paiements/operations.py) ; il n'y a plus de seuil ni d'interrupteur.
# Rapprochement quotidien : paiements réussis des N derniers jours revérifiés.
PAYMENT_RECONCILIATION_DAYS = env.int("PAYMENT_RECONCILIATION_DAYS", default=2)
# Tentatives de paiement par commande et par heure (au-delà : refus, contre les abus).
PAYMENT_MAX_ATTEMPTS_PER_HOUR = env.int("PAYMENT_MAX_ATTEMPTS_PER_HOUR", default=5)
# Clés CinetPay : uniquement dans les variables d'environnement, jamais dans le code.
CINETPAY_API_KEY = env("CINETPAY_API_KEY", default="")
CINETPAY_SITE_ID = env("CINETPAY_SITE_ID", default="")
CINETPAY_SECRET_KEY = env("CINETPAY_SECRET_KEY", default="")
CINETPAY_BASE_URL = env("CINETPAY_BASE_URL", default="https://api-checkout.cinetpay.com/v2")
# « live » avec les clés réelles ; « test » avec les clés du compte de test (refusé en production).
CINETPAY_MODE = env("CINETPAY_MODE", default="test")
# Vrai seulement dans prod.py : active les contrôles de démarrage des paiements.
IS_PRODUCTION = False

# ---------------------------------------------------------------------------
# SMS : « console » en développement (journal), « orange » en production
# ---------------------------------------------------------------------------
SMS_GATEWAY = env("SMS_GATEWAY", default="console")
ORANGE_SMS_CLIENT_ID = env("ORANGE_SMS_CLIENT_ID", default="")
ORANGE_SMS_CLIENT_SECRET = env("ORANGE_SMS_CLIENT_SECRET", default="")
ORANGE_SMS_SENDER = env("ORANGE_SMS_SENDER", default="")  # numéro expéditeur, ex. +22600000000
ORANGE_SMS_BASE_URL = env("ORANGE_SMS_BASE_URL", default="https://api.orange.com")

# Administration : connexion par e-mail + mot de passe. La double authentification (code TOTP
# d'une application) est désactivée ; ADMIN_2FA=True la rend obligatoire pour toute l'équipe.
ADMIN_2FA = env.bool("ADMIN_2FA", default=False)
# Équipe : session de 4 heures au plus, puis nouvelle connexion.
STAFF_SESSION_SECONDS = env.int("STAFF_SESSION_SECONDS", default=4 * 3600)
# Nom affiché dans l'application d'authentification du téléphone.
OTP_TOTP_ISSUER = env("SITE_NAME", default="ImportFaso")

# ---------------------------------------------------------------------------
# Connexions par mot de passe (tous les comptes) : django-axes
# ---------------------------------------------------------------------------
AUTHENTICATION_BACKENDS = [
    "axes.backends.AxesStandaloneBackend",
    "apps.comptes.backends.EmailBackend",  # tous les comptes : e-mail + mot de passe
    # Droits par groupes, réservés à l'entreprise et à l'administrateur (connexion SMS, tests).
    "apps.comptes.backends.RoleModelBackend",
]
# 5 échecs pour un même compte depuis une même adresse → 30 minutes de blocage.
# Le couple compte + adresse évite qu'un inconnu bloque un gestionnaire à distance.
AXES_FAILURE_LIMIT = 5
AXES_COOLOFF_TIME = 0.5  # heures
AXES_LOCKOUT_PARAMETERS = [["username", "ip_address"]]
AXES_RESET_ON_SUCCESS = True
# Champ du formulaire de connexion (sinon axes lirait « phone », le champ du modèle,
# et ne relierait jamais les échecs au compte visé).
AXES_USERNAME_FORM_FIELD = "username"
AXES_USE_ATTEMPT_EXPIRATION = True  # les échecs anciens sont oubliés au bout de 30 min
AXES_CLIENT_IP_CALLABLE = "apps.comptes.net.client_ip"
AXES_CLIENT_STR_CALLABLE = "apps.comptes.confidentialite.axes_client_str"
AXES_LOCKOUT_TEMPLATE = "comptes/verrouille.html"
# Confidentialité : pas de registre des connexions réussies (téléphone, adresse, navigateur).
AXES_DISABLE_ACCESS_LOG = True
AXES_VERBOSE = False

# Pays dont les numéros mobiles sont acceptés (connexion, destinataire de commande) :
# Burkina Faso et pays voisins. Codes ISO séparés par des virgules dans .env.
PHONE_ALLOWED_REGIONS = env.list("PHONE_ALLOWED_REGIONS", default=["BF", "CI", "ML", "TG", "NE", "BJ", "GH"])

# Nombre maximal de codes SMS envoyés par heure, tous numéros confondus.
OTP_GLOBAL_HOURLY_MAX = env.int("OTP_GLOBAL_HOURLY_MAX", default=300)

# Affichage du code SMS à l'écran : uniquement en développement (voir dev.py).
OTP_SHOW_CODE = False

# ---------------------------------------------------------------------------
# Base de données : PostgreSQL 16 (recherche plein texte native)
# ---------------------------------------------------------------------------
DATABASES = {"default": env.db("DATABASE_URL")}
DATABASES["default"]["ATOMIC_REQUESTS"] = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ---------------------------------------------------------------------------
# Authentification
# ---------------------------------------------------------------------------
AUTH_USER_MODEL = "accounts.User"

# Argon2 en premier : les nouveaux mots de passe sont hachés avec Argon2.
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# ---------------------------------------------------------------------------
# Langue et fuseau : clients en français, heure de Ouagadougou (UTC+0)
# ---------------------------------------------------------------------------
LANGUAGE_CODE = "fr"
LANGUAGES = [
    ("fr", "Français"),
    ("en", "English"),
    ("zh-hans", "简体中文"),
]
LOCALE_PATHS = [BASE_DIR / "locale"]
# Langue de l'espace fournisseur et des messages qui lui sont envoyés (cahier v2, § 10).
SUPPLIER_LANGUAGE = "en"
TIME_ZONE = "Africa/Ouagadougou"
USE_I18N = True
USE_TZ = True

# ---------------------------------------------------------------------------
# Fichiers statiques et médias
# ---------------------------------------------------------------------------
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]

MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"

# ---------------------------------------------------------------------------
# Django REST Framework
# ---------------------------------------------------------------------------
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 24,
    # Limites par adresse (visiteurs) et par compte : paramètres, à ajuster selon la charge réelle.
    "DEFAULT_THROTTLE_RATES": {
        "anon": env("API_RATE_ANON", default="60/minute"),
        "user": env("API_RATE_USER", default="120/minute"),
    },
    # Pas de page HTML navigable en production : JSON seulement.
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
}

# ---------------------------------------------------------------------------
# Celery + Redis : SMS, taux de change, e-mails, redimensionnement d'images
# ---------------------------------------------------------------------------
REDIS_URL = env("REDIS_URL", default="redis://127.0.0.1:6379/0")
CELERY_BROKER_URL = REDIS_URL
CELERY_RESULT_BACKEND = REDIS_URL
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_ACKS_LATE = True
# Tâches planifiées (processus `celery -A config beat`).
CELERY_BEAT_SCHEDULE = {
    "taux-du-marche-chaque-matin": {
        "task": "apps.backoffice.tasks.fetch_exchange_rate",
        "schedule": crontab(hour=8, minute=0),
    },
    # Paiements restés en attente : vérification auprès de l'agrégateur.
    "paiements-en-attente": {
        "task": "apps.paiements.tasks.reconcile_payments",
        "schedule": crontab(minute="*/5"),
    },
    "rapprochement-des-paiements-chaque-nuit": {
        "task": "apps.paiements.tasks.daily_payment_check",
        "schedule": crontab(hour=4, minute=0),
    },
    # Lots de vente arrivés à leur date de clôture (RG-CMD-01).
    "cloture-des-lots-de-vente": {
        "task": "apps.achats.tasks.close_due_batches",
        "schedule": crontab(minute="*/15"),
    },
    # Commandes non payées dans le délai (24 h par défaut, RG-PAY-04).
    "expiration-des-commandes-non-payees": {
        "task": "apps.paiements.tasks.expire_unpaid_orders",
        "schedule": crontab(minute="*/15"),
    },
    # Commandes livrées sans réclamation dans le délai (7 jours par défaut, RG-CMD-05).
    "cloture-des-commandes-livrees": {
        "task": "apps.reclamations.tasks.complete_delivered_orders",
        "schedule": crontab(minute=30),
    },
    # Devis envoyés dont les 24 h de validité sont passées (RG-DEV-04).
    "expiration-des-devis": {
        "task": "apps.commandes.tasks.expire_quotes",
        "schedule": crontab(minute="*/15"),
    },
    "purge-des-codes-sms-chaque-nuit": {
        "task": "apps.comptes.tasks.purge_otps",
        "schedule": crontab(hour=3, minute=0),
    },
    # Sauvegardes (apps/sauvegardes, docs/sauvegardes.md) : copie chaque nuit, restauration
    # testée chaque dimanche, alerte si la dernière copie réussie est trop ancienne.
    "sauvegarde-chaque-nuit": {
        "task": "backups.nightly",
        "schedule": crontab(hour=2, minute=0),
    },
    "test-de-restauration-chaque-semaine": {
        "task": "backups.verify",
        "schedule": crontab(hour=5, minute=0, day_of_week="sun"),
    },
    "fraicheur-des-sauvegardes": {
        "task": "backups.check_freshness",
        "schedule": crontab(hour=9, minute=0),
    },
}

# ---------------------------------------------------------------------------
# Sauvegardes
# ---------------------------------------------------------------------------
# Clé AES-256 (base64, `manage.py generer_cle_sauvegarde`). Gardée hors du serveur et hors des
# copies : sans elle, aucune restauration. Les anciennes clés ne servent qu'à relire.
BACKUP_ENCRYPTION_KEY = env("BACKUP_ENCRYPTION_KEY", default="")
BACKUP_OLD_ENCRYPTION_KEYS = env.list("BACKUP_OLD_ENCRYPTION_KEYS", default=[])
# Dossier de pg_dump / pg_restore s'ils ne sont pas dans le PATH. Leur version doit être
# supérieure ou égale à celle du serveur PostgreSQL.
BACKUP_PG_BIN_DIR = env("BACKUP_PG_BIN_DIR", default="")
# Serveur où la restauration est testée (défaut : celui de l'application, base temporaire).
BACKUP_VERIFY_DATABASE_URL = env("BACKUP_VERIFY_DATABASE_URL", default="")
BACKUP_DOCUMENT_STORAGES = env.list("BACKUP_DOCUMENT_STORAGES", default=["default", "private"])
BACKUP_KEEP_DAILY = env.int("BACKUP_KEEP_DAILY", default=30)  # cahier v2, § 10 : 30 jours
BACKUP_KEEP_WEEKLY = env.int("BACKUP_KEEP_WEEKLY", default=8)
BACKUP_KEEP_MONTHLY = env.int("BACKUP_KEEP_MONTHLY", default=12)
BACKUP_MAX_AGE_HOURS = env.int("BACKUP_MAX_AGE_HOURS", default=26)
BACKUP_VERIFY_MAX_AGE_DAYS = env.int("BACKUP_VERIFY_MAX_AGE_DAYS", default=8)
BACKUP_TIMEOUT = env.int("BACKUP_TIMEOUT", default=3600)

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": REDIS_URL,
    }
}

# ---------------------------------------------------------------------------
# Journalisation
# ---------------------------------------------------------------------------
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "INFO"},
}

# ---------------------------------------------------------------------------
# Thème de l'administration : Jazzmin (AdminLTE 4, Bootstrap 5, Font Awesome),
# servi par le site : aucun script en ligne ni police externe, compatible avec la CSP.
# ---------------------------------------------------------------------------
JAZZMIN_SETTINGS = {
    "site_title": "Back-office",
    "site_header": SITE_NAME,
    "site_brand": SITE_NAME,
    "site_logo": "images/favicon.svg",
    "login_logo": "images/favicon.svg",
    "site_icon": "images/favicon.svg",
    "site_logo_classes": "",
    "welcome_sign": f"Administration {SITE_NAME}",
    "copyright": SITE_NAME,
    # Recherche des commandes en haut de page : seul modèle commun aux deux rôles de l'équipe.
    "search_model": "orders.Order",
    "topmenu_links": [
        {"name": "Accueil", "url": "admin:index"},
        {"name": "Tableau de bord de l'agence", "url": "tableau_de_bord"},
        {"name": "Voir le site", "url": "/", "new_window": True},
    ],
    "usermenu_links": [{"name": "Voir le site", "url": "/", "new_window": True, "icon": "fas fa-store"}],
    "order_with_respect_to": [
        "orders",
        "payments",
        "catalog",
        "backoffice",
        "accounts",
        "notifications",
        "audit",
        "auth",
        "axes",
    ],
    # La double authentification est désactivée par défaut : ses appareils n'encombrent pas le menu.
    "hide_apps": [] if ADMIN_2FA else ["otp_totp"],
    "icons": {
        "orders.Order": "fas fa-box",
        "orders.Invoice": "fas fa-file-invoice",
        "orders.CreditNote": "fas fa-file-circle-minus",
        "backups.BackupRun": "fas fa-box-archive",
        "payments.Payment": "fas fa-money-bill-wave",
        "payments.PaymentAlert": "fas fa-triangle-exclamation",
        "payments.ManualOperation": "fas fa-hand-holding-dollar",
        "payments.LedgerEntry": "fas fa-book",
        "payments.Credit": "fas fa-ticket",
        "catalog.Product": "fas fa-tag",
        "catalog.Category": "fas fa-folder-tree",
        "backoffice.ExchangeRate": "fas fa-yen-sign",
        "backoffice.ExchangeRateQuote": "fas fa-chart-line",
        "backoffice.FreightRate": "fas fa-plane",
        "backoffice.PricingSettings": "fas fa-sliders",
        "accounts.User": "fas fa-user",
        "auth.Group": "fas fa-users",
        "notifications.SmsLog": "fas fa-comment-sms",
        "audit.AuditLog": "fas fa-clipboard-list",
        "axes.AccessAttempt": "fas fa-user-lock",
        "axes.AccessFailureLog": "fas fa-ban",
        "axes.AccessLog": "fas fa-right-to-bracket",
        "otp_totp.TOTPDevice": "fas fa-mobile-screen",
    },
    # Chiffres de l'agence (encaissements, commandes, alertes) : lien sous « Commandes ».
    "custom_links": {
        "orders": [
            {"name": "Tableau de bord de l'agence", "url": "tableau_de_bord", "icon": "fas fa-gauge-high"}
        ]
    },
    "default_icon_parents": "fas fa-folder",
    "default_icon_children": "fas fa-circle",
    "custom_css": "css/admin.css",
    "related_modal_active": False,  # fenêtres en iframe : interdites par frame-ancestors 'none'
    "use_google_fonts_cdn": False,
    "show_ui_builder": False,
    "language_chooser": False,
    "changeform_format": "horizontal_tabs",
}
JAZZMIN_UI_TWEAKS = {
    "navbar_theme": "auto",
    "sidebar_theme": "dark",
    "default_theme_mode": "light",
    "actions_sticky_top": True,
}
