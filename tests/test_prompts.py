"""Prompt versioning: a prompt can't change without a new version."""

import json
import string
from pathlib import Path

import pytest

from agents.prompts import (
    ALL_PROMPTS,
    EXPERIENCE_SIMILARITY,
    EXTRACT_REQUIREMENTS,
    PROMPT_SET,
    RISK_ANALYSIS,
)
from agents.prompts.base import VersionedPrompt

LOCK = json.loads((Path("agents/prompts/versions.lock.json")).read_text())


@pytest.mark.parametrize("prompt", ALL_PROMPTS, ids=lambda p: p.ref)
def test_prompt_matches_its_locked_fingerprint(prompt: VersionedPrompt) -> None:  # type: ignore[type-arg]
    assert prompt.ref in LOCK, f"{prompt.ref} is new: run `uv run python -m agents.prompts --lock`"
    assert LOCK[prompt.ref] == prompt.fingerprint(), (
        f"{prompt.ref} was edited in place. Copy it to a new _vN file, change the copy, "
        "point the registry at it, bump PROMPT_SET and run `python -m agents.prompts --lock`."
    )


def test_fingerprint_covers_the_output_schema() -> None:
    from pydantic import BaseModel

    class Other(BaseModel):
        x: int

    p = EXTRACT_REQUIREMENTS
    assert VersionedPrompt(spec=p.spec, output=Other).fingerprint() != p.fingerprint()


def test_current_prompts_are_registered_and_unique() -> None:
    refs = [p.ref for p in ALL_PROMPTS]
    assert len(refs) == len(set(refs))
    for current in (EXTRACT_REQUIREMENTS, EXPERIENCE_SIMILARITY, RISK_ANALYSIS):
        assert current in ALL_PROMPTS
    assert PROMPT_SET


@pytest.mark.parametrize("prompt", ALL_PROMPTS, ids=lambda p: p.ref)
def test_template_placeholders_are_well_formed(prompt: VersionedPrompt) -> None:  # type: ignore[type-arg]
    # A stray "$" would make render() fail at run time; catch it here.
    names = string.Template(prompt.spec.user_template).get_identifiers()
    assert names
    assert string.Template(prompt.spec.user_template).is_valid()
