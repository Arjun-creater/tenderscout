"""Output models for company-mcp (each becomes the tool's JSON outputSchema)."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from db.models.enums import ClientType, CompanyDocType, MsmeCategory


class FinancialYearTurnover(BaseModel):
    financial_year: str = Field(description="Indian FY, e.g. '2024-25' (April-March).")
    turnover: Decimal = Field(description="INR")


class CompanyProfile(BaseModel):
    company_id: uuid.UUID
    name: str
    gstin: str | None
    pan: str | None
    udyam_no: str | None = Field(description="Udyam (MSME) registration number.")
    msme_category: MsmeCategory | None
    state: str | None
    operating_states: list[str]
    sectors: list[str]
    keywords: list[str]
    annual_turnover: list[FinancialYearTurnover] = Field(description="Newest year first.")
    average_turnover_last_3_fy: Decimal | None = Field(
        description="Mean of the latest (up to) 3 financial years on record, INR. "
        "Tenders usually ask for exactly this."
    )
    turnover_years_used: list[str]
    turnover_note: str | None = Field(
        description="Set when fewer than 3 years are on record, so the average is weaker evidence."
    )
    net_worth: Decimal | None = Field(description="INR")
    min_tender_value: Decimal | None = Field(
        default=None, description="Matching preference, INR: smallest tender worth seeing."
    )
    max_tender_value: Decimal | None = Field(
        default=None, description="Matching preference, INR: largest tender worth seeing."
    )
    document_count: int
    past_project_count: int
    open_flag_count: int = Field(description="Documents flagged as missing and not yet resolved.")


DocumentStatus = Literal["valid", "expired", "no_expiry"]


class CompanyDocumentInfo(BaseModel):
    document_id: uuid.UUID
    doc_type: CompanyDocType
    title: str
    issued_on: date | None
    valid_until: date | None
    status: DocumentStatus = Field(description="Relative to the requested valid_on date.")
    days_until_expiry: int | None = Field(description="From valid_on; negative if already expired.")


class CompanyDocumentsResult(BaseModel):
    company_id: uuid.UUID
    valid_on: date
    documents: list[CompanyDocumentInfo]


class PastProjectInfo(BaseModel):
    project_id: uuid.UUID
    title: str
    client_name: str
    client_type: ClientType
    is_government: bool = Field(description="Central/state government or PSU client.")
    value: Decimal = Field(description="INR")
    start_date: date | None
    end_date: date | None
    description: str | None
    has_completion_certificate: bool = Field(
        description="Tenders usually accept experience only with a completion certificate."
    )


class PastProjectsResult(BaseModel):
    company_id: uuid.UUID
    projects: list[PastProjectInfo] = Field(description="Most recently completed first.")
    total_value: Decimal = Field(description="Sum of the returned projects, INR.")


class FlagResult(BaseModel):
    flag_id: uuid.UUID
    status: Literal["created", "already_open"]
    company_id: uuid.UUID
    tender_id: uuid.UUID | None
    doc_type: CompanyDocType


class MatchHistory(BaseModel):
    company_id: uuid.UUID
    scored_tender_ids: list[uuid.UUID] = Field(
        description="Tenders already scored by the LLM for this company: don't pay twice."
    )
