"""
session.py — In-memory session token management for Frappe MCP Server.

Flow:
  1. User calls verify_session(password) at the start of every new chat.
  2. If password matches config.json → server.session_password, a token is returned.
  3. All other tools require this token via the session_token parameter.
  4. Tokens expire after SESSION_TTL_HOURS hours (default 8).
"""

import secrets
import time
from typing import Optional

SESSION_TTL_HOURS = 8

# {token: expiry_unix_timestamp}
_sessions: dict[str, float] = {}


def create_session() -> str:
    """Generate a new session token and store it in memory."""
    _cleanup_expired()
    token = secrets.token_urlsafe(24)
    _sessions[token] = time.time() + SESSION_TTL_HOURS * 3600
    return token


def is_valid(token: str) -> bool:
    """Return True if token exists and has not expired."""
    if not token or token not in _sessions:
        return False
    if time.time() > _sessions[token]:
        _sessions.pop(token, None)
        return False
    return True


def revoke(token: str) -> None:
    """Invalidate a specific session token."""
    _sessions.pop(token, None)


def revoke_all() -> int:
    """Invalidate all active sessions. Returns count of sessions cleared."""
    count = len(_sessions)
    _sessions.clear()
    return count


def _cleanup_expired() -> None:
    now = time.time()
    expired = [t for t, exp in list(_sessions.items()) if now > exp]
    for t in expired:
        _sessions.pop(t, None)
