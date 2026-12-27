"""Calcul du prix de vente en FCFA, poste par poste (cahier v2, § 5).

| N° | Poste                          | Calcul                                                          |
| 1  | Marchandise                    | P(CNY) × T × (1 + s)                                            |
| 2  | Commission du fournisseur      | 1 × c                                                           |
| 3  | Transfert vers la Chine        | (1 + 2) × t                                                     |
| 4  | Transport intérieur en Chine   | montant CNY × T × (1 + s)                                       |
| 5  | Fret international             | poids retenu × tarif au kg (aérien) ou volume × tarif au m³     |
| 6  | Assurance                      | 1 × taux d'assurance                                            |
| 7  | Droits et taxes                | (1 + 4 + 5 + 6) × taux du code SH                               |
| 8  | Transit, manutention, stockage | quote-part par unité                                            |
| 9  | Coût de revient prévu          | 1 + … + 8                                                       |
| 10 | Marge de l'entreprise          | 9 × m                                                           |
| 11 | Frais d'encaissement           | 12 − (9 + 10)                                                   |
| 12 | Prix de vente                  | (9 + 10) ÷ (1 − e), arrondi au multiple supérieur               |

Tout est calculé en Decimal exact ; seul le prix final est arrondi (le FCFA n'a pas de centimes).
Le taux de douane est celui, daté, du code SH de la fiche ; sans code SH, une estimation
(catégorie ou paramètre par défaut) donne un prix non définitif, qui ne peut être publié (RG-PRX-05).
"""

from dataclasses import dataclass, field
from decimal import ROUND_CEILING, Decimal

from apps.backoffice.models import DutyRate, ExchangeRate, FreightMode, FreightRate, PricingSettings

CM3_PER_M3 = Decimal("1000000")
CENT = Decimal("0.01")

POSTES = [
    ("goods", "Marchandise"),
    ("commission", "Commission du fournisseur"),
    ("transfer", "Transfert vers la Chine"),
    ("china_transport", "Transport intérieur en Chine"),
    ("freight", "Fret international"),
    ("insurance", "Assurance"),
    ("duties", "Droits et taxes"),
    ("transit", "Transit, manutention, stockage"),
    ("cost", "Coût de revient prévu"),
    ("margin", "Marge de l'entreprise"),
    ("collection", "Frais d'encaissement"),
    ("raw_price", "Prix avant arrondi"),
]


class PricingError(Exception):
    """Les paramètres ou les données du produit ne permettent pas de calculer le prix."""


@dataclass(frozen=True)
class PricingContext:
    settings: PricingSettings
    exchange_rate: ExchangeRate
    freight_rates: dict  # FreightMode -> FreightRate
    _duty_cache: dict = field(default_factory=dict, compare=False, repr=False)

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

    def duty_rate(self, hs_code) -> DutyRate:
        """Taux de douane en vigueur pour ce code SH ; PricingError s'il n'y en a pas."""
        if hs_code not in self._duty_cache:
            self._duty_cache[hs_code] = DutyRate.current(hs_code__code=hs_code)
        duty = self._duty_cache[hs_code]
        if duty is None:
            raise PricingError(
                f"Aucun taux de douane pour le code SH {hs_code} : à saisir dans les paramètres."
            )
        return duty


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
    """Poste 5 : fret par unité en FCFA.

    Aérien : poids retenu = max(poids réel, poids volumétrique) × prix au kg.
    Maritime : volume en m³ × prix au m³ (dimensions obligatoires).
    """
    if weight_kg is None:
        raise PricingError("Poids requis pour calculer le fret.")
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


def _customs(hs_code, category, ctx):
    """(taux, origine, identifiant du taux daté) : code SH, sinon estimation non définitive."""
    if hs_code:
        duty = ctx.duty_rate(hs_code)
        return duty.rate, "hs_code", duty.pk
    rate = category.inherited("customs_rate") if category else None
    if rate is not None:
        return rate, "category", None
    return ctx.settings.customs_rate, "default", None


