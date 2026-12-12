"""experience_similarity@v1: is each past project "similar work"?

The only judgement the experience checker can't make in code. Value, date
and client-type filters are applied before this prompt runs, so the model
sees only candidates that already pass on numbers.
"""

from typing import Literal

from pydantic import BaseModel, Field

from agents.prompts.base import VersionedPrompt
from core.llm import PromptSpec


class ProjectJudgement(BaseModel):
    project_ref: str = Field(description="P1, P2, ... as given.")
    similar: Literal["yes", "no", "unclear"]
    reason: str = Field(description="One short sentence.")


class SimilarityOutput(BaseModel):
    judgements: list[ProjectJudgement]


SYSTEM = """\
You help a small business check an experience criterion in an Indian \
government tender. For each past project, decide whether it counts as the \
"similar work" the tender asks for.

- "yes": the project's scope is the same kind of work or supply \
(e.g. supply of desktops counts for supply of computers).
- "no": clearly different work.
- "unclear": the title and description don't say enough to tell.
Judge only similarity of scope. Value, dates and client type have already \
been checked; ignore them. Answer for every project given."""

USER = """\
Tender criterion: $requirement
What counts as similar work: $similar_work

Past projects:
$projects"""

PROMPT = VersionedPrompt(
    spec=PromptSpec(
        name="experience_similarity",
        version="v1",
        system=SYSTEM,
        user_template=USER,
        effort="low",
        max_tokens=4000,
    ),
    output=SimilarityOutput,
)
