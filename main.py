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
from logger import now_iso
from security import check_rate_limit

# Import tools
from tools.bench_ops import bench_restart, bench_start
from tools.site_manager import list_sites
from tools.frappe_api import frappe_api, create_doctype_guided
from tools.executor import bench_execute
from tools.log_reader import get_logs

# ---------------------------------------------------------------------------
# Load and validate config on startup
# ---------------------------------------------------------------------------
cfg = get_config()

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


# ---------------------------------------------------------------------------
# TOOL: bench_restart
# ---------------------------------------------------------------------------

@mcp.tool(
    description=(
        "Restart supervisor/bench services for a Frappe bench. "
        "Use target='all' (default) to restart everything, or 'web'/'worker'/'scheduler' "
        "to restart specific processes."
    )
)
def tool_bench_restart(bench_id: str, target: str = "all") -> dict:
    """
    Restart bench services.

    Args:
        bench_id: Bench identifier from config.json (e.g. 'bench1')
        target:   What to restart — 'all' | 'web' | 'worker' | 'scheduler'
    """
    rate_err = _rate_guard("unknown")
    if rate_err:
        return {"success": False, **rate_err}
    return bench_restart(bench_id=bench_id, target=target, _ip="unknown")


# ---------------------------------------------------------------------------
# TOOL: bench_start
# ---------------------------------------------------------------------------

@mcp.tool(
    description=(
        "Start the Frappe bench server (bench start) in the background inside Docker. "
        "Use this when a site shows 'stopped' after laptop reboot or Docker restart. "
        "Returns immediately — bench takes 15-30 seconds to be fully ready. "
        "Call list_sites after ~30 seconds to verify the site is running."
    )
)
def tool_bench_start(bench_id: str) -> dict:
    """
    Start bench server in background.

    Args:
        bench_id: Bench to start, e.g. 'erp-bench' or 'frappe-bench'
    """
    rate_err = _rate_guard("unknown")
    if rate_err:
        return {"success": False, **rate_err}
    return bench_start(bench_id=bench_id, _ip="unknown")


# ---------------------------------------------------------------------------
# TOOL: list_sites
# ---------------------------------------------------------------------------

@mcp.tool(
    description=(
        "List all configured benches and their Frappe sites. "
        "Shows installed apps, running status, and whether credentials are configured. "
        "Pass bench_id to inspect a single bench, or site to drill into one site."
    )
)
def tool_list_sites(bench_id: str = "", site: str = "") -> dict:
    """
    Discover and list Frappe sites.

    Args:
        bench_id: Optional — filter to one bench
        site:     Optional — filter to one specific site name
    """
    rate_err = _rate_guard("unknown")
    if rate_err:
        return {"success": False, **rate_err}
    return list_sites(
        bench_id=bench_id or None,
        site=site or None,
        _ip="unknown",
    )


# ---------------------------------------------------------------------------
# TOOL: frappe_api
# ---------------------------------------------------------------------------

@mcp.tool(
    description=(
        "Make authenticated REST API calls to any Frappe site. "
        "Supports GET/POST/PUT/DELETE. Use for: fetching DocType lists and documents, "
        "running whitelisted methods, creating or updating records. "
        "Requires api_key + api_secret in config.json for the target site."
    )
)
def tool_frappe_api(
    bench_id: str,
    site: str,
    endpoint: str,
    method: str = "GET",
    params: dict = None,
    filters: list = None,
    fields: list = None,
    limit: int = 20,
) -> dict:
    """
    Frappe REST API proxy.

    Args:
        bench_id: Bench containing the site
        site:     Site name, e.g. 'site1.localhost'
        endpoint: API path, e.g. '/api/resource/NGO' or '/api/method/frappe.client.get_list'
        method:   HTTP verb — GET | POST | PUT | DELETE
        params:   Query params (GET) or request body (POST/PUT)
        filters:  Frappe filter list, e.g. [['status', '=', 'Active']]
        fields:   Fields to return, e.g. ['name', 'ngo_name', 'status']
        limit:    Max records (default 20, max 100)
    """
    rate_err = _rate_guard("unknown")
    if rate_err:
        return {"success": False, **rate_err}
    return frappe_api(
        bench_id=bench_id,
        site=site,
        endpoint=endpoint,
        method=method,
        params=params,
        filters=filters,
        fields=fields,
        limit=limit,
        _ip="unknown",
    )


# ---------------------------------------------------------------------------
# TOOL: bench_execute
# ---------------------------------------------------------------------------

@mcp.tool(
    description=(
        "Run a Python expression inside a Frappe site context using bench execute. "
        "Use for: counting records, reading config, running frappe.db.sql queries, "
        "checking installed apps. "
        "Hard-blocked patterns (DROP, os.system, etc.) are rejected outright. "
        "Sensitive patterns (frappe.db.set_value, frappe.delete_doc, etc.) require "
        "confirmed=True — always ask the user before setting confirmed=True."
    )
)
def tool_bench_execute(
    bench_id: str,
    site: str,
    expression: str,
    timeout: int = 30,
    confirmed: bool = False,
) -> dict:
    """
    Execute a Python expression in Frappe context.

    Args:
        bench_id:   Bench containing the site
        site:       Site name, e.g. 'site1.localhost'
        expression: Python expression, e.g. "frappe.db.count('NGO')"
        timeout:    Seconds before kill (default 30, max 120)
        confirmed:  Must be True if the expression triggers a sensitive-operation warning
    """
    rate_err = _rate_guard("unknown")
    if rate_err:
        return {"success": False, **rate_err}
    return bench_execute(
        bench_id=bench_id,
        site=site,
        expression=expression,
        timeout=timeout,
        confirmed=confirmed,
        _ip="unknown",
    )


