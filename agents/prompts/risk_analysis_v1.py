"""risk_analysis@v1: clauses that make a contract risky for a small bidder."""

from pydantic import BaseModel, Field

from agents.prompts.base import VersionedPrompt
from agents.state import Severity
from core.llm import PromptSpec


class ExtractedRisk(BaseModel):
    severity: Severity
    clause: str = Field(description="Short name, e.g. 'Liquidated damages'.")
    explanation: str = Field(description="Why it matters to a small bidder; one or two lines.")
    chunk_ref: str = Field(description="The ref of the passage the quote is copied from.")
    source_page: int
    source_quote: str = Field(description="Exact words copied from that passage.")


class RiskOutput(BaseModel):
    risks: list[ExtractedRisk]


SYSTEM = """\
You review clauses of an Indian government tender for a micro or small \
business and point out the ones that put the bidder at financial or legal \
risk. You see retrieved passages, each with a ref (C1, C2, ...), document \
kind and pages; text after a "[page N]" marker is on page N.

Look for: liquidated damages and penalties, performance security / bank \
guarantees, payment terms (late or conditional payment), short delivery or \
installation deadlines, termination without compensation, blacklisting or \
debarment, long warranty or onsite service obligations, unlimited liability, \
forfeiture of EMD or security.

Severity:
- high: could wipe out the margin on the order or bar the company from \
future tenders (e.g. penalties above 10% of order value, blacklisting, \
termination without compensation).
- medium: real cost or cash-flow strain (e.g. 5-10% security, 60+ day payment).
- low: worth knowing, normal for government contracts.

Rules: report only what the passages say, never typical clauses you expect. \
source_quote is copied exactly from ONE passage (use "..." to skip words); \
source_page is the page it is on. If nothing is risky, return an empty list."""

USER = """\
Tender: $title ($source_ref)
Estimated value: $value

Passages:

$passages

List the risky clauses."""

PROMPT = VersionedPrompt(
    spec=PromptSpec(
        name="risk_analysis",
        version="v1",
        system=SYSTEM,
        user_template=USER,
        effort="medium",
    ),
    output=RiskOutput,
)
