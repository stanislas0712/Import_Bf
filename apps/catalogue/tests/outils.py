"""Outils de test du catalogue."""

from decimal import Decimal


def code_sh_de_test(rate="0.10", code="85183000"):
    """Code SH avec son taux daté : une fiche publiée en a un (cahier v2, RG-PRX-05)."""
    from apps.backoffice.models import DutyRate, HSCode

    hs, _ = HSCode.objects.get_or_create(code=code, defaults={"label": "Code SH de test"})
    if not DutyRate.objects.filter(hs_code=hs).exists():
        DutyRate.objects.create(hs_code=hs, rate=Decimal(rate))
    return hs.code
