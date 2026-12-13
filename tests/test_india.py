"""The Indian formats and state list the profile uses, and that the web app's
copy of the state list matches the API's."""

import re
from pathlib import Path

import pytest

from apps.api import india

WEB_LIST = Path(__file__).parents[1] / "apps/web/src/lib/india.ts"


def test_the_web_state_list_matches_the_api() -> None:
    block = WEB_LIST.read_text().split("export const STATES = [", 1)[1].split("];", 1)[0]
    assert tuple(re.findall(r'"([^"]+)"', block)) == india.STATES
    assert len(india.STATES) == 36  # 28 states + 8 union territories


@pytest.mark.parametrize(
    ("fy", "ok"),
    [
        ("2024-25", True),
        ("1999-00", True),
        ("2024-26", False),
        ("24-25", False),
        ("1980-81", False),
    ],
)
def test_financial_years(fy: str, ok: bool) -> None:
    assert india.valid_financial_year(fy) is ok


def test_formats_and_masking() -> None:
    assert india.GSTIN_RE.match("07ABCDE1234F1Z5") and not india.GSTIN_RE.match("07ABCDE1234F1Y5")
    assert india.pan_in_gstin("07ABCDE1234F1Z5") == "ABCDE1234F"
    assert india.UDYAM_RE.match("UDYAM-DL-07-0012345")
    assert india.mask("ABCDE1234F") == "ABC••••••4F"
    assert india.mask(None) is None
