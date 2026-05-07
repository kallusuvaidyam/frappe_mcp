"""
session.py — Session token + Email OTP management for Frappe MCP Server.

Flow:
  1. verify_session()           → OTP sent to configured email
  2. verify_session(code="...") → OTP verified → session_token returned
  3. All tools require session_token
  4. Sliding TTL: 2h from last tool use (resets on every valid call)
  5. OTP expires in 10 minutes, one-time use
"""

import secrets
import time

SESSION_TTL_HOURS = 2
OTP_TTL_MINUTES = 10

# {token: expiry_unix_timestamp}
_sessions: dict[str, float] = {}

# (otp_code, expiry_unix_timestamp) — only one pending OTP at a time
_pending_otp: tuple[str, float] | None = None


# ---------------------------------------------------------------------------
# OTP
# ---------------------------------------------------------------------------

def create_otp() -> str:
    """Generate a 6-digit OTP and store it with 10-minute expiry."""
    global _pending_otp
    code = f"{secrets.randbelow(1000000):06d}"
    _pending_otp = (code, time.time() + OTP_TTL_MINUTES * 60)
    return code


def verify_otp(code: str) -> bool:
    """Check OTP. Returns True if valid. Consumes the OTP (one-time use)."""
    global _pending_otp
    if not _pending_otp:
        return False
    stored_code, expiry = _pending_otp
    if time.time() > expiry:
        _pending_otp = None
        return False
    if code.strip() != stored_code:
        return False
    _pending_otp = None  # consumed — cannot reuse
    return True


def otp_pending() -> bool:
    """True if an unexpired OTP is waiting for verification."""
    if not _pending_otp:
        return False
    return time.time() <= _pending_otp[1]


# ---------------------------------------------------------------------------
# Session tokens
# ---------------------------------------------------------------------------

def create_session() -> str:
    """Generate a new session token with sliding 2h TTL."""
    _cleanup_expired()
    token = secrets.token_urlsafe(24)
    _sessions[token] = time.time() + SESSION_TTL_HOURS * 3600
    return token


def is_valid(token: str) -> bool:
    """
    Return True if token exists and has not expired.
    Resets TTL on every valid check (sliding window).
    """
    if not token or token not in _sessions:
        return False
    if time.time() > _sessions[token]:
        _sessions.pop(token, None)
        return False
    # Sliding TTL — extend by 2h from now on every valid use
    _sessions[token] = time.time() + SESSION_TTL_HOURS * 3600
    return True


def revoke(token: str) -> None:
    """Invalidate a specific session token."""
    _sessions.pop(token, None)


def revoke_all() -> int:
    """Invalidate all active sessions. Returns count cleared."""
    count = len(_sessions)
    _sessions.clear()
    return count


def _cleanup_expired() -> None:
    now = time.time()
    expired = [t for t, exp in list(_sessions.items()) if now > exp]
    for t in expired:
        _sessions.pop(t, None)
