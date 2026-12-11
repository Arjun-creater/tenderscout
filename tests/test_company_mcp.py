"""company-mcp tools through a real MCP client (in-memory transport)."""

import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from db.models import DocumentFlag
from mcp_servers.company_mcp.server import document_status, turnover_by_year
from tests.conftest import McpTestClient, call_error, call_ok

DESKTOPS = "DEMO-DESKTOPS-2026"


# --- pure helpers (no DB) ---------------------------------------------------------


def test_turnover_by_year_sorts_newest_first_and_skips_bad_keys() -> None:
    years = turnover_by_year({"2022-23": "1.00", "FY24": "9", "2024-25": 3, "2023-24": None})
    assert [(y.financial_year, y.turnover) for y in years] == [
        ("2024-25", Decimal(3)),
        ("2022-23", Decimal("1.00")),
    ]


def test_document_status() -> None:
    today = date(2026, 12, 11)
    assert document_status(None, today) == "no_expiry"
    assert document_status(today, today) == "valid"  # valid through its last day
    assert document_status(today - timedelta(days=1), today) == "expired"


# --- tools ------------------------------------------------------------------------


@pytest.mark.db
async def test_get_profile_computes_three_year_average(
    company_client: McpTestClient, demo: dict[str, uuid.UUID]
) -> None:
    out = await call_ok(company_client, "get_profile", {"company_id": str(demo["company"])})

    assert out["name"] == "Sharma Electricals Pvt Ltd"
    assert out["msme_category"] == "small"
    assert [y["financial_year"] for y in out["annual_turnover"]] == [
        "2024-25",
        "2023-24",
        "2022-23",
    ]
    # (61 + 56 + 42) lakh / 3 = 53 lakh
    assert out["average_turnover_last_3_fy"] == "5300000.00"
    assert out["turnover_note"] is None
    assert (out["document_count"], out["past_project_count"], out["open_flag_count"]) == (5, 3, 0)


@pytest.mark.db
async def test_list_documents_judges_validity_on_the_given_date(
    company_client: McpTestClient, demo: dict[str, uuid.UUID]
) -> None:
    cid = str(demo["company"])
    today = await call_ok(company_client, "list_documents", {"company_id": cid})
    by_type = {d["doc_type"]: d for d in today["documents"]}
    assert by_type["iso"]["status"] == "expired"
    assert by_type["iso"]["days_until_expiry"] == -30
    assert by_type["gst"]["status"] == "no_expiry"
    assert by_type["audited_financials"]["status"] == "valid"

    # Financials expire in 200 days: fine today, expired for a deadline a year out.
    later = (date.today() + timedelta(days=365)).isoformat()
    out = await call_ok(
        company_client,
        "list_documents",
        {"company_id": cid, "doc_type": "audited_financials", "valid_on": later},
    )
    assert [d["status"] for d in out["documents"]] == ["expired"]
    assert out["valid_on"] == later


@pytest.mark.db
async def test_get_past_projects_filters(
    company_client: McpTestClient, demo: dict[str, uuid.UUID]
) -> None:
    cid = str(demo["company"])
    every = await call_ok(company_client, "get_past_projects", {"company_id": cid})
    assert len(every["projects"]) == 3
    assert every["total_value"] == "5600000.00"
    ends = [p["end_date"] for p in every["projects"]]
    assert ends == sorted(ends, reverse=True)  # most recent first

    govt = await call_ok(
        company_client,
        "get_past_projects",
        {"company_id": cid, "government_only": True, "min_value": "2000000"},
    )
    assert [p["client_name"] for p in govt["projects"]] == [
        "Northern Railway",
        "Directorate of Education, GNCTD",
    ]
    assert all(p["is_government"] and p["has_completion_certificate"] for p in govt["projects"])

    recent = await call_ok(
        company_client,
        "get_past_projects",
        {"company_id": cid, "completed_after": (date.today() - timedelta(days=365)).isoformat()},
    )
    assert len(recent["projects"]) == 2


@pytest.mark.db
async def test_flag_missing_document_is_idempotent(
    company_client: McpTestClient,
    demo: dict[str, uuid.UUID],
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    args = {
        "company_id": str(demo["company"]),
        "tender_id": str(demo[DESKTOPS]),
        "doc_type": "iso",
        "reason": "Clause 2.3 (page 2) requires a valid ISO 9001; ours expired.",
    }
    first = await call_ok(company_client, "flag_missing_document", args)
    second = await call_ok(company_client, "flag_missing_document", args)

    assert first["status"] == "created"
    assert second["status"] == "already_open"
    assert second["flag_id"] == first["flag_id"]
    async with sessions() as s:
        flags = list(await s.scalars(select(DocumentFlag)))
    assert len(flags) == 1

    # A company-wide flag (no tender) for the same doc type is a separate flag,
    # and is itself deduplicated (NULLS NOT DISTINCT on the partial index).
    no_tender = {k: v for k, v in args.items() if k != "tender_id"}
    a = await call_ok(company_client, "flag_missing_document", no_tender)
    b = await call_ok(company_client, "flag_missing_document", no_tender)
    assert (a["status"], b["status"]) == ("created", "already_open")

    profile = await call_ok(company_client, "get_profile", {"company_id": str(demo["company"])})
    assert profile["open_flag_count"] == 2


@pytest.mark.db
async def test_flag_validates_references(
    company_client: McpTestClient, demo: dict[str, uuid.UUID]
) -> None:
    base = {"company_id": str(demo["company"]), "doc_type": "iso", "reason": "needed for bid"}
    assert "No tender" in await call_error(
        company_client, "flag_missing_document", {**base, "tender_id": str(uuid.uuid4())}
    )
    assert "reason" in await call_error(
        company_client, "flag_missing_document", {**base, "reason": "x"}
    )
    assert "doc_type" in await call_error(
        company_client, "flag_missing_document", {**base, "doc_type": "passport"}
    )


@pytest.mark.db
async def test_unknown_company_is_a_tool_error(company_client: McpTestClient) -> None:
    for tool in ("get_profile", "list_documents", "get_past_projects"):
        message = await call_error(company_client, tool, {"company_id": str(uuid.uuid4())})
        assert "No company with id" in message
