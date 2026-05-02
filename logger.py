"""
logger.py — Audit logger for Frappe MCP Server.

Writes structured audit lines to mcp_audit.log in the project root.
Format: TIMESTAMP | TOOL_NAME | key=value ... | ip=X | success=true/false
"""

import logging
import os
from datetime import datetime, timezone
from typing import Any, Optional

from config import get_config

_audit_logger: Optional[logging.Logger] = None


def _get_audit_logger() -> logging.Logger:
    global _audit_logger
    if _audit_logger is not None:
        return _audit_logger

    cfg = get_config()
    log_path = os.path.join(os.path.dirname(__file__), cfg.server.log_file)

    logger = logging.getLogger("mcp_audit")
    logger.setLevel(logging.INFO)
    logger.propagate = False

    if not logger.handlers:
        # File handler
        fh = logging.FileHandler(log_path, encoding="utf-8")
        fh.setLevel(logging.INFO)
        fh.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(fh)

        # Console handler (for startup visibility)
        ch = logging.StreamHandler()
        ch.setLevel(logging.INFO)
        ch.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(ch)

    _audit_logger = logger
    return logger


def audit_log(
    tool_name: str,
    ip: str,
    success: bool,
    extra: Optional[dict[str, Any]] = None,
):
    """
    Write one audit line.

    Example output:
    2024-01-15T10:30:00Z | bench_restart | bench_id=bench1 target=all | ip=1.2.3.4 | success=true
    """
    logger = _get_audit_logger()
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    extra_str = ""
    if extra:
        extra_str = " ".join(f"{k}={v}" for k, v in extra.items() if v is not None)
    line = f"{ts} | {tool_name} | {extra_str} | ip={ip} | success={str(success).lower()}"
    logger.info(line)


def now_iso() -> str:
    """Return current UTC time as ISO-8601 string."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
