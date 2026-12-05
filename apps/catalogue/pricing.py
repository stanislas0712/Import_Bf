"""Calcul du prix de vente en FCFA (cahier des charges, § 4).

    P(FCFA) = [ P(CNY) × (1 + c) × T × (1 + t) + F ] × (1 + d) × (1 + m)

Tous les calculs se font en Decimal ; le prix final est arrondi au multiple
supérieur de `rounding_step_xof` (le FCFA n'a pas de centimes).
"""

from dataclasses import dataclass
from decimal import ROUND_CEILING, Decimal

from apps.backoffice.models import ExchangeRate, FreightMode, FreightRate, PricingSettings

CM3_PER_M3 = Decimal("1000000")


class PricingError(Exception):
    """Les paramètres ou les données du produit ne permettent pas de calculer le prix."""


@dataclass(frozen=True)
class PricingContext:
    settings: PricingSettings
    exchange_rate: ExchangeRate
    freight_rates: dict  # FreightMode -> FreightRate

    @classmethod
    def load(cls):
        """Paramètres en vigueur ; lève PricingError s'il en manque."""
        pricing = PricingSettings.current()
        rate = ExchangeRate.current()
        freight = {mode: FreightRate.current(mode=mode) for mode in FreightMode.values}
        missing = []
        if pricing is None:
            missing.append("paramètres de prix")
        if rate is None:
            missing.append("taux de change")
        if pricing is not None and freight.get(pricing.default_freight_mode) is None:
            missing.append(f"tarif de fret {pricing.get_default_freight_mode_display().lower()}")
        if missing:
            raise PricingError("À saisir dans le back-office : " + ", ".join(missing) + ".")
        return cls(settings=pricing, exchange_rate=rate, freight_rates=freight)

    def freight_rate(self, mode=None):
        mode = mode or self.settings.default_freight_mode
        rate = self.freight_rates.get(mode)
        if rate is None:
            raise PricingError(f"Aucun tarif de fret pour le mode « {mode} ».")
        return rate


@dataclass(frozen=True)
class PriceResult:
    price_xof: int
    cost_xof: int
    days_min: int
    days_max: int
    breakdown: dict


def _volume_cm3(length, width, height):
    if None in (length, width, height):
        return None
    return Decimal(length) * Decimal(width) * Decimal(height)


def freight_per_unit(weight_kg, dimensions_cm, rate: FreightRate) -> Decimal:
    """F : fret par unité en FCFA.

    Aérien : poids taxable = max(poids réel, poids volumétrique) × prix au kg.
    Maritime : volume en m³ × prix au m³ (dimensions obligatoires).
    """
    volume = _volume_cm3(*dimensions_cm)
    if rate.mode == FreightMode.AIR:
        chargeable = Decimal(weight_kg)
        if volume is not None:
            chargeable = max(chargeable, volume / Decimal(rate.volumetric_divisor))
        return chargeable * rate.price_per_kg_xof
    if volume is None:
        raise PricingError("Dimensions requises pour le fret maritime.")
    return volume / CM3_PER_M3 * rate.price_per_cbm_xof


def _fmt4(value) -> str:
    return f"{Decimal(value):.4f}"


def _round_up(value: Decimal, step: int) -> int:
    return int((value / step).to_integral_value(rounding=ROUND_CEILING) * step)


def compute_price(*, price_cny, weight_kg, dimensions_cm, category, ctx: PricingContext, mode=None):
    s = ctx.settings
    rate = ctx.freight_rate(mode)

    c = s.supplier_commission
    t = s.transfer_fee
    T = ctx.exchange_rate.cny_to_xof
    d = category.inherited("customs_rate") if category else None
    m = category.inherited("margin_rate") if category else None
    d = s.customs_rate if d is None else d
    m = s.margin_rate if m is None else m

    goods = Decimal(price_cny) * (1 + c) * T * (1 + t)
    freight = freight_per_unit(weight_kg, dimensions_cm, rate)
    cost = (goods + freight) * (1 + d)
    price = cost * (1 + m)

    return PriceResult(
        price_xof=_round_up(price, s.rounding_step_xof),
        cost_xof=_round_up(cost, 1),
        days_min=s.processing_days + rate.transit_days_min,
        days_max=s.processing_days + rate.transit_days_max,
        breakdown={
            "price_cny": str(price_cny),
            "c": _fmt4(c),
            "T": _fmt4(T),
            "t": _fmt4(t),
            "d": _fmt4(d),
            "m": _fmt4(m),
            "freight_mode": rate.mode,
            "goods_xof": str(goods.quantize(Decimal("0.01"))),
            "freight_xof": str(freight.quantize(Decimal("0.01"))),
            "cost_xof": str(cost.quantize(Decimal("0.01"))),
            "raw_price_xof": str(price.quantize(Decimal("0.01"))),
            "rounding_step": s.rounding_step_xof,
            "pricing_settings_id": s.pk,
            "exchange_rate_id": ctx.exchange_rate.pk,
            "freight_rate_id": rate.pk,
        },
    )


def goods_cost_xof(product, variant=None) -> Decimal:
    """Coût d'achat en Chine d'une unité, en FCFA : P(CNY) × (1 + c) × T × (1 + t).

    Utilise le prix CNY de la variante si elle en a un, avec les paramètres du
    dernier calcul de prix du produit.
    """
    breakdown = product.pricing_breakdown or {}
    price_cny = product.price_cny
    if variant is not None and variant.price_cny is not None:
        price_cny = variant.price_cny
    try:
        c, T, t = (Decimal(breakdown[k]) for k in ("c", "T", "t"))
    except KeyError:
        return Decimal(breakdown.get("goods_xof") or 0)
    return Decimal(price_cny) * (1 + c) * T * (1 + t)
