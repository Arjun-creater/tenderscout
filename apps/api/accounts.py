"""Accounts: password hashing, login sessions, lockout and password resets.

Plain functions over an AsyncSession, so the API routes stay thin and the
rules are tested without HTTP.

Design notes (the interview version):
- Passwords: argon2id (argon2-cffi defaults, the OWASP-recommended choice).
  It is deliberately slow and memory-hard, so a stolen hash is expensive to
  guess. `needs_rehash` upgrades old hashes at the next login.
- Session tokens: 32 random bytes (secrets.token_urlsafe). The database keeps
  only SHA-256(token): fast to look up, useless if leaked. A random 256-bit
  token can't be brute-forced, so it needs no slow hash, unlike a password.
  Server-side sessions (not JWTs) so logout and "log out everywhere" after a
  password reset take effect at once.
- No account enumeration: a wrong email and a wrong password give the same
  error, and an unknown email still runs one argon2 verify, so the response
  time doesn't tell them apart either. Password reset always says "sent".
- Lockout: MAX_FAILED wrong passwords in a row lock the account for
  LOCK_MINUTES. It slows guessing on one account without a Redis rate limiter.
- The demo account (DEMO_EMAIL) is shared by every visitor, so its password
  can't be reset or changed: nobody can lock the others out of it.
"""

import contextlib
import hashlib
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import get_settings
from db.models import Company, PasswordReset, User, UserSession

MAX_FAILED = 10
LOCK_MINUTES = 15
SHORT_SESSION = timedelta(hours=12)  # "Keep me logged in" unticked
LONG_SESSION = timedelta(days=30)  # ticked
RESET_VALID = timedelta(minutes=30)

_hasher = PasswordHasher()
# Verified against when the email is unknown, so that path costs the same.
_DUMMY_HASH = _hasher.hash("not-a-real-password-0")

PASSWORD_RULE = "At least 8 characters, with a number."
MOBILE_RE = re.compile(r"^[6-9]\d{9}$")  # Indian mobile, without +91


class AuthError(Exception):
    """Safe to show to the person: says what to do, never which part was wrong."""


def password_problem(password: str) -> str | None:
    if len(password) < 8 or len(password) > 128 or not any(c.isdigit() for c in password):
        return PASSWORD_RULE
    return None


def normalize_email(email: str) -> str:
    return email.strip().lower()


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class NewSession:
    token: str  # shown once, to the client; only its hash is stored
    expires_at: datetime


def is_demo_email(email: str) -> bool:
    """The shared demo account (settings.demo_email), if demo mode is on."""
    demo = get_settings().demo_email
    return bool(demo) and normalize_email(email) == normalize_email(demo or "")


async def demo_login(s: AsyncSession) -> NewSession | None:
    """A session for the demo account, no password: the "Try the demo" button.
    None when demo mode is off or its account doesn't exist. Always short (12 h)."""
    demo = get_settings().demo_email
    if not demo:
        return None
    user = await s.scalar(select(User).where(User.email == normalize_email(demo)))
    if user is None:
        return None
    user.last_login_at = now()
    return await _new_session(s, user, remember=False)


async def _new_session(s: AsyncSession, user: User, remember: bool) -> NewSession:
    token = secrets.token_urlsafe(32)
    expires = now() + (LONG_SESSION if remember else SHORT_SESSION)
    s.add(UserSession(user_id=user.id, token_hash=hash_token(token), expires_at=expires))
    return NewSession(token, expires)


async def signups_in_last_hour(s: AsyncSession) -> int:
    return (
        await s.scalar(select(func.count()).where(User.created_at >= now() - timedelta(hours=1)))
        or 0
    )


async def signup(
    s: AsyncSession,
    *,
    email: str,
    password: str,
    full_name: str,
    company_name: str,
    mobile: str | None,
    wants_telegram_digest: bool,
) -> tuple[User, NewSession]:
    """A new user and their company, logged in. The caller commits."""
    if problem := password_problem(password):
        raise AuthError(problem)
    email = normalize_email(email)
    if await s.scalar(select(User.id).where(User.email == email)):
        # Telling a person their email is taken does reveal that it exists.
        # Signup can't avoid that without email verification; login and
        # reset don't reveal it.
        raise AuthError("An account with this email already exists. Log in instead.")
    company = Company(name=company_name.strip(), contact_name=full_name.strip(), notify_email=email)
    s.add(company)
    await s.flush()
    user = User(
        email=email,
        full_name=full_name.strip(),
        mobile=f"+91{mobile}" if mobile else None,
        password_hash=_hasher.hash(password),
        company_id=company.id,
        wants_telegram_digest=wants_telegram_digest,
        last_login_at=now(),
    )
    s.add(user)
    await s.flush()
    return user, await _new_session(s, user, remember=False)


