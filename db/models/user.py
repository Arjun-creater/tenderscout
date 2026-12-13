"""Accounts: who logs in, their sessions, and password-reset tokens.

One user belongs to one company (the MSME they bid for). Session and reset
tokens are stored only as SHA-256 hashes: a leaked table can't be used to log
in, and a token is still a quick indexed lookup (unlike a password, a random
256-bit token needs no slow hash).
"""

import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column

from db.base import Base, IdMixin, TimestampMixin


class User(IdMixin, TimestampMixin, Base):
    __tablename__ = "users"

    # Stored lowercased, so "A@x.in" and "a@x.in" are one account.
    email: Mapped[str] = mapped_column(String(320), unique=True)
    full_name: Mapped[str] = mapped_column(String(255))
    mobile: Mapped[str | None] = mapped_column(String(16))  # +91XXXXXXXXXX
    password_hash: Mapped[str] = mapped_column(String(255))  # argon2id, see core/auth.py
    company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), index=True
    )
    # Asked at signup; the chat itself is linked later (Telegram needs a chat id).
    wants_telegram_digest: Mapped[bool] = mapped_column(default=False)
    # Brute-force brake: after too many wrong passwords in a row, logins
    # wait until locked_until (core/auth.py).
    failed_logins: Mapped[int] = mapped_column(default=0)
    locked_until: Mapped[datetime | None]
    last_login_at: Mapped[datetime | None]


class UserSession(IdMixin, Base):
    """One logged-in browser. Deleting the row logs it out at once."""

    __tablename__ = "user_sessions"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class PasswordReset(IdMixin, Base):
    """A one-time link sent by email. Used once, or expires."""

    __tablename__ = "password_resets"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
