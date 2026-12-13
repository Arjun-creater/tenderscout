"""Reconcile extracted requirements: corrigenda, duplicates, contradictions.

Deterministic, no LLM. It runs after the citation check and before the
checkers. The extraction prompt asks the model to apply corrigenda and to
flag clashes, but a real run showed it doesn't always manage this. It kept a
₹2 crore turnover rule that a corrigendum had lowered to ₹40 lakh, listed ISO
twice, and noted a contradiction only in free text, which scoring can't use.
So code enforces what it can compare.

Each requirement gets a *criterion key*: what it constrains. Requirements
that can't be compared (technical / other, or a certificate with no document
type) get no key and are left alone.
  financial     turnover | net worth
  experience    experience (number / value of similar orders)
  certificate   the document type (ISO, GST, ...)

Rules, for requirements with the same key:
  superseded  a corrigendum states it, so the originals are replaced
              (superseded_by = the corrigendum's id). The corrigendum's quote
              must not have failed verification: an unverified quote can't
              override a verified one.
  duplicate   same values as an earlier one, so it is replaced by that one
              (the mandatory or verified copy is kept).
  conflict    different values on different pages or documents, with no
              corrigendum, so the two contradict each other (conflicts_with).
              Different values on the SAME page are left alone: that is
              usually a list of alternatives ("3 orders of 40%, or 2 of
              50%, or 1 of 80%"), not a contradiction; options the model
              labelled with one alternative_group (extraction v3) are left
              alone wherever they are.
The model's own conflict labels (extraction v2) are added on top, so a clash
is caught if either side sees it.

Nothing is deleted. Replaced requirements stay in state, marked, so a person
can see what was dropped and why, the same as a failed quote.
"""

from collections import defaultdict
from collections.abc import Iterable

from agents.state import Requirement, RequirementCategory

Key = tuple[str, ...]
Values = tuple[object, ...]


def criterion_key(r: Requirement) -> Key | None:
    match r.category:
        case RequirementCategory.FINANCIAL:
            if r.min_turnover_inr is not None:
                return ("turnover",)
            if r.min_net_worth_inr is not None:
                return ("net_worth",)
        case RequirementCategory.EXPERIENCE:
            if r.min_similar_projects is not None or r.min_project_value_inr is not None:
                return ("experience",)
        case RequirementCategory.CERTIFICATE:
            if r.doc_type is not None:
                return ("certificate", str(r.doc_type))
    return None


def criterion_values(r: Requirement) -> Values:
    match r.category:
        case RequirementCategory.FINANCIAL:
            return (r.min_turnover_inr, r.turnover_years, r.min_net_worth_inr)
        case RequirementCategory.EXPERIENCE:
            return (
                r.min_similar_projects,
                r.min_project_value_inr,
                r.experience_years,
                r.government_clients_only,
            )
    return ()  # a certificate is held or not: copies can only be duplicates


def _where(r: Requirement) -> tuple[object, int]:
    return (r.source_document_id, r.source_page)


def _keep_first(a: Requirement, b: Requirement) -> bool:
    """Of two duplicates, should `a` be the one kept? Mandatory beats optional
    (the stricter reading), then a verified quote, then the earlier one."""
    rank_a = (a.mandatory, a.citation_verified is True)
    rank_b = (b.mandatory, b.citation_verified is True)
    return rank_a >= rank_b


def reconcile(requirements: list[Requirement]) -> list[Requirement]:
    reqs = {r.id: r.model_copy(deep=True) for r in requirements}
    order = [r.id for r in requirements]

    groups: dict[Key, list[str]] = defaultdict(list)
    for rid in order:
        if (key := criterion_key(reqs[rid])) is not None:
            groups[key].append(rid)

    for ids in groups.values():
        members = [reqs[i] for i in ids]
        amending = [r for r in members if r.from_corrigendum and r.citation_verified is not False]
        if amending:
            # The newest corrigendum is cited first (retrieval puts corrigenda
            # first, newest first), so the first one stands for the group.
            winner = amending[0]
            for r in members:
                if r is winner or (r.from_corrigendum and r in amending):
                    continue
                r.superseded_by = winner.id
                r.superseded_reason = (
                    f"Replaced by {winner.id} (corrigendum, p. {winner.source_page})."
                )
            members = [r for r in members if r.active]

        _mark_duplicates(members)
        _mark_conflicts([r for r in members if r.active])

    _apply_model_labels([reqs[i] for i in order])
    return [reqs[i] for i in order]


def _mark_duplicates(members: list[Requirement]) -> None:
    kept: list[Requirement] = []
    for r in members:
        if not r.active:
            continue
        twin = next((k for k in kept if criterion_values(k) == criterion_values(r)), None)
        if twin is None:
            kept.append(r)
            continue
        keep, drop = (twin, r) if _keep_first(twin, r) else (r, twin)
        drop.superseded_by = keep.id
        drop.superseded_reason = f"Same criterion as {keep.id}."
        if keep is r:
            kept[kept.index(twin)] = r


def _link(a: Requirement, b: Requirement) -> None:
    if b.id not in a.conflicts_with:
        a.conflicts_with.append(b.id)
    if a.id not in b.conflicts_with:
        b.conflicts_with.append(a.id)


def _mark_conflicts(members: list[Requirement]) -> None:
    for i, a in enumerate(members):
        for b in members[i + 1 :]:
            if (
                criterion_values(a) != criterion_values(b)
                and _where(a) != _where(b)
                and not _alternatives(a, b)
            ):
                _link(a, b)


def _alternatives(a: Requirement, b: Requirement) -> bool:
    """Options of one either/or criterion (extraction v3): different values by design."""
    return bool(a.alternative_group) and (
        (a.alternative_group or "").strip().lower() == (b.alternative_group or "").strip().lower()
    )


def _apply_model_labels(reqs: Iterable[Requirement]) -> None:
    labelled: dict[str, list[Requirement]] = defaultdict(list)
    for r in reqs:
        if r.active and r.conflict_label:
            labelled[r.conflict_label.strip().lower()].append(r)
    for group in labelled.values():
        # A corrigendum settles a clash; the rules above already handled it.
        if any(r.from_corrigendum for r in group):
            continue
        for i, a in enumerate(group):
            for b in group[i + 1 :]:
                _link(a, b)


def conflict_groups(requirements: list[Requirement]) -> list[list[str]]:
    """Connected groups of active requirements that contradict each other,
    in extraction order: [["R2", "R7"], ...]."""
    active = {r.id: r for r in requirements if r.active}
    seen: set[str] = set()
    out: list[list[str]] = []
    for r in requirements:
        if r.id in seen or not r.active or not r.conflicts_with:
            continue
        group, todo = [], [r.id]
        while todo:
            rid = todo.pop()
            if rid in seen or rid not in active:
                continue
            seen.add(rid)
            group.append(rid)
            todo += active[rid].conflicts_with
        out.append(sorted(group, key=lambda x: int(x[1:]) if x[1:].isdigit() else 0))
    return out
