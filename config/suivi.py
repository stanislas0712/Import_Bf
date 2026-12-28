"""Suivi des erreurs en production avec Sentry (cahier v2, § 9 : « Qualité et suivi »).

Actif seulement si SENTRY_DSN est renseigné (réglages de production). Rien de personnel ne part :
ni identité, ni adresse IP, ni cookies, ni corps de requête, ni paramètres d'URL, ni variables
locales des fonctions (où passent codes SMS, téléphones et montants). Les en-têtes envoyés sont
limités à une courte liste, et les numéros de téléphone et codes à 6 chiffres restants dans les
messages sont masqués avant l'envoi.
"""

import re

from django.conf import settings
from django.core.checks import Warning, register

# Téléphone (+226 70 00 00 01, 0022670000001…) puis code SMS ou de remise à 6 chiffres.
_PHONE = re.compile(r"\+?\d[\d .]{6,}\d")
_CODE = re.compile(r"(?<![\w-])\d{6}(?![\w-])")
MASK = "[masqué]"

DATA_COLLECTION = {
    "user_info": False,
    "cookies": {"mode": "off"},
    "http_headers": {"request": {"mode": "allowlist", "terms": ["user-agent", "content-type", "accept"]}},
    "http_bodies": [],
    "url_query_params": {"mode": "off"},
    "database_query_data": False,
    "stack_frame_variables": False,
}


def mask(text):
    if not isinstance(text, str):
        return text
    return _CODE.sub(MASK, _PHONE.sub(MASK, text))


def scrub(event, hint=None):
    """Masque téléphones et codes dans le message, les exceptions et le fil d'Ariane."""
    if "message" in event:
        event["message"] = mask(event["message"])
    logentry = event.get("logentry") or {}
    for key in ("message", "formatted"):
        if key in logentry:
            logentry[key] = mask(logentry[key])
    if "params" in logentry:
        logentry["params"] = [MASK for _ in logentry["params"] or []]
    for exc in (event.get("exception") or {}).get("values") or []:
        exc["value"] = mask(exc.get("value"))
    for crumb in (event.get("breadcrumbs") or {}).get("values") or []:
        crumb["message"] = mask(crumb.get("message"))
        crumb.pop("data", None)
    event.pop("user", None)
    return event


def scrub_breadcrumb(crumb, hint=None):
    crumb["message"] = mask(crumb.get("message"))
    crumb.pop("data", None)
    return crumb


def setup(dsn, *, environment="production", release=None, traces_sample_rate=0.0) -> bool:
    """Démarre Sentry si un DSN est donné ; renvoie vrai s'il est actif."""
    if not dsn:
        return False
    import sentry_sdk

    sentry_sdk.init(
        dsn=dsn,
        environment=environment,
        release=release or None,
        traces_sample_rate=traces_sample_rate,
        data_collection=DATA_COLLECTION,
        max_request_body_size="never",
        before_send=scrub,
        before_breadcrumb=scrub_breadcrumb,
    )
    return True


@register()
def error_tracking(app_configs, **kwargs):
    """Production sans Sentry : les erreurs ne sont vues que dans les journaux du serveur."""
    if not getattr(settings, "IS_PRODUCTION", False) or getattr(settings, "SENTRY_DSN", ""):
        return []
    return [
        Warning(
            "Aucun suivi des erreurs : les pannes ne seront vues que dans les journaux du serveur.",
            hint="SENTRY_DSN (projet Sentry du site)",
            id="suivi.W001",
        )
    ]
