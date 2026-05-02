"""
security.py — Centralised security middleware for Frappe MCP Server.

Provides:
  - bench_id / site validation (no path traversal)
  - blocked command / expression scanning
  - rate limiting (in-memory, per IP)
  - safe subprocess argument builder
"""

import time
from collections import defaultdict
from typing import Optional

from config import get_config


# ---------------------------------------------------------------------------
# Rate Limiter
# ---------------------------------------------------------------------------

class RateLimiter:
    """Simple in-memory sliding-window rate limiter (per IP)."""

    def __init__(self):
        self._window: dict[str, list[float]] = defaultdict(list)

    def check(self, ip: str) -> tuple[bool, int]:
        """
        Returns (allowed: bool, retry_after_seconds: int).
        Cleans up expired timestamps on each check.
        """
        cfg = get_config()
        limit = cfg.security.rate_limit_per_minute
        now = time.time()
        window = 60.0

        calls = self._window[ip]
        # remove timestamps older than 60 s
        self._window[ip] = [t for t in calls if now - t < window]

        if len(self._window[ip]) >= limit:
            oldest = self._window[ip][0]
            retry_after = int(window - (now - oldest)) + 1
            return False, retry_after

        self._window[ip].append(now)
        return True, 0


rate_limiter = RateLimiter()


# ---------------------------------------------------------------------------
# Input Validators
# ---------------------------------------------------------------------------

def validate_bench_id(bench_id: str) -> dict:
    """
    Validate bench_id is known. Returns error dict on failure, empty dict on success.
    Prevents path traversal — only exact IDs from config are accepted.
    """
    cfg = get_config()
    if not bench_id or not isinstance(bench_id, str):
        return {"error": "bench_id is required and must be a string."}
    # Strip and reject anything with path-like characters
    if "/" in bench_id or "\\" in bench_id or ".." in bench_id:
        return {"error": f"Invalid bench_id '{bench_id}' — path separators are not allowed."}
    if bench_id not in cfg.benches:
        valid = ", ".join(cfg.bench_ids())
        return {
            "error": f"Unknown bench_id '{bench_id}'. Valid options: [{valid}]",
            "hint": "Check config.json → benches[].id",
        }
    return {}


def validate_site(site: str, bench_id: Optional[str] = None) -> dict:
    """
    Basic site name validation. Does NOT require site to be in credentials
    (some tools discover sites from the filesystem). Rejects traversal attempts.
    """
    if not site or not isinstance(site, str):
        return {"error": "site is required and must be a string."}
    if "/" in site or "\\" in site or ".." in site:
        return {"error": f"Invalid site name '{site}' — path characters are not allowed."}
    return {}


# ---------------------------------------------------------------------------
# Command Security
# ---------------------------------------------------------------------------

def validate_bench_command(command_parts: list[str]) -> dict:
    """
    Check that no blocked command token appears in the argument list.
    command_parts should be the full argv list (bench_cmd + args).
    Returns error dict on block, empty dict if safe.
    """
    cfg = get_config()
    blocked = cfg.security.blocked_commands
    joined = " ".join(command_parts).lower()
    for token in blocked:
        if token.lower() in joined:
            return {
                "error": f"Command blocked by security policy: contains '{token}'.",
                "blocked": True,
                "block_reason": f"Token '{token}' is in config.security.blocked_commands",
            }
    return {}


def scan_expression(expression: str) -> dict:
    """
    Scan a Python expression intended for bench execute.
    Returns:
      { "blocked": True, "block_reason": "..." }   — hard block
      { "blocked": False, "warning": "..." }         — soft warn
      { "blocked": False }                           — clean
    """
    cfg = get_config()
    expr_lower = expression.lower()

    # Hard blocks
    hard_blocked = [
        "drop", "delete from", "truncate",
        "os.system", "subprocess", "__import__",
        "open(", "rm ", "shutil.rmtree",
        "exec(", "eval(",
    ]
    # Merge with config blocked_expressions (case-insensitive)
    config_blocked = [b.lower() for b in cfg.security.blocked_expressions]
    all_blocked = set(hard_blocked + config_blocked)

    for token in all_blocked:
        if token in expr_lower:
            return {
                "blocked": True,
                "block_reason": (
                    f"Expression contains blocked pattern '{token}'. "
                    "Destructive or unsafe operations are not permitted via bench execute."
                ),
            }

    # Soft warnings
    warnings_triggered = []
    for token in cfg.security.warn_before_execute:
        if token.lower() in expr_lower:
            warnings_triggered.append(token)

    if warnings_triggered:
        return {
            "blocked": False,
            "warning": (
                f"Expression contains potentially mutating calls: {warnings_triggered}. "
                "Proceeding — double-check the expression before using in production."
            ),
        }

    return {"blocked": False}


# ---------------------------------------------------------------------------
# Rate Limit Check Helper
# ---------------------------------------------------------------------------

def check_rate_limit(ip: str) -> dict:
    """Returns error dict if rate-limited, empty dict if allowed."""
    allowed, retry_after = rate_limiter.check(ip)
    if not allowed:
        return {
            "error": f"Rate limit exceeded. Maximum {get_config().security.rate_limit_per_minute} requests/minute.",
            "retry_after_seconds": retry_after,
        }
    return {}
