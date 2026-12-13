"""Indian identity-number formats and the list of states, for the company profile.

The web app has the same state list (apps/web/src/lib/india.ts); a test keeps
them equal.
"""

import re

# 28 states and 8 union territories, as named in tender documents.
STATES = (
    "Andhra Pradesh",
    "Arunachal Pradesh",
    "Assam",
    "Bihar",
    "Chhattisgarh",
    "Goa",
    "Gujarat",
    "Haryana",
    "Himachal Pradesh",
    "Jharkhand",
    "Karnataka",
    "Kerala",
    "Madhya Pradesh",
    "Maharashtra",
    "Manipur",
    "Meghalaya",
    "Mizoram",
    "Nagaland",
    "Odisha",
    "Punjab",
    "Rajasthan",
    "Sikkim",
    "Tamil Nadu",
    "Telangana",
    "Tripura",
    "Uttar Pradesh",
    "Uttarakhand",
    "West Bengal",
    "Andaman and Nicobar Islands",
    "Chandigarh",
    "Dadra and Nagar Haveli and Daman and Diu",
    "Delhi",
    "Jammu and Kashmir",
    "Ladakh",
    "Lakshadweep",
    "Puducherry",
)

# GSTIN: 2-digit state code, the holder's PAN, entity number, "Z", check character.
GSTIN_RE = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
# PAN: 5 letters, 4 digits, 1 letter.
PAN_RE = re.compile(r"^[A-Z]{5}\d{4}[A-Z]$")
# Udyam registration number: UDYAM-<state>-<district>-<7 digits>.
UDYAM_RE = re.compile(r"^UDYAM-[A-Z]{2}-\d{2}-\d{7}$")
# A financial year as "2024-25": April 2024 to March 2025.
FY_RE = re.compile(r"^(\d{4})-(\d{2})$")


def pan_in_gstin(gstin: str) -> str:
    """The PAN embedded in a GSTIN (characters 3 to 12)."""
    return gstin[2:12]


def valid_financial_year(fy: str) -> bool:
    m = FY_RE.match(fy)
    if m is None:
        return False
    start, end = int(m[1]), int(m[2])
    return (start + 1) % 100 == end and 1990 <= start <= 2100


def mask(value: str | None, keep_start: int = 3, keep_end: int = 2) -> str | None:
    """For logs: enough to recognise a number, not enough to reuse it."""
    if not value:
        return value
    if len(value) <= keep_start + keep_end:
        return "•" * len(value)
    return f"{value[:keep_start]}{'•' * 6}{value[-keep_end:]}"
