"""Formats d'affichage partagés : montants, nombres et typographie française.

Un seul endroit pour écrire un montant : le filtre de template |fcfa, le JavaScript (qui
reproduit `nombre`) et les SMS passent tous par ici.
"""

import re

NNBSP = " "  # espace fine insécable : séparateur des milliers, avant ; ! ? et dans « »
NBSP = " "  # espace insécable : avant « FCFA » et « : »


def nombre(value, sep: str = NNBSP) -> str:
    """12500 → « 12 500 » (espace fine insécable entre les milliers)."""
    if value in (None, ""):
        return "—"
    try:
        return f"{int(value):,}".replace(",", sep)
    except (TypeError, ValueError):
        return str(value)


def montant(value) -> str:
    """« 4377.50 » → « 4 377,50 FCFA » : montant au centime (postes d'un calcul de prix)."""
    from decimal import Decimal, InvalidOperation

    if value in (None, ""):
        return "—"
    try:
        amount = Decimal(str(value)).quantize(Decimal("0.01"))
    except InvalidOperation:
        return str(value)
    units, cents = f"{amount:.2f}".split(".")
    sign = "−" if units.startswith("-") else ""
    return f"{sign}{nombre(units.lstrip('-'))},{cents}{NBSP}FCFA"


def fcfa(value) -> str:
    """12500 → « 12 500 FCFA », sans possibilité de retour à la ligne au milieu."""
    if value in (None, ""):
        return "—"
    return f"{nombre(value)}{NBSP}FCFA"


def fcfa_sms(value) -> str:
    """Montant pour SMS : espaces ordinaires (alphabet GSM 7 bits, sinon le SMS coûte double)."""
    return f"{nombre(value, ' ')} FCFA"


_SPACE_BEFORE = re.compile(r"[   ]?([;!?])")
_COLON = re.compile(r"(?<=\S)[   ]?:(?=\s|$)")
_QUOTES_OPEN = re.compile(r"«[   ]?")
_QUOTES_CLOSE = re.compile(r"[   ]?»")
_APOSTROPHE = re.compile(r"(?<=\w)'(?=\w)")
_RANGE = re.compile(r"(?<=\d) ?- ?(?=\d)")


def fr_typo(text: str) -> str:
    """Typographie française d'un texte brut (sans HTML) : espaces insécables, ’ et –.

    « Livraison: 15-23 jours ! » → « Livraison : 15–23 jours ! » avec les bonnes espaces.
    """
    if not text:
        return text
    text = _APOSTROPHE.sub("’", text)
    text = _RANGE.sub("–", text)
    text = _SPACE_BEFORE.sub(NNBSP + r"\1", text)
    text = _COLON.sub(NBSP + ":", text)
    text = _QUOTES_OPEN.sub("«" + NNBSP, text)
    return _QUOTES_CLOSE.sub(NNBSP + "»", text)
