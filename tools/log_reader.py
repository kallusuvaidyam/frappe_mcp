"""
tools/log_reader.py — Read and filter Frappe site and bench log files.

Phase 1:  get_logs  (fully implemented)
"""

import os
import subprocess
from datetime import datetime, timedelta, timezone
from typing import Optional

from config import get_config
from logger import audit_log, now_iso
from security import validate_bench_id, validate_site


# ---------------------------------------------------------------------------
# Log file path resolution
# ---------------------------------------------------------------------------

LOG_TYPE_PATHS = {
    "error":     "sites/{site}/logs/web.error.log",
    "scheduler": "sites/{site}/logs/scheduler.log",
    "worker":    "sites/{site}/logs/worker.log",
    "web":       "sites/{site}/logs/web.log",
    "bench":     "logs/bench.log",   # no site needed
}

VALID_LOG_TYPES = set(LOG_TYPE_PATHS.keys())


def _resolve_log_path(bench_path: str, log_type: str, site: Optional[str]) -> tuple[str, Optional[str]]:
    """
    Returns (absolute_log_path, error_message_or_None).
    """
    template = LOG_TYPE_PATHS[log_type]

    if log_type == "bench":
        path = os.path.join(bench_path, "logs", "bench.log")
    else:
        if not site:
            return "", f"log_type='{log_type}' requires a 'site' parameter."
        path = os.path.join(bench_path, "sites", site, "logs", _log_filename(log_type))

    return path, None


def _log_filename(log_type: str) -> str:
    mapping = {
        "error":     "web.error.log",
        "scheduler": "scheduler.log",
        "worker":    "worker.log",
        "web":       "web.log",
    }
    return mapping.get(log_type, f"{log_type}.log")


# ---------------------------------------------------------------------------
# Line classification
# ---------------------------------------------------------------------------

LEVEL_KEYWORDS = {
    "CRITICAL": ["critical", "fatal"],
    "ERROR":    ["error", "exception", "traceback", "errno"],
    "WARNING":  ["warning", "warn", "deprecated"],
    "INFO":     ["info"],
}


def _classify_line(line: str) -> str:
    lower = line.lower()
    for level, keywords in LEVEL_KEYWORDS.items():
        if any(kw in lower for kw in keywords):
            return level
    return "INFO"


# ---------------------------------------------------------------------------
# Timestamp parsing (best-effort)
# ---------------------------------------------------------------------------

TIMESTAMP_FORMATS = [
    "%Y-%m-%d %H:%M:%S,%f",   # Python logging default
    "%Y-%m-%d %H:%M:%S",
    "%Y/%m/%d %H:%M:%S",
    "%d-%b-%Y %H:%M:%S",
]


def _parse_timestamp(line: str) -> Optional[datetime]:
    """Try to extract a UTC-naive datetime from the start of a log line."""
    # Take first 30 chars as potential timestamp area
    segment = line[:30].strip()
    for fmt in TIMESTAMP_FORMATS:
        try:
            dt_str = segment[:len(fmt)]
            return datetime.strptime(dt_str, fmt)
        except ValueError:
            continue
    return None


# ---------------------------------------------------------------------------
# TOOL 5 — get_logs
# ---------------------------------------------------------------------------

def get_logs(
    bench_id: str,
    site: Optional[str] = None,
    log_type: str = "error",
    lines: int = 50,
    filter_text: Optional[str] = None,
    since_minutes: Optional[int] = None,
    _ip: str = "unknown",
) -> dict:
    """
    Fetch recent log lines from any Frappe site or bench log file.

    Args:
        bench_id:      Must match config.benches[].id
        site:          Required for all log types except 'bench'
        log_type:      'error' | 'scheduler' | 'worker' | 'web' | 'bench'
        lines:         Number of lines to return (default 50, max 200)
        filter_text:   Case-insensitive substring filter
        since_minutes: Only return logs from last N minutes (best-effort)
        _ip:           Caller IP for audit logging.
    """
    # --- Validation ---
    err = validate_bench_id(bench_id)
    if err:
        audit_log("get_logs", _ip, False, {"bench_id": bench_id, "reason": "invalid_bench_id"})
        return {"success": False, **err, "executed_at": now_iso()}

    if log_type not in VALID_LOG_TYPES:
        return {
            "success": False,
            "error": f"Invalid log_type '{log_type}'. Must be one of: {sorted(VALID_LOG_TYPES)}",
            "executed_at": now_iso(),
        }

    if site:
        err = validate_site(site)
        if err:
            audit_log("get_logs", _ip, False, {"site": site, "reason": "invalid_site"})
            return {"success": False, **err, "executed_at": now_iso()}

    # Clamp lines
    cfg = get_config()
    lines = min(int(lines), cfg.security.max_log_lines)

    bc = cfg.get_bench(bench_id)
    log_path, path_err = _resolve_log_path(bc.path, log_type, site)

    if path_err:
        return {"success": False, "error": path_err, "executed_at": now_iso()}

    if not os.path.isfile(log_path):
        return {
            "success": False,
            "bench_id": bench_id,
            "site": site,
            "log_type": log_type,
            "error": f"Log file not found: {log_path}",
            "hint": (
                "The log file doesn't exist yet — it's created when the site first runs. "
                "Try starting the bench: bench start"
            ),
            "executed_at": now_iso(),
        }

    # --- Read tail ---
    try:
        result = subprocess.run(
            ["tail", "-n", str(lines * 3), log_path],  # over-fetch for filtering
            capture_output=True,
            text=True,
            timeout=10,
            shell=False,
        )
        raw_lines = result.stdout.splitlines()
    except Exception as e:
        # Fallback: pure Python read
        try:
            with open(log_path, "r", errors="replace") as f:
                raw_lines = f.readlines()
            raw_lines = [l.rstrip() for l in raw_lines[-lines * 3:]]
        except Exception as e2:
            return {
                "success": False,
                "error": f"Could not read log file: {e2}",
                "log_file": log_path,
                "executed_at": now_iso(),
            }

    # --- Filter by time ---
    if since_minutes:
        cutoff = datetime.now() - timedelta(minutes=since_minutes)
        filtered_time = []
        for line in raw_lines:
            ts = _parse_timestamp(line)
            if ts is None or ts >= cutoff:
                filtered_time.append(line)
        raw_lines = filtered_time

    # --- Filter by text ---
    if filter_text:
        fl = filter_text.lower()
        raw_lines = [l for l in raw_lines if fl in l.lower()]

    # --- Take last N lines ---
    raw_lines = raw_lines[-lines:]

    # --- Classify and build output ---
    classified = []
    error_count = 0
    warning_count = 0

    for line in raw_lines:
        if not line.strip():
            continue
        level = _classify_line(line)
        if level in ("ERROR", "CRITICAL"):
            error_count += 1
        elif level == "WARNING":
            warning_count += 1
        classified.append({"line": line, "level": level})

    audit_log(
        "get_logs", _ip, True,
        {"bench_id": bench_id, "site": site, "log_type": log_type, "lines_returned": len(classified)},
    )

    return {
        "success": True,
        "bench_id": bench_id,
        "site": site,
        "log_type": log_type,
        "log_file": log_path,
        "lines_returned": len(classified),
        "has_errors": error_count > 0,
        "error_count": error_count,
        "warning_count": warning_count,
        "filter_text": filter_text or None,
        "since_minutes": since_minutes or None,
        "logs": classified,
        "executed_at": now_iso(),
    }
