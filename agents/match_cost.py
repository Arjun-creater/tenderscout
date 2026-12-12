"""What a matching run cost, and what it would have cost without cheap filters.

The claim to back up: running SQL filters and embedding similarity before
the LLM is much cheaper than asking the LLM about every open tender, without
missing good matches. This module computes the cost side for each run.

Baseline ("no filters"): every open tender goes through the same rerank
prompt, in batches of the same size. Its tokens are estimated from this
run's real numbers, not invented:

- the prompt has a fixed part (instructions + company block), sent once
  per batch, and one card per tender;
- this run's measured input tokens are split between the two in proportion
  to their characters, giving tokens per card and tokens per batch overhead;
- output tokens per card come from this run's measured output.

When no LLM call happened (nothing passed the filters), fixed defaults
stand in. Both actual and baseline are priced at one reference model's list
price, so savings show in dollars even on a free tier. Token counts are the
provider-neutral figure.
"""

import math
from dataclasses import dataclass
from decimal import Decimal

from core.llm.pricing import cost_usd

# Used only when this run made no LLM call to measure from.
DEFAULT_CARD_TOKENS = 150
DEFAULT_OUTPUT_PER_CARD = 60
CHARS_PER_TOKEN = 4


@dataclass(frozen=True)
class RunCost:
    baseline_tokens_in: int
    baseline_tokens_out: int
    reference_model: str
    reference_cost_usd: Decimal | None  # this run, at the reference model's price
    baseline_reference_cost_usd: Decimal | None


def estimate_run_cost(
    *,
    open_tenders: int,
    reranked: int,
    tokens_in: int,
    tokens_out: int,
    fixed_chars: int,
    card_chars: int,
    batch_size: int,
    reference_model: str,
) -> RunCost:
    if reranked > 0 and tokens_in > 0 and fixed_chars + card_chars > 0:
        card_share = card_chars / (fixed_chars + card_chars)
        per_card_in = tokens_in * card_share / reranked
        fixed_in = tokens_in * (1 - card_share)
        per_card_out = tokens_out / reranked
    else:
        per_card_in = DEFAULT_CARD_TOKENS
        fixed_in = fixed_chars / CHARS_PER_TOKEN
        per_card_out = DEFAULT_OUTPUT_PER_CARD

    batches = math.ceil(open_tenders / batch_size) if open_tenders else 0
    baseline_in = round(batches * fixed_in + open_tenders * per_card_in)
    baseline_out = round(open_tenders * per_card_out)
    return RunCost(
        baseline_tokens_in=baseline_in,
        baseline_tokens_out=baseline_out,
        reference_model=reference_model,
        reference_cost_usd=cost_usd(
            reference_model, input_tokens=tokens_in, output_tokens=tokens_out
        ),
        baseline_reference_cost_usd=cost_usd(
            reference_model, input_tokens=baseline_in, output_tokens=baseline_out
        ),
    )


def saved_fraction(actual_tokens: int, baseline_tokens: int) -> float | None:
    """1 - actual / baseline. None when there is no baseline to compare with."""
    if baseline_tokens <= 0:
        return None
    return max(0.0, 1.0 - actual_tokens / baseline_tokens)
