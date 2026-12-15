"""Fare estimate F(b, a) from the fare matrix (Chapter 1, p. 11)."""
from decimal import ROUND_HALF_UP, Decimal
import math

from django.conf import settings

CENT = Decimal("0.01")


def _q(x):
    return Decimal(x).quantize(CENT, rounding=ROUND_HALF_UP)


def leg_fare(graph, route_id, board_id, alight_id, category, km):
    """Return (amount: Decimal, source, verified).
    source: 'matrix' | 'matrix_discount' | 'formula' | 'formula_discount'."""
    cfg = settings.ROUTING
    for cat, src in ((category, "matrix"), ("Regular", "matrix_discount")):
        if src == "matrix_discount" and category == "Regular":
            break
        for b, a in ((board_id, alight_id), (alight_id, board_id)):
            rec = graph.fares.get((route_id, b, a, cat))
            if rec:
                amount = rec["amount"] if src == "matrix" else rec["amount"] * (1 - cfg["DISCOUNT_RATE"])
                return _q(amount), src, rec["verified"]
    extra_km = max(0.0, km - cfg["FALLBACK_BASE_KM"])
    base = cfg["FALLBACK_BASE_FARE"] + cfg["FALLBACK_PER_KM"] * Decimal(math.ceil(extra_km))
    if category != "Regular":
        return _q(base * (1 - cfg["DISCOUNT_RATE"])), "formula_discount", False
    return _q(base), "formula", False