async def add_user(
    s: AsyncSession, *, email: str, password: str, full_name: str, company: Company
) -> User:
    """A login for an existing company (scripts/create_user.py). The caller commits."""
    if problem := password_problem(password):
        raise AuthError(problem)
    email = normalize_email(email)
    if await s.scalar(select(User.id).where(User.email == email)):
        raise AuthError(f"{email} already has an account.")
    user = User(
        email=email,
        full_name=full_name,
        password_hash=_hasher.hash(password),
        company_id=company.id,
    )
    s.add(user)
    await s.flush()
    return user


BAD_LOGIN = "Wrong email or password."


async def login(s: AsyncSession, *, email: str, password: str, remember: bool) -> NewSession:
    """A new session, or AuthError. The caller commits (also on failure:
    the failed-attempt count must be saved)."""
    user = await s.scalar(select(User).where(User.email == normalize_email(email)))
    t = now()
    if user is None:
        with contextlib.suppress(VerificationError):
            _hasher.verify(_DUMMY_HASH, password)  # same work as a real check
        raise AuthError(BAD_LOGIN)
    if user.locked_until and user.locked_until > t:
        raise AuthError(
            f"Too many wrong passwords. Try again in {LOCK_MINUTES} minutes, "
            "or reset your password."
        )
    try:
        _hasher.verify(user.password_hash, password)
    except (VerificationError, InvalidHashError):
        user.failed_logins += 1
        if user.failed_logins >= MAX_FAILED:
            user.failed_logins = 0
            user.locked_until = t + timedelta(minutes=LOCK_MINUTES)
        raise AuthError(BAD_LOGIN) from None
    if _hasher.check_needs_rehash(user.password_hash):
        user.password_hash = _hasher.hash(password)
    user.failed_logins = 0
    user.locked_until = None
    user.last_login_at = t
    return await _new_session(s, user, remember)


async def user_for_token(s: AsyncSession, token: str) -> User | None:
    """The user a session token belongs to, if the session is still valid."""
    return await s.scalar(
        select(User)
        .join(UserSession, UserSession.user_id == User.id)
        .where(UserSession.token_hash == hash_token(token), UserSession.expires_at > now())
    )


async def logout(s: AsyncSession, token: str) -> None:
    await s.execute(delete(UserSession).where(UserSession.token_hash == hash_token(token)))


async def start_reset(
    s: AsyncSession, email: str, max_per_hour: int = 3
) -> tuple[User, str] | None:
    """(user, one-time token) to email, or None for an unknown email, or when
    this account already got `max_per_hour` reset emails in the last hour (so
    the form can't be used to flood someone's inbox). The caller says "sent"
    either way, so neither case reveals anything."""
    user = await s.scalar(select(User).where(User.email == normalize_email(email)))
    if user is None or is_demo_email(user.email):
        return None
    recent = await s.scalar(
        select(func.count()).where(
            PasswordReset.user_id == user.id,
            PasswordReset.created_at >= now() - timedelta(hours=1),
        )
    )
    if (recent or 0) >= max_per_hour:
        return None
    token = secrets.token_urlsafe(32)
    expires = now() + RESET_VALID
    s.add(PasswordReset(user_id=user.id, token_hash=hash_token(token), expires_at=expires))
    return user, token


async def finish_reset(s: AsyncSession, token: str, password: str) -> None:
    """Set the new password, spend the token, and log out every session."""
    if problem := password_problem(password):
        raise AuthError(problem)
    reset = await s.scalar(
        select(PasswordReset).where(
            PasswordReset.token_hash == hash_token(token),
            PasswordReset.used_at.is_(None),
            PasswordReset.expires_at > now(),
        )
    )
    if reset is None:
        raise AuthError("This reset link has expired or was already used. Ask for a new one.")
    user = await s.get(User, reset.user_id)
    assert user is not None  # FK with ON DELETE CASCADE
    if is_demo_email(user.email):
        raise AuthError("The demo account's password can't be changed.")
    reset.used_at = now()
    user.password_hash = _hasher.hash(password)
    user.failed_logins = 0
    user.locked_until = None
    # Whoever knew the old password is logged out too.
    await s.execute(delete(UserSession).where(UserSession.user_id == user.id))
