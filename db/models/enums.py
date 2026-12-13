"""Enums shared by models and (later) Pydantic schemas."""

from enum import StrEnum


class MsmeCategory(StrEnum):
    MICRO = "micro"
    SMALL = "small"
    MEDIUM = "medium"


class CompanyDocType(StrEnum):
    GST = "gst"
    PAN = "pan"
    UDYAM = "udyam"
    ISO = "iso"
    INCORPORATION = "incorporation"
    AUDITED_FINANCIALS = "audited_financials"
    ITR = "itr"
    EXPERIENCE_CERT = "experience_cert"
    OEM_AUTHORIZATION = "oem_authorization"
    OTHER = "other"


class ClientType(StrEnum):
    CENTRAL_GOVT = "central_govt"
    STATE_GOVT = "state_govt"
    PSU = "psu"
    PRIVATE = "private"


class TenderSource(StrEnum):
    GEM = "gem"
    CPPP = "cppp"
    STATE = "state"
    MANUAL = "manual"


class TenderStatus(StrEnum):
    OPEN = "open"
    CLOSED = "closed"
    CANCELLED = "cancelled"
    AWARDED = "awarded"


class TenderDocKind(StrEnum):
    MAIN = "main"
    CORRIGENDUM = "corrigendum"
    ANNEXURE = "annexure"
    BOQ = "boq"


class ChunkKind(StrEnum):
    TEXT = "text"
    TABLE = "table"


class ParseStatus(StrEnum):
    PENDING = "pending"
    PROCESSING = "processing"
    PARSED = "parsed"
    FAILED = "failed"
    # Read, but it doesn't look like a tender (ingestion/tender_check.py): not
    # chunked or embedded unless the uploader says "analyse anyway".
    REJECTED = "rejected"


class AnalysisStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    AWAITING_DECISION = "awaiting_decision"  # graph paused at the human interrupt
    COMPLETED = "completed"
    FAILED = "failed"


class Recommendation(StrEnum):
    BID = "bid"
    NO_BID = "no_bid"
    NEEDS_REVIEW = "needs_review"


class FlagStatus(StrEnum):
    OPEN = "open"
    RESOLVED = "resolved"


class HumanDecision(StrEnum):
    BID = "bid"
    NO_BID = "no_bid"
