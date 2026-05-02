"""
main.py — FastMCP server entry point for Frappe Bench & Site Manager.

Registers all Phase 1 tools and the bonus config overview tool.
Transport: streamable-http (required for claude.ai remote MCP).
"""

import sys
import os

# Ensure project root is on the path so all modules resolve cleanly
sys.path.insert(0, os.path.dirname(__file__))

from fastmcp import FastMCP

from config import get_config
from logger import audit_log, now_iso
from security import check_rate_limit
from session import create_session, is_valid

# Import tools
from tools.bench_ops import bench_restart, bench_start, bench_migrate, bench_backup
from tools.site_manager import list_sites
from tools.frappe_api import frappe_api, create_doctype_guided
from tools.executor import bench_execute
from tools.log_reader import get_logs

# ---------------------------------------------------------------------------
# Load and validate config on startup
# ---------------------------------------------------------------------------
cfg = get_config()

if not cfg.server.session_password:
    print(
        "\n⚠️   WARNING: session_password is not set in config.json → server.\n"
        "    Any Claude chat will be able to use all tools without a password.\n"
        "    Set a password to protect your benches.\n"
    )

# ---------------------------------------------------------------------------
# FastMCP server
# ---------------------------------------------------------------------------
mcp = FastMCP(
    name="Frappe Bench & Site Manager",
    version="1.0.0",
)


def _rate_guard(ip: str) -> dict | None:
    """Check rate limit. Returns error dict if exceeded, None if OK."""
    err = check_rate_limit(ip)
    return err if err else None


def _session_guard(session_token: str) -> dict | None:
    """
    Verify session token. Returns error dict if invalid, None if OK.
    If session_password is not configured, always passes (open mode).
    """
    if not cfg.server.session_password:
        return None  # password not set — open mode
    if not is_valid(session_token):
        return {
            "success": False,
            "auth_required": True,
            "error": (
                "Session verify nahi hua. "
                "Pehle 'verify_session' tool call karo apne password ke saath. "
                "Token milne ke baad use saare tools mein pass karo."
            ),
        }
    return None


# ---------------------------------------------------------------------------
# TOOL: verify_session  ← CALL THIS FIRST IN EVERY NEW CHAT
# ---------------------------------------------------------------------------

@mcp.tool(
    description=(
        "IMPORTANT: Call this first at the start of every new chat before using any other tool. "
        "Provide the password to get a session_token. "
        "Pass this session_token to every other tool call. "
        "Token is valid for 8 hours. "
        "If any tool returns auth_required=True, call this again."
    )
)
def verify_session(password: str) -> dict:
    """
    Verify password and get a session token.

    Args:
        password: The session password set in config.json → server.session_password
    """
    if not cfg.server.session_password:
        return {
            "success": True,
            "message": "Session password set nahi hai — open mode mein chal raha hai.",
            "session_token": "open",
        }

    if password != cfg.server.session_password:
        audit_log("verify_session", "unknown", False, {"reason": "wrong_password"})
        return {
            "success": False,
            "error": "Galat password. Dobara try karo.",
        }

    token = create_session()
    audit_log("verify_session", "unknown", True, {"note": "new session created"})
    return {
        "success": True,
        "session_token": token,
        "valid_for_hours": 8,
        "message": "Session verify ho gaya! Ye token baaki saare tools mein pass karo.",
    }


# ---------------------------------------------------------------------------
# TOOL: bench_restart
# ---------------------------------------------------------------------------

@mcp.tool(
    description=(
        "Restart supervisor/bench services for a Frappe bench. "
        "Use target='all' (default) to restart everything, or 'web'/'worker'/'scheduler'. "
        "Requires session_token from verify_session."
    )
)
def tool_bench_restart(session_token: str, bench_id: str, target: str = "all") -> dict:
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    rate_err = _rate_guard("unknown")
    if rate_err:
        return {"success": False, **rate_err}
    return bench_restart(bench_id=bench_id, target=target, _ip="unknown")


