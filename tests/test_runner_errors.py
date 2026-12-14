"""A failed analysis shows the user a plain message, never the raw exception."""

import pytest

from agents.nodes.load import AnalysisError
from agents.runner import SUPPORT_EMAIL, user_error
from core.llm import LLMError, LLMRateLimitError, LLMUnavailableError


@pytest.mark.parametrize(
    ("exc", "says"),
    [
        (LLMRateLimitError("Gemini rate limit: per-day quota"), "usage limit"),
        (LLMUnavailableError("503 from https://api.example/v1?key=x"), "unavailable right now"),
        (LLMError("bad JSON"), SUPPORT_EMAIL),
        (KeyError("requirements"), SUPPORT_EMAIL),
    ],
)
def test_user_error_is_friendly(exc: Exception, says: str) -> None:
    message = user_error(exc)
    assert says in message
    assert type(exc).__name__ not in message
    assert str(exc) not in message


def test_analysis_errors_are_already_written_for_the_user() -> None:
    exc = AnalysisError("Tender X has no parsed documents yet; upload the tender PDF.")
    assert user_error(exc) == str(exc)