# ---------------------------------------------------------------------------
# TOOL: get_logs
# ---------------------------------------------------------------------------

@mcp.tool(
    description=(
        "Fetch recent log lines from any Frappe site or bench log file. "
        "Log types: 'error' (default), 'scheduler', 'worker', 'web', 'bench'. "
        "Supports text filtering and time-based filtering (since_minutes). "
        "ERROR/CRITICAL lines are counted and flagged automatically."
    )
)
def tool_get_logs(
    bench_id: str,
    site: str = "",
    log_type: str = "error",
    lines: int = 50,
    filter_text: str = "",
    since_minutes: int = 0,
) -> dict:
    """
    Read Frappe log files.

    Args:
        bench_id:      Bench to read logs from
        site:          Site name (required for all log types except 'bench')
        log_type:      'error' | 'scheduler' | 'worker' | 'web' | 'bench'
        lines:         Lines to return (default 50, max 200)
        filter_text:   Case-insensitive substring filter
        since_minutes: Only return logs from last N minutes (0 = no limit)
    """
    rate_err = _rate_guard("unknown")
    if rate_err:
        return {"success": False, **rate_err}
    return get_logs(
        bench_id=bench_id,
        site=site or None,
        log_type=log_type,
        lines=lines,
        filter_text=filter_text or None,
        since_minutes=since_minutes or None,
        _ip="unknown",
    )


# ---------------------------------------------------------------------------
# BONUS TOOL: get_config_overview
# ---------------------------------------------------------------------------

@mcp.tool(
    description=(
        "Show all configured benches, their paths, bench commands, and which sites "
        "have API credentials set up. Never exposes actual api_key or api_secret values."
    )
)
def tool_get_config_overview() -> dict:
    """Return a safe summary of the current configuration."""
    config = get_config()
    benches = []
    for bid, bc in config.benches.items():
        sites_info = []
        for site, creds in config.site_credentials.items():
            sites_info.append({
                "site": site,
                "credentials": "configured",
                "port": creds.port,
            })
        benches.append({
            "id": bid,
            "label": bc.label,
            "path": bc.path,
            "bench_cmd": bc.bench_cmd,
        })

    # Sites with credentials — not tied to a bench (config is flat)
    sites_with_creds = [
        {
            "site": site,
            "credentials": "configured",
            "port": creds.port,
        }
        for site, creds in config.site_credentials.items()
    ]
    sites_without_creds_note = (
        "Sites discovered on disk but not in site_credentials will show credentials='missing' "
        "when you run list_sites."
    )

    return {
        "success": True,
        "total_benches": len(benches),
        "benches": benches,
        "sites_with_credentials": sites_with_creds,
        "sites_without_credentials_note": sites_without_creds_note,
        "server": {
            "host": config.server.host,
            "port": config.server.port,
            "log_file": config.server.log_file,
        },
        "security": {
            "rate_limit_per_minute": config.security.rate_limit_per_minute,
            "max_log_lines": config.security.max_log_lines,
            "blocked_commands_count": len(config.security.blocked_commands),
            "blocked_expressions_count": len(config.security.blocked_expressions),
        },
        "executed_at": now_iso(),
    }


@mcp.tool(
    description=(
        "Create a new Frappe DocType with fields. "
        "Ask the user for: name, doctype_type (regular|single|child|virtual), module, "
        "and fields (each field needs label and fieldtype). "
        "Supported fieldtypes: Data, Int, Float, Currency, Date, Datetime, Link, "
        "Select, Check, Text, Long Text, Attach, Table, Section Break, etc. "
        "For Link fields also ask for options (the target DocType). "
        "First call with confirmed=False to show preview; then confirmed=True to create."
    )
)
def tool_create_doctype(
    bench_id: str,
    site: str,
    name: str,
    doctype_type: str,
    module: str,
    fields: list = None,
    confirmed: bool = False,
) -> dict:
    """
    Create a Frappe DocType with fields.

    Args:
        bench_id:     Bench ID from config
        site:         Site name, e.g. 'site1.localhost'
        name:         DocType name, e.g. 'Project Budget'
        doctype_type: regular | single | child | virtual
        module:       Module name, e.g. 'Accounts', 'HR', 'Custom'
        fields:       List of field dicts, each with label + fieldtype (fieldname auto-generated).
                      Example: [{"label": "Customer", "fieldtype": "Link", "options": "Customer", "reqd": 1},
                                {"label": "Amount",   "fieldtype": "Currency"}]
        confirmed:    False = preview only; True = actually create
    """
    return create_doctype_guided(
        bench_id=bench_id,
        site=site,
        name=name,
        doctype_type=doctype_type,
        module=module,
        fields=fields,
        confirmed=confirmed,
        _ip="unknown",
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
    print(f"    Listening on       : http://{host}:{port}")
    print(f"    MCP endpoint       : http://{host}:{port}/mcp")
    print(f"    Audit log          : {cfg.server.log_file}\n")

    mcp.run(
        transport="streamable-http",
        host=host,
        port=port,
        path="/mcp",
        uvicorn_config={
            "timeout_keep_alive": 120,   # keep idle HTTP connections alive longer
            "timeout_graceful_shutdown": 5,
        },
    )
