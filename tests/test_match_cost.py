"""The no-filter baseline estimate and savings maths (pure)."""

from decimal import Decimal

import pytest

from agents.match_cost import (
    DEFAULT_CARD_TOKENS,
    DEFAULT_OUTPUT_PER_CARD,
    estimate_run_cost,
    saved_fraction,
)


def test_baseline_scales_measured_tokens_to_all_open_tenders() -> None:
    # Measured: 20 cards, 6000 input tokens, of which 80% were cards by characters.
    est = estimate_run_cost(
        open_tenders=200,
        reranked=20,
        tokens_in=6000,
        tokens_out=1200,
        fixed_chars=2000,
        card_chars=8000,
        batch_size=20,
        reference_model="claude-opus-5-5",
    )
    per_card_in, fixed_in, per_card_out = 6000 * 0.8 / 20, 6000 * 0.2, 1200 / 20
    # 200 tenders = 10 batches, each paying the fixed part once.
    assert est.baseline_tokens_in == round(10 * fixed_in + 200 * per_card_in)
    assert est.baseline_tokens_out == round(200 * per_card_out)
    # Opus 5.5: $4 / $20 per million tokens.
    assert est.reference_cost_usd == Decimal("0.048000")  # 6000*4 + 1200*20 = 48,000 / 1e6
    assert est.baseline_reference_cost_usd == pytest.approx(
        Decimal(est.baseline_tokens_in * 4 + est.baseline_tokens_out * 20) / 1_000_000
    )


def test_without_an_llm_call_defaults_stand_in() -> None:
    est = estimate_run_cost(
        open_tenders=30,
        reranked=0,
        tokens_in=0,
        tokens_out=0,
        fixed_chars=4000,
        card_chars=0,
        batch_size=20,
        reference_model="claude-opus-5-5",
    )
    assert est.baseline_tokens_in == round(2 * 4000 / 4 + 30 * DEFAULT_CARD_TOKENS)
    assert est.baseline_tokens_out == 30 * DEFAULT_OUTPUT_PER_CARD
    assert est.reference_cost_usd == Decimal("0.000000")


def test_nothing_open_means_no_baseline() -> None:
    est = estimate_run_cost(
        open_tenders=0,
        reranked=0,
        tokens_in=0,
        tokens_out=0,
        fixed_chars=0,
        card_chars=0,
        batch_size=20,
        reference_model="claude-opus-5-5",
    )
    assert (est.baseline_tokens_in, est.baseline_tokens_out) == (0, 0)


def test_unknown_reference_model_has_no_price() -> None:
    est = estimate_run_cost(
        open_tenders=5, reranked=5, tokens_in=100, tokens_out=10, fixed_chars=1,
        card_chars=1, batch_size=20, reference_model="no-such-model",
    )  # fmt: skip
    assert est.reference_cost_usd is None and est.baseline_reference_cost_usd is None


@pytest.mark.parametrize(
    ("actual", "baseline", "expected"),
    [(250, 1000, 0.75), (0, 1000, 1.0), (1000, 1000, 0.0), (1200, 1000, 0.0), (5, 0, None)],
)
def test_saved_fraction(actual: int, baseline: int, expected: float | None) -> None:
    assert saved_fraction(actual, baseline) == expected