def compute_price(
    *,
    price_cny,
    weight_kg,
    dimensions_cm,
    category,
    ctx: PricingContext,
    mode=None,
    hs_code="",
    china_transport_cny=None,
):
    s = ctx.settings
    rate = ctx.freight_rate(mode)
    e = s.collection_fee_rate
    if e >= 1:
        raise PricingError("Frais d'encaissement de 100 % ou plus : impossible.")

    T = ctx.exchange_rate.cny_to_xof
    safety = s.exchange_safety_rate
    T_eff = T * (1 + safety)
    inland_cny = s.china_transport_cny if china_transport_cny is None else Decimal(china_transport_cny)
    m = category.inherited("margin_rate") if category else None
    m = s.margin_rate if m is None else m
    d, customs_source, duty_rate_id = _customs(hs_code, category, ctx)

    amounts = {}
    amounts["goods"] = Decimal(price_cny) * T_eff
    amounts["commission"] = amounts["goods"] * s.supplier_commission
    amounts["transfer"] = (amounts["goods"] + amounts["commission"]) * s.transfer_fee
    amounts["china_transport"] = inland_cny * T_eff
    amounts["freight"] = freight_per_unit(weight_kg, dimensions_cm, rate)
    amounts["insurance"] = amounts["goods"] * s.insurance_rate
    customs_value = amounts["goods"] + amounts["china_transport"] + amounts["freight"] + amounts["insurance"]
    amounts["duties"] = customs_value * d
    amounts["transit"] = Decimal(s.transit_share_xof)
    amounts["cost"] = sum(
        amounts[k]
        for k in (
            "goods",
            "commission",
            "transfer",
            "china_transport",
            "freight",
            "insurance",
            "duties",
            "transit",
        )
    )
    amounts["margin"] = amounts["cost"] * m
    amounts["raw_price"] = (amounts["cost"] + amounts["margin"]) / (1 - e)
    amounts["collection"] = amounts["raw_price"] - amounts["cost"] - amounts["margin"]
    price = _round_up(amounts["raw_price"], s.rounding_step_xof)

    return PriceResult(
        price_xof=price,
        cost_xof=_round_up(amounts["cost"], 1),
        days_min=s.processing_days + rate.transit_days_min,
        days_max=s.processing_days + rate.transit_days_max,
        breakdown={
            "version": 2,
            "postes": [
                {"code": code, "label": label, "xof": str(amounts[code].quantize(CENT))}
                for code, label in POSTES
            ],
            "price_xof": price,
            "customs_value_xof": str(customs_value.quantize(CENT)),
            # Données et paramètres utilisés (RG-PRX-06 : copiés dans les lignes de devis et de commande).
            "price_cny": str(price_cny),
            "weight_kg": str(weight_kg),
            "hs_code": hs_code or "",
            "customs_source": customs_source,
            "T": _fmt4(T),
            "s": _fmt4(safety),
            "c": _fmt4(s.supplier_commission),
            "t": _fmt4(s.transfer_fee),
            "china_transport_cny": str(inland_cny),
            "insurance": _fmt4(s.insurance_rate),
            "d": _fmt4(d),
            "m": _fmt4(m),
            "e": _fmt4(e),
            "transit_xof": str(amounts["transit"].quantize(CENT)),
            "freight_mode": rate.mode,
            "goods_xof": str(amounts["goods"].quantize(CENT)),
            "freight_xof": str(amounts["freight"].quantize(CENT)),
            "cost_xof": str(amounts["cost"].quantize(CENT)),
            "raw_price_xof": str(amounts["raw_price"].quantize(CENT)),
            "rounding_step": s.rounding_step_xof,
            "pricing_settings_id": s.pk,
            "exchange_rate_id": ctx.exchange_rate.pk,
            "freight_rate_id": rate.pk,
            "duty_rate_id": duty_rate_id,
        },
    )


def is_final(breakdown) -> bool:
    """Prix définitif : calculé avec le taux daté d'un code SH (RG-PRX-05)."""
    return (breakdown or {}).get("customs_source") == "hs_code"


def goods_cost_xof(product, variant=None) -> Decimal:
    """Coût d'achat en Chine d'une unité, en FCFA : postes 1 à 3, avec les paramètres du dernier
    calcul de prix du produit et le prix CNY de la variante si elle en a un."""
    breakdown = product.pricing_breakdown or {}
    price_cny = product.price_cny
    if variant is not None and variant.price_cny is not None:
        price_cny = variant.price_cny
    try:
        c, T, t = (Decimal(breakdown[k]) for k in ("c", "T", "t"))
    except KeyError:
        return Decimal(breakdown.get("goods_xof") or 0)
    s = Decimal(breakdown.get("s", "0"))
    return Decimal(price_cny) * T * (1 + s) * (1 + c) * (1 + t)
