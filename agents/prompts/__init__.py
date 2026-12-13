"""Prompt registry: which version of each prompt the graph uses right now.

PROMPT_SET is stored in analyses.prompt_version, and each LLM call's
audit_log row names its exact prompt (e.g. 'llm.extract_requirements@v1').
Bump PROMPT_SET whenever any entry below changes version, so an analysis
row alone tells you which prompts produced it.

versions.lock.json pins a fingerprint per prompt version; a test fails if a
prompt's text or schema changes without a new version. Update it with
`uv run python -m agents.prompts --lock`.
"""

from agents.prompts import (
    draft_documents_v1,
    draft_documents_v2,
    experience_similarity_v1,
    extract_requirements_v1,
    extract_requirements_v2,
    extract_requirements_v3,
    match_rerank_v1,
    qa_v1,
    risk_analysis_v1,
)
from agents.prompts.base import VersionedPrompt

PROMPT_SET = "bid-v4"  # v4: extract_requirements@v3 (Phase 10)
# v3: extract_requirements@v2, draft_documents@v2 (Phase 5.1)
# v2: added qa@v1 and draft_documents@v1
# The matching graph's prompts, stored in match_runs.prompt_version and matches.
MATCH_PROMPT_SET = "match-v1"

EXTRACT_REQUIREMENTS = extract_requirements_v3.PROMPT
EXPERIENCE_SIMILARITY = experience_similarity_v1.PROMPT
RISK_ANALYSIS = risk_analysis_v1.PROMPT
QA = qa_v1.PROMPT
DRAFT_DOCUMENTS = draft_documents_v2.PROMPT
MATCH_RERANK = match_rerank_v1.PROMPT

# Every version ever shipped, current or not: the lock covers all of them.
ALL_PROMPTS: list[VersionedPrompt] = [  # type: ignore[type-arg]
    extract_requirements_v1.PROMPT,
    extract_requirements_v2.PROMPT,
    extract_requirements_v3.PROMPT,
    experience_similarity_v1.PROMPT,
    risk_analysis_v1.PROMPT,
    qa_v1.PROMPT,
    draft_documents_v1.PROMPT,
    draft_documents_v2.PROMPT,
    match_rerank_v1.PROMPT,
]

__all__ = [
    "ALL_PROMPTS",
    "DRAFT_DOCUMENTS",
    "EXPERIENCE_SIMILARITY",
    "EXTRACT_REQUIREMENTS",
    "MATCH_PROMPT_SET",
    "MATCH_RERANK",
    "PROMPT_SET",
    "QA",
    "RISK_ANALYSIS",
    "VersionedPrompt",
]