# ---------------------------------------------------------------------------
# TOOL: bench_start
# ---------------------------------------------------------------------------

@mcp.tool(
    description=(
        "Start the Frappe bench server in the background inside Docker. "
        "Use when a site shows 'stopped' after laptop reboot or Docker restart. "
        "Returns immediately — bench takes 15-30 seconds to be fully ready. "
        "Requires session_token from verify_session."
    )
)
def tool_bench_start(session_token: str, bench_id: str) -> dict:
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    rate_err = _rate_guard("unknown")
    if rate_err:
        return {"success": False, **rate_err}
    return bench_start(bench_id=bench_id, _ip="unknown")


# ---------------------------------------------------------------------------
# TOOL: bench_migrate
# ---------------------------------------------------------------------------

@mcp.tool(
    description=(
        "Run database migrations for a Frappe site (bench migrate). "
        "Use after installing or updating apps. Can take 1-5 minutes. "
        "Requires session_token from verify_session."
    )
)
def tool_bench_migrate(session_token: str, bench_id: str, site: str, force: bool = False) -> dict:
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    rate_err = _rate_guard("unknown")
    if rate_err:
        return {"success": False, **rate_err}
    return bench_migrate(bench_id=bench_id, site=site, force=force, _ip="unknown")


# ---------------------------------------------------------------------------
# TOOL: bench_backup
# ---------------------------------------------------------------------------

@mcp.tool(
    description=(
        "Create a database backup of a Frappe site (bench backup). "
        "Set with_files=True to also backup uploaded files. "
        "Requires session_token from verify_session."
    )
)
def tool_bench_backup(session_token: str, bench_id: str, site: str, with_files: bool = False) -> dict:
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    rate_err = _rate_guard("unknown")
    if rate_err:
        return {"success": False, **rate_err}
    return bench_backup(bench_id=bench_id, site=site, with_files=with_files, _ip="unknown")


# ---------------------------------------------------------------------------
# TOOL: list_sites
# ---------------------------------------------------------------------------

@mcp.tool(
    description=(
        "List all configured benches and their Frappe sites. "
        "Shows installed apps, running status, and credentials status. "
        "Requires session_token from verify_session."
    )
)
def tool_list_sites(session_token: str, bench_id: str = "", site: str = "") -> dict:
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    rate_err = _rate_guard("unknown")
    if rate_err:
        return {"success": False, **rate_err}
    return list_sites(bench_id=bench_id or None, site=site or None, _ip="unknown")


# ---------------------------------------------------------------------------
# TOOL: frappe_api
# ---------------------------------------------------------------------------

@mcp.tool(
    description=(
        "Make authenticated REST API calls to any Frappe site. "
        "Supports GET/POST/PUT/DELETE. Use for fetching, creating, or updating records. "
        "Requires api_key + api_secret in config.json for the target site. "
        "Requires session_token from verify_session."
    )
)
def tool_frappe_api(
    session_token: str,
    bench_id: str,
    site: str,
    endpoint: str,
    method: str = "GET",
    params: dict = None,
    filters: list = None,
    fields: list = None,
    limit: int = 20,
) -> dict:
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    rate_err = _rate_guard("unknown")
    if rate_err:
        return {"success": False, **rate_err}
    return frappe_api(
        bench_id=bench_id, site=site, endpoint=endpoint, method=method,
        params=params, filters=filters, fields=fields, limit=limit, _ip="unknown",
    )


# ---------------------------------------------------------------------------
# TOOL: bench_execute
# ---------------------------------------------------------------------------

@mcp.tool(
    description=(
        "Run a Python expression inside a Frappe site context using bench execute. "
        "Use for counting records, reading config, running frappe.db.sql queries. "
        "Hard-blocked patterns (DROP, os.system, etc.) are rejected outright. "
        "Requires session_token from verify_session."
    )
)
def tool_bench_execute(
    session_token: str,
    bench_id: str,
    site: str,
    expression: str,
    timeout: int = 30,
    confirmed: bool = False,
) -> dict:
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    rate_err = _rate_guard("unknown")
    if rate_err:
        return {"success": False, **rate_err}
    return bench_execute(
        bench_id=bench_id, site=site, expression=expression,
        timeout=timeout, confirmed=confirmed, _ip="unknown",
    )


