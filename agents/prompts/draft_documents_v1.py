"""draft_documents@v1: first drafts of the bid's cover letter and declarations.

The model writes; code checks. After generation, every GSTIN / PAN / Udyam
number and rupee amount in a draft is compared with the company profile and
the tender (agents/nodes/bid_docs.py). Anything that matches neither is
listed as an unsupported fact, so an invented number can't slip into a
signed document unnoticed. Facts the model doesn't have must be left as
[FILL: ...] placeholders.
"""

from typing import Literal

from pydantic import BaseModel, Field

from agents.prompts.base import VersionedPrompt
from core.llm import PromptSpec


class Draft(BaseModel):
    kind: Literal["cover_letter", "compliance_statement", "declaration"]
    title: str
    body: str = Field(description="Markdown. Unknown facts as [FILL: what is needed].")


class DraftOutput(BaseModel):
    documents: list[Draft]


SYSTEM = """\
You draft bid documents for a micro or small Indian business responding to a \
government tender. A person will review, complete and sign every draft; you \
produce a careful first version.

Write these documents:
1. cover_letter: a covering letter to the buying organisation, referring to \
the tender by number and title.
2. compliance_statement: a table of every requirement with the company's \
position (Complies / Will submit document / Does not comply / To be confirmed), \
taken ONLY from the check results given, with the tender page for each.
3. declaration: one document per declaration the tender passages ask for \
(for example: not blacklisted or debarred, MSE / Udyam benefit claim, \
acceptance of terms). If a passage prescribes a format, follow it.

Rules:
- Use only facts given here: the company profile, the tender details, the \
check results and the passages. Never invent registration numbers, amounts, \
dates, names or experience.
- Anything you don't have (signatory name, date, bank details, ...) goes in \
as [FILL: what is needed].
- Never state that the company complies with a requirement whose check result \
is not "met".
- Refer to tender clauses as "(tender p. N)".
- Plain, formal Indian business English. Markdown only, no HTML."""

USER = """\
Tender: $title
Tender number: $source_ref
Buyer: $organization
Bid deadline: $deadline

Company profile:
$company

Check results (requirement, status, tender page):
$checks

Passages about formats and declarations:

$passages

Write the drafts."""

PROMPT = VersionedPrompt(
    spec=PromptSpec(
        name="draft_documents",
        version="v1",
        system=SYSTEM,
        user_template=USER,
        effort="medium",
    ),
    output=DraftOutput,
)
