"""USD prices per million tokens, for the cost_usd column of audit_log.

Source: Anthropic's first-party list prices as of 2026-11 (re-check
https://www.anthropic.com/pricing when adding a model). Cache writes are
priced at 1.25x input (5-minute cache) and cache reads at the listed rate.

A model missing from the table gets cost None rather than a guess: a wrong
number in a cost report is worse than an obvious gap.
"""

from dataclasses import dataclass
from decimal import Decimal

MILLION = Decimal(1_000_000)


@dataclass(frozen=True)
class ModelPrice:
    input: Decimal
    output: Decimal
    cache_read: Decimal
    cache_write: Decimal


def _price(inp: str, out: str, cache_read: str) -> ModelPrice:
    i = Decimal(inp)
    return ModelPrice(i, Decimal(out), Decimal(cache_read), i * Decimal("1.25"))


PRICES: dict[str, ModelPrice] = {
    "claude-opus-5-5": _price("4.00", "20.00", "0.20"),
    "claude-sonnet-5-5": _price("2.00", "10.00", "0.10"),
    "claude-haiku-5-5": _price("0.10", "0.50", "0.01"),
    "claude-opus-4-8": _price("5.00", "25.00", "0.50"),  # the default refusal fallback
}


def cost_usd(
    model: str,
    *,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
) -> Decimal | None:
    price = PRICES.get(model)
    if price is None:
        return None
    total = (
        input_tokens * price.input
        + output_tokens * price.output
        + cache_read_tokens * price.cache_read
        + cache_write_tokens * price.cache_write
    ) / MILLION
    return total.quantize(Decimal("0.000001"))