# ---------------------------------------------------------------------------
# TOOL: get_logs
# ---------------------------------------------------------------------------

@mcp.tool(
    description=(
        "Fetch recent log lines from any Frappe site or bench log file. "
        "Log types: 'error' (default), 'scheduler', 'worker', 'web', 'bench'. "
        "Supports text and time-based filtering. "
        "Requires session_token from verify_session."
    )
)
def tool_get_logs(
    session_token: str,
    bench_id: str,
    site: str = "",
    log_type: str = "error",
    lines: int = 50,
    filter_text: str = "",
    since_minutes: int = 0,
) -> dict:
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    rate_err = _rate_guard("unknown")
    if rate_err:
        return {"success": False, **rate_err}
    return get_logs(
        bench_id=bench_id, site=site or None, log_type=log_type,
        lines=lines, filter_text=filter_text or None,
        since_minutes=since_minutes or None, _ip="unknown",
    )


# ---------------------------------------------------------------------------
# TOOL: get_config_overview
# ---------------------------------------------------------------------------

@mcp.tool(
    description=(
        "Show all configured benches and which sites have API credentials. "
        "Never exposes actual api_key or api_secret values. "
        "Requires session_token from verify_session."
    )
)
def tool_get_config_overview(session_token: str) -> dict:
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    config = get_config()
    benches = [
        {"id": bid, "label": bc.label, "path": bc.path, "bench_cmd": bc.bench_cmd}
        for bid, bc in config.benches.items()
    ]
    sites_with_creds = [
        {"site": site, "credentials": "configured", "port": creds.port}
        for site, creds in config.site_credentials.items()
    ]
    return {
        "success": True,
        "total_benches": len(benches),
        "benches": benches,
        "sites_with_credentials": sites_with_creds,
        "server": {"host": config.server.host, "port": config.server.port},
        "security": {
            "rate_limit_per_minute": config.security.rate_limit_per_minute,
            "max_log_lines": config.security.max_log_lines,
        },
        "executed_at": now_iso(),
    }


# ---------------------------------------------------------------------------
# TOOL: create_doctype
# ---------------------------------------------------------------------------

@mcp.tool(
    description=(
        "Create a new Frappe DocType with fields. "
        "Ask user for: name, doctype_type (regular|single|child|virtual), module, fields. "
        "Each field needs label and fieldtype. For Link fields also ask for options. "
        "Call with confirmed=False first to preview, then confirmed=True to create. "
        "Requires session_token from verify_session."
    )
)
def tool_create_doctype(
    session_token: str,
    bench_id: str,
    site: str,
    name: str,
    doctype_type: str,
    module: str,
    fields: list = None,
    confirmed: bool = False,
) -> dict:
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    return create_doctype_guided(
        bench_id=bench_id, site=site, name=name, doctype_type=doctype_type,
        module=module, fields=fields, confirmed=confirmed, _ip="unknown",
    )


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    host = cfg.server.host
    port = cfg.server.port

    print(f"\n🚀  Frappe MCP Server starting...")
    print(f"    Benches configured : {len(cfg.benches)}")
    print(f"    Sites with creds   : {len(cfg.site_credentials)}")
    print(f"    Session password   : {'✅ set' if cfg.server.session_password else '⚠️  NOT SET (open mode)'}")
    print(f"    Listening on       : http://{host}:{port}")
    print(f"    MCP endpoint       : http://{host}:{port}/mcp")
    print(f"    Audit log          : {cfg.server.log_file}\n")

    mcp.run(
        transport="streamable-http",
        host=host,
        port=port,
        path="/mcp",
        uvicorn_config={
            "timeout_keep_alive": 120,
            "timeout_graceful_shutdown": 5,
        },
    )
