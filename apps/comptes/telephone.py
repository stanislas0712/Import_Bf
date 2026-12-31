"""Numéros de téléphone : Burkina Faso et pays voisins, mobiles réellement attribués.

La vérification s'appuie sur phonenumbers (port Python de libphonenumber de Google) :
indicatif, longueur et préfixes attribués par pays. Un numéro au bon format mais
jamais attribué (ex. ancien plan ivoirien à 8 chiffres) est refusé.
"""

import phonenumbers
from django.conf import settings
from phonenumbers import NumberParseException, PhoneNumberFormat, PhoneNumberType

COUNTRY_NAMES = {
    "BF": "Burkina Faso",
    "CI": "Côte d’Ivoire",
    "ML": "Mali",
    "TG": "Togo",
    "NE": "Niger",
    "BJ": "Bénin",
    "GH": "Ghana",
}
MOBILE_TYPES = {PhoneNumberType.MOBILE, PhoneNumberType.FIXED_LINE_OR_MOBILE}


class PhoneError(ValueError):
    pass


def allowed_regions() -> list[str]:
    return [region.upper() for region in settings.PHONE_ALLOWED_REGIONS]


def phone_countries():
    """Choix du formulaire : (code pays, nom, indicatif)."""
    return [
        (region, COUNTRY_NAMES.get(region, region), f"+{phonenumbers.country_code_for_region(region)}")
        for region in allowed_regions()
    ]


def display_phone(phone: str) -> str:
    """« +22670123456 » → « +226 70 12 34 56 » ; renvoyé tel quel s'il n'est pas reconnu."""
    try:
        number = phonenumbers.parse(phone)
    except NumberParseException:
        return phone
    return phonenumbers.format_number(number, PhoneNumberFormat.INTERNATIONAL)


def normalize_phone(raw: str, region: str | None = None) -> str:
    """Renvoie le numéro au format international (+22670123456) ou lève PhoneError.

    `region` sert pour un numéro tapé sans indicatif (ex. « 70 12 34 56 »).
    """
    regions = allowed_regions()
    region = (region or "").upper()
    if region not in regions:
        region = regions[0]
    raw = (raw or "").strip()
    if raw.startswith("00"):
        raw = "+" + raw[2:]
    try:
        number = phonenumbers.parse(raw, region)
    except NumberParseException as exc:
        raise PhoneError("Numéro de téléphone invalide. Exemple : 70 12 34 56.") from exc
    if not phonenumbers.is_valid_number(number):
        raise PhoneError("Ce numéro n’existe pas. Vérifiez le pays et les chiffres.")
    if phonenumbers.region_code_for_number(number) not in regions:
        names = ", ".join(COUNTRY_NAMES.get(r, r) for r in regions)
        raise PhoneError(f"Nous servons uniquement les numéros de : {names}.")
    if phonenumbers.number_type(number) not in MOBILE_TYPES:
        raise PhoneError("Indiquez un numéro de mobile : le code est envoyé par SMS.")
    return phonenumbers.format_number(number, PhoneNumberFormat.E164)
