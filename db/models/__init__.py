"""Import every model here so Base.metadata is complete for Alembic autogenerate."""

from db.base import Base
from db.models.analysis import Analysis, Match
from db.models.audit import AuditLog
from db.models.company import Company, CompanyDocument, DocumentFlag, PastProject
from db.models.tender import Tender, TenderChunk, TenderDocument

__all__ = [
    "Analysis",
    "AuditLog",
    "Base",
    "Company",
    "CompanyDocument",
    "DocumentFlag",
    "Match",
    "PastProject",
    "Tender",
    "TenderChunk",
    "TenderDocument",
]
