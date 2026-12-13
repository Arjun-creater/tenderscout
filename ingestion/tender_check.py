"""Does an uploaded PDF look like a tender? A cheap gate before embedding.

Anyone with an account can upload any PDF. A resume or a bank statement would
otherwise be chunked, embedded and analysed: wasted embedding and LLM calls,
and nonsense on screen. So after the text is read, and before anything is
embedded, we look for the vocabulary every tender shares.

Words are grouped by what they are evidence of (a notice to bidders, a
security deposit, eligibility rules, a submission process, a procurement), and
we count *groups*, not words: a resume can mention "experience" ten times, but
it won't also talk about an EMD, a bid due date and a scope of work. No LLM is
involved, so the check is free, instant and reproducible.

It's a heuristic and will sometimes be wrong, so it never deletes anything:
the document is marked "rejected" with a reason, and the uploader can choose
"Analyse anyway" (TenderDocument.skip_tender_check) to override it.
"""

import re
from dataclasses import dataclass

from db.models.enums import TenderDocKind
from ingestion.parsing.types import ParsedDocument

# Pattern per group. Case-insensitive; Hindi terms included because many
# central tenders are bilingual.
TERM_GROUPS: dict[str, re.Pattern[str]] = {
    "notice": re.compile(
        r"\btenders?\b|\bbids?\b|\bbidders?\b|\bNIT\b|\bRF[PQ]\b|request for (proposal|quotation)"
        r"|\be-?tendering\b|notice inviting|निविदा|बोली",
        re.IGNORECASE,
    ),
    "security": re.compile(
        r"\bEMD\b|earnest money|bid security|bid securing|\bPBG\b"
        r"|performance (bank )?(guarantee|security)|security deposit|tender fee|बयाना",
        re.IGNORECASE,
    ),
    "eligibility": re.compile(
        r"eligib|qualification criteria|pre-?qualification|\bturnover\b|similar works?\b"
        r"|experience criteria|पात्रता",
        re.IGNORECASE,
    ),
    "submission": re.compile(
        r"bid submission|submission of (bids?|tenders?|offers?)|due date|last date|closing date"
        r"|bid opening|opening of (bids?|tenders?)|technical bid|financial bid|price bid|pre-?bid"
        r"|bid end date|bid validity|bids? (shall|must|should|will) be submitted|submitted online"
        r"|\bbid due\b",
        re.IGNORECASE,
    ),
    "procurement": re.compile(
        r"procurement|supply of|scope of (the )?work|conditions of contract|\bGCC\b|\bSCC\b"
        r"|\bGeM\b|\bCPPP\b|\bBoQ\b|bill of quantities|purchaser|\bbuyer\b|contractor|work order"
        r"|award of (the )?contract|liquidated damages|estimated cost|technical specifications",
        re.IGNORECASE,
    ),
}

# Extra evidence for the documents that come *after* a tender. A corrigendum or a
# BoQ is short and talks about the change or the items, not the whole process.
FOLLOW_UP_GROUPS: dict[str, re.Pattern[str]] = {
    "amendment": re.compile(
        r"corrigend|addend|amendment|extension of (the )?(due|last|closing) date|शुद्धिपत्र",
        re.IGNORECASE,
    ),
    "schedule": re.compile(
        r"\bquantity\b|\bqty\b|unit rate|item description|schedule of (rates|requirements)",
        re.IGNORECASE,
    ),
}

# A main tender document should show at least this many groups, one of them
# the notice itself. Follow-up documents (corrigendum, annexure, BoQ) need fewer.
MAIN_MIN_GROUPS = 3
FOLLOW_UP_MIN_GROUPS = 2

# Enough to decide; a 300-page tender says all of this in its first pages.
MAX_PAGES_READ = 40

GROUP_LABELS = {
    "notice": "a notice to bidders",
    "security": "EMD / bid security",
    "eligibility": "eligibility criteria",
    "submission": "bid submission dates",
    "procurement": "scope of work / procurement terms",
    "amendment": "an amendment or corrigendum",
    "schedule": "a schedule of items",
}


@dataclass(frozen=True)
class TenderCheck:
    ok: bool
    found: tuple[str, ...]  # group names that matched
    reason: str | None = None  # why it failed, in words the uploader understands


def _text(doc: ParsedDocument) -> str:
    parts: list[str] = []
    for page in doc.pages[:MAX_PAGES_READ]:
        parts.extend(page.blocks)
        parts.extend(page.tables)
    return "\n".join(parts)


def check_tender(doc: ParsedDocument, kind: TenderDocKind = TenderDocKind.MAIN) -> TenderCheck:
    text = _text(doc)
    main = kind is TenderDocKind.MAIN
    groups = TERM_GROUPS if main else TERM_GROUPS | FOLLOW_UP_GROUPS
    found = tuple(name for name, pattern in groups.items() if pattern.search(text))

    if main:
        ok = "notice" in found and len(found) >= MAIN_MIN_GROUPS
        needed = MAIN_MIN_GROUPS
    else:
        ok = len(found) >= FOLLOW_UP_MIN_GROUPS
        needed = FOLLOW_UP_MIN_GROUPS
    if ok:
        return TenderCheck(True, found)

    seen = ", ".join(GROUP_LABELS[g] for g in found) if found else "none of them"
    what = "a tender document" if main else f"a tender {kind.value}"
    reason = (
        f"This doesn't look like {what}. Tenders mention things like an EMD, eligibility "
        f"criteria, bid submission dates and the scope of work; we found {seen} "
        f'(at least {needed} expected). If it really is a tender, choose "Analyse anyway".'
    )
    return TenderCheck(False, found, reason)
