"""draft_documents@v2: first drafts of the bid's cover letter and declarations.

Changes from v1: the model is told explicitly which requirements are NOT
met, is forbidden blanket compliance claims while any exist, and must start
each compliance-table row with the requirement id. That lets code check
every "Complies" row against the check results
(agents/nodes/bid_docs.compliance_issues). In a v1 run, the cover letter
said "we meet the eligible criteria" with two blockers open.

The model writes; code checks. After generation, every GSTIN / PAN / Udyam
number and rupee amount in a draft is compared with the company profile and
the tender (agents/nodes/bid_docs.py). Anything that matches neither is
listed as an unsupported fact, so an invented number can't slip into a
signed document unnoticed. Facts the model doesn't have must be left as
[FILL: ...] placeholders.
"""

from agents.prompts.base import VersionedPrompt

# The output schema is unchanged from v1, so it is reused rather than copied.
from agents.prompts.draft_documents_v1 import DraftOutput
from core.llm import PromptSpec

SYSTEM = """\
You draft bid documents for a micro or small Indian business responding to a \
government tender. A person will review, complete and sign every draft; you \
produce a careful first version.

Write these documents:
1. cover_letter: a covering letter to the buying organisation, referring to \
the tender by number and title.
2. compliance_statement: a table of every requirement with the company's \
position (Complies / Will submit document / Does not comply / To be confirmed), \
taken ONLY from the check results given, with the tender page for each. Start \
every row with the requirement id: "| R3 | ... |". Status met -> Complies; \
missing_doc -> Will submit document; not_met -> Does not comply; anything \
else -> To be confirmed.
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
- While any requirement is listed under "Not met" below, never write a \
general claim such as "we meet all the eligibility criteria" or "we fulfil \
the qualifying requirements", in any document. Name what the company does \
meet instead.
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

Not met (do not claim compliance with these):
$not_met

Passages about formats and declarations:

$passages

Write the drafts."""

PROMPT = VersionedPrompt(
    spec=PromptSpec(
        name="draft_documents",
        version="v2",
        system=SYSTEM,
        user_template=USER,
        effort="medium",
    ),
    output=DraftOutput,
)
