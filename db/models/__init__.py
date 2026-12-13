"""Import every model here so Base.metadata is complete for Alembic autogenerate."""

from db.base import Base
from db.models.analysis import Analysis, Match, MatchRun
from db.models.audit import AuditLog
from db.models.company import Company, CompanyDocument, DocumentFlag, PastProject
from db.models.tender import Tender, TenderChunk, TenderDocument
from db.models.user import PasswordReset, User, UserSession

__all__ = [
    "Analysis",
    "AuditLog",
    "Base",
    "Company",
    "CompanyDocument",
    "DocumentFlag",
    "Match",
    "MatchRun",
    "PasswordReset",
    "PastProject",
    "Tender",
    "TenderChunk",
    "TenderDocument",
    "User",
    "UserSession",
]
