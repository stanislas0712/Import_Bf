from decimal import Decimal

import pytest

from apps.backoffice.models import FreightMode, FreightRate
from apps.catalogue.models import Category
from apps.catalogue.pricing import PricingContext, PricingError, compute_price, freight_per_unit


def _price(category, ctx, **kwargs):
    params = {"price_cny": Decimal("100"), "weight_kg": Decimal("0.5"), "dimensions_cm": (20, 15, 10)}
    params.update(kwargs)
    return compute_price(category=category, ctx=ctx, **params)


@pytest.mark.django_db
def test_formula_matches_hand_calculation(pricing_params, category):
    """Calcul poste par poste du cahier v2, § 5 (la formule de la v1 taxait aussi commission et
    transfert ; la v2 taxe la valeur en douane). Sans code SH : taux estimé de 10 %, prix non définitif.

    marchandise = 100 × 85 = 8 500 ; commission 5 % = 425 ; transfert 2 % × 8 925 = 178,50
    fret        = max(0,5 kg ; 3 000 cm³ / 6 000 = 0,5 kg) × 6 000 = 3 000
    droits      = (8 500 + 3 000) × 10 % = 1 150
    coût        = 8 500 + 425 + 178,50 + 3 000 + 1 150 = 13 253,50 → 13 254
    prix        = 13 253,50 × 1,25 = 16 566,88 → arrondi à 50 au-dessus = 16 600
    """
    result = _price(category, PricingContext.load())
    assert result.cost_xof == 13_254
    assert result.price_xof == 16_600
    assert (result.days_min, result.days_max) == (12, 15)
    assert result.breakdown["goods_xof"] == "8500.00"
    assert result.breakdown["customs_source"] == "default"


@pytest.mark.django_db
def test_air_freight_uses_volumetric_weight_when_larger(pricing_params):
    rate = FreightRate.current(mode=FreightMode.AIR)
    # 40 × 30 × 20 = 24 000 cm³ → 4 kg volumétriques > 0,5 kg réels
    assert freight_per_unit(Decimal("0.5"), (40, 30, 20), rate) == Decimal("24000")


@pytest.mark.django_db
def test_air_freight_without_dimensions_uses_real_weight(pricing_params):
    rate = FreightRate.current(mode=FreightMode.AIR)
    assert freight_per_unit(Decimal("2"), (None, None, None), rate) == Decimal("12000")


@pytest.mark.django_db
def test_sea_freight_uses_volume(pricing_params):
    rate = FreightRate.current(mode=FreightMode.SEA)
    # 0,024 m³ × 300 000 = 7 200
    assert freight_per_unit(Decimal("0.5"), (40, 30, 20), rate) == Decimal("7200")


@pytest.mark.django_db
def test_sea_freight_requires_dimensions(pricing_params):
    rate = FreightRate.current(mode=FreightMode.SEA)
    with pytest.raises(PricingError):
        freight_per_unit(Decimal("0.5"), (None, 10, 10), rate)


@pytest.mark.django_db
def test_category_overrides_are_inherited(pricing_params):
    parent = Category.objects.create(name="Électronique", slug="electronique", customs_rate=Decimal("0.20"))
    child = Category.objects.create(name="Chargeurs", slug="chargeurs", parent=parent)
    result = _price(child, PricingContext.load())
    assert result.breakdown["d"] == "0.2000"
    assert result.breakdown["m"] == "0.2500"


@pytest.mark.django_db
def test_latest_version_of_settings_is_used(pricing_params, category):
    from apps.backoffice.models import ExchangeRate

    ExchangeRate.objects.create(cny_to_xof=Decimal("90"))
    assert _price(category, PricingContext.load()).breakdown["T"] == "90.0000"


@pytest.mark.django_db
def test_missing_settings_raise_clear_error(category):
    with pytest.raises(PricingError, match="paramètres de prix"):
        PricingContext.load()
