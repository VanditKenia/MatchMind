from decimal import ROUND_HALF_UP, Decimal

TWO_DP = Decimal("0.01")


def q2(x: Decimal) -> Decimal:
    """Round to 2 dp, ROUND_HALF_UP (CLAUDE.md rule 2)."""
    return x.quantize(TWO_DP, rounding=ROUND_HALF_UP)
