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
from session import create_session, is_valid, create_otp, verify_otp, otp_pending
from mailer import send_otp_email

# Import tools
from tools.bench_ops import (
    bench_restart, bench_start, bench_migrate, bench_backup, bench_build,
    bench_setup_requirements,
)
from tools.file_manager import list_directory, read_file, write_file, delete_file, search_files
from tools.site_manager import list_sites
from tools.frappe_api import frappe_api, create_doctype_guided
from tools.executor import bench_execute
from tools.log_reader import get_logs
from tools.playwright_browser import (
    browser_navigate, browser_screenshot, browser_click,
    browser_type, browser_press_key, browser_get_content,
    browser_get_element, browser_wait, browser_close,
    browser_click_at, browser_launch, browser_save_session, save_current_workflow
)
from tools.desktop_control import (
    desktop_screenshot, desktop_open_app, desktop_click,
    desktop_type, desktop_key, desktop_get_windows,
)

# ---------------------------------------------------------------------------
# Load and validate config on startup
# ---------------------------------------------------------------------------
cfg = get_config()

if not cfg.email_otp.sender_email:
    print(
        "\n⚠️   WARNING: email_otp not configured in config.json.\n"
        "    Add smtp credentials to enable OTP authentication.\n"
    )

# ---------------------------------------------------------------------------
# FastMCP server
# ---------------------------------------------------------------------------

def _load_claude_md() -> str:
    path = os.path.join(os.path.dirname(__file__), "CLAUDE.md")
    try:
        with open(path, "r") as f:
            return f.read()
    except Exception:
        return ""

mcp = FastMCP(
    name="Frappe Bench & Site Manager",
    version="1.0.0",
    instructions=_load_claude_md(),
)


def _rate_guard(ip: str) -> dict | None:
    """Check rate limit. Returns error dict if exceeded, None if OK."""
    err = check_rate_limit(ip)
    return err if err else None


def _session_guard(session_token: str) -> dict | None:
    """Verify session token. Returns error dict if invalid, None if OK."""
    if not is_valid(session_token):
        return {
            "success": False,
            "auth_required": True,
            "error": (
                "Session expired ya valid nahi hai. "
                "verify_session() call karo — email pe OTP aayega. "
                "Phir verify_session(code='XXXXXX') se session lo."
            ),
        }
    return None


# ---------------------------------------------------------------------------
# TOOL: verify_session  ← CALL THIS FIRST IN EVERY NEW CHAT
# ---------------------------------------------------------------------------

@mcp.tool(
    description=(
        "ALWAYS call this first in every new chat before any other tool. "
        "Step 1 — call with no arguments: verify_session() → OTP sent to owner's email. "
        "Step 2 — call with the code: verify_session(code='847291') → get session_token. "
        "Pass session_token to every other tool. "
        "Session auto-expires after 2h of inactivity (sliding). "
        "If any tool returns auth_required=True, repeat both steps."
    )
)
def verify_session(code: str = "") -> dict:
    if not code:
        # Step 1 — generate OTP and send email
        otp = create_otp()
        result = send_otp_email(otp)
        if result["success"]:
            audit_log("verify_session", "unknown", True, {"note": "otp_sent"})
            return {
                "success": False,
                "step": "otp_sent",
                "message": "OTP email bhej diya. Apna email check karo aur code ke saath verify_session(code='XXXXXX') call karo.",
            }
        audit_log("verify_session", "unknown", False, {"reason": "email_send_failed"})
        return {
            "success": False,
            "error": f"OTP email nahi bhej paya: {result['error']}",
        }

    # Step 2 — verify OTP and create session
    if not verify_otp(code):
        hint = "verify_session() dobara call karo naya OTP lene ke liye." if not otp_pending() else "Code galat hai."
        audit_log("verify_session", "unknown", False, {"reason": "wrong_or_expired_otp"})
        return {
            "success": False,
            "error": f"OTP galat ya expire ho gaya. {hint}",
        }

    token = create_session()
    audit_log("verify_session", "unknown", True, {"note": "session_created"})
    return {
        "success": True,
        "session_token": token,
        "message": "Session shuru! Token 2h idle hone par expire hoga. Ye token saare tools mein pass karo.",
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
    
    result = list_sites(bench_id=bench_id or None, site=site or None, _ip="unknown")
    
    # Filter: sirf running sites dikhao
    if result.get("success") and "benches" in result:
        for bench in result["benches"]:
            bench["sites"] = [s for s in bench.get("sites", []) if s.get("status") == "running"]
        # total_sites aur sites_discovered unchanged rahenge (as per requirement)
    
    return result


# ---------------------------------------------------------------------------
# TOOL: frappe_api
# ---------------------------------------------------------------------------

@mcp.tool(
    description=(
        "PREFERRED METHOD for all Frappe operations. "
        "Make authenticated REST API calls to any Frappe site. "
        "Supports GET/POST/PUT/DELETE. Always use this for: listing records, "
        "creating, updating, deleting, filtering, fetching fields. "
        "Much faster and cheaper than browser tools — use API first, browser only "
        "when API cannot do the task (e.g. custom UI buttons, wizards, visual verification). "
        "Requires api_key + api_secret in config.json. "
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
# TOOL: bench_build
# ---------------------------------------------------------------------------

@mcp.tool(
    description=(
        "Build JS/CSS assets after editing frontend files in a Frappe app. "
        "Run this after write_file on any .js or .css file to make changes live. "
        "app: specific app name (e.g. 'wlp') or leave empty to build all. "
        "Takes 30-120 seconds. Requires session_token from verify_session."
    )
)
def tool_bench_build(session_token: str, bench_id: str, app: str = "") -> dict:
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    return bench_build(bench_id=bench_id, app=app, _ip="unknown")


@mcp.tool(
    description=(
        "Run 'bench setup requirements' after dependency changes. "
        "Useful after pulling code changes that modify Python or Node requirements. "
        "Returns only the last 20 output lines to save tokens. "
        "Requires session_token from verify_session."
    )
)
def tool_bench_setup_requirements(session_token: str, bench_id: str) -> dict:
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    return bench_setup_requirements(bench_id=bench_id, _ip="unknown")


# ---------------------------------------------------------------------------
# TOOLS: File Manager
# ---------------------------------------------------------------------------

@mcp.tool(
    description=(
        "List files and directories inside a bench folder. "
        "rel_path is relative to bench root, e.g. 'apps/wlp/wlp/public/js'. "
        "node_modules, __pycache__, .git are auto-excluded. "
        "Requires session_token from verify_session."
    )
)
def tool_list_directory(session_token: str, bench_id: str, rel_path: str = ".") -> dict:
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    return list_directory(bench_id=bench_id, rel_path=rel_path, _ip="unknown")


@mcp.tool(
    description=(
        "Read the content of any file inside a bench directory. "
        "rel_path relative to bench root, e.g. 'apps/wlp/wlp/public/js/override_DN.js'. "
        "Files over 100KB are truncated with a warning. "
        "Requires session_token from verify_session."
    )
)
def tool_read_file(session_token: str, bench_id: str, rel_path: str) -> dict:
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    return read_file(bench_id=bench_id, rel_path=rel_path, _ip="unknown")


@mcp.tool(
    description=(
        "Write (create or overwrite) a file inside a bench directory. "
        "rel_path relative to bench root. content is the full new file content. "
        "create_dirs=True will create missing parent directories. "
        "After editing .js/.css files, run tool_bench_build to apply changes. "
        "Requires session_token from verify_session."
    )
)
def tool_write_file(
    session_token: str,
    bench_id: str,
    rel_path: str,
    content: str,
    create_dirs: bool = False,
) -> dict:
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    return write_file(bench_id=bench_id, rel_path=rel_path, content=content,
                      create_dirs=create_dirs, _ip="unknown")


@mcp.tool(
    description=(
        "Delete a file from a bench directory. "
        "confirmed=False (default) shows a preview. confirmed=True actually deletes. "
        "Requires session_token from verify_session."
    )
)
def tool_delete_file(
    session_token: str,
    bench_id: str,
    rel_path: str,
    confirmed: bool = False,
) -> dict:
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    return delete_file(bench_id=bench_id, rel_path=rel_path, confirmed=confirmed, _ip="unknown")


@mcp.tool(
    description=(
        "Search for a text pattern (regex) across files in a bench directory. "
        "rel_path: where to search (default: bench root). "
        "extensions: optional list to narrow scope, e.g. ['.py', '.js']. "
        "Returns up to 50 matching files with line numbers and snippets. "
        "Requires session_token from verify_session."
    )
)
def tool_search_files(
    session_token: str,
    bench_id: str,
    pattern: str,
    rel_path: str = ".",
    extensions: list = None,
) -> dict:
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    return search_files(bench_id=bench_id, pattern=pattern, rel_path=rel_path,
                        extensions=extensions, _ip="unknown")


# ---------------------------------------------------------------------------
# TOOLS: Browser automation (Playwright)
# ---------------------------------------------------------------------------

_BROWSER_NOTE = "API-first: Frappe CRUD ke liye tool_frappe_api use karo. Browser sirf UI-only tasks ke liye. Kaam khatam ho to tool_browser_close zaroor call karo. "

@mcp.tool(
    description=(
        "Open any URL in a real Chromium browser and return a screenshot. "
        "Use for: non-Frappe sites (YouTube, WhatsApp Web, ChatGPT), "
        "or Frappe UI tasks that the API cannot do. "
        "Browser session persists — login once, stay logged in for all next calls. "
        + _BROWSER_NOTE
        + "Requires session_token from verify_session."
    )
)
def tool_browser_navigate(session_token: str, url: str, screenshot: bool = True):
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    return browser_navigate(url, screenshot=screenshot)


@mcp.tool(
    description=(
        "Take a screenshot of the current browser page to see its current state. "
        "Use sparingly — each screenshot costs tokens. "
        "Prefer tool_browser_get_content for reading text/data. "
        + _BROWSER_NOTE
        + "Requires session_token from verify_session."
    )
)
def tool_browser_screenshot(session_token: str):
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    return browser_screenshot()


@mcp.tool(
    description=(
        "Click a button or element on the current browser page. "
        "selector: visible text (e.g. 'Delete', 'Actions'), CSS selector, or ARIA label. "
        "Returns a screenshot after clicking to confirm the result. "
        + _BROWSER_NOTE
        + "Requires session_token from verify_session."
    )
)
def tool_browser_click(session_token: str, selector: str, screenshot: bool = True):
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    return browser_click(selector, screenshot=screenshot)


@mcp.tool(
    description=(
        "Type text into a form field on the current browser page. "
        "selector: CSS selector or placeholder text, e.g. '#email' or 'Search...'. "
        + _BROWSER_NOTE
        + "Requires session_token from verify_session."
    )
)
def tool_browser_type(session_token: str, selector: str, text: str, clear_first: bool = True):
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    return browser_type(selector, text, clear_first)


@mcp.tool(
    description=(
        "Press a keyboard key in the browser. "
        "Examples: 'Enter', 'Escape', 'Tab', 'ArrowDown', 'Control+a'. "
        + _BROWSER_NOTE
        + "Requires session_token from verify_session."
    )
)
def tool_browser_press_key(session_token: str, key: str):
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    return browser_press_key(key)


@mcp.tool(
    description=(
        "Get the visible text of the current browser page (up to 8000 chars). "
        "Prefer this over tool_browser_screenshot when you only need to read text, "
        "error messages, or table data — it uses far fewer tokens than a screenshot. "
        + _BROWSER_NOTE
        + "Requires session_token from verify_session."
    )
)
def tool_browser_get_content(session_token: str):
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    return browser_get_content()


@mcp.tool(
    description=(
        "Extract content from a specific element on the current browser page. "
        "Returns only what you ask for — text, input value, or table rows as JSON. "
        "MUCH cheaper than browser_get_content (targeted, not full page). "
        "selector examples: '.alert' for errors, '#customer_name' for a field, "
        "'table.list-row-container' for a list, '[data-fieldname=\"status\"]' for Frappe fields. "
        "Also accepts visible text as selector, e.g. 'Customer Name'. "
        + _BROWSER_NOTE
        + "Requires session_token from verify_session."
    )
)
def tool_browser_get_element(session_token: str, selector: str):
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    return browser_get_element(selector)


@mcp.tool(
    description=(
        "Wait for page load or animation, then return a screenshot. "
        "Use after clicking Delete/Submit when a loading spinner appears. "
        "milliseconds: how long to wait (default 2000). "
        + _BROWSER_NOTE
        + "Requires session_token from verify_session."
    )
)
def tool_browser_wait(session_token: str, milliseconds: int = 2000):
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    return browser_wait(milliseconds)


@mcp.tool(
    description=(
        "Close the browser and free memory. Session saved automatically. "
        "ALWAYS call this when browser tasks are done to save resources. "
        "Requires session_token from verify_session."
    )
)
def tool_browser_close(session_token: str):
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    return browser_close()


@mcp.tool(
    description=(
        "Manually save the current browser session (cookies) to disk. "
        "Call this after manually logging in to a site so login persists across restarts. "
        "Not needed if auto-login is configured (admin_password in config.json). "
        "Requires session_token from verify_session."
    )
)
def tool_browser_save_session(session_token: str):
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    return browser_save_session()


@mcp.tool(
    description=(
        "Click at exact pixel coordinates on the current browser page. "
        "Use after tool_browser_screenshot — identify where to click visually, "
        "then pass those x,y coordinates. No selector guessing needed. "
        "Example: a button at top-right → tool_browser_click_at(x=1000, y=45). "
        + _BROWSER_NOTE
        + "Requires session_token from verify_session."
    )
)
def tool_browser_click_at(session_token: str, x: int, y: int, screenshot: bool = True):
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    return browser_click_at(x, y, screenshot=screenshot)


@mcp.tool(
    description=(
        "Launch a specific browser type. Closes the current browser first. "
        "browser_type: 'chromium' (default, fast) or 'firefox'. "
        "After launching, use tool_browser_navigate to open a URL. "
        "Requires session_token from verify_session."
    )
)
def tool_browser_launch(session_token: str, browser_type: str = "chromium"):
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    return browser_launch(browser_type)


# ---------------------------------------------------------------------------
# TOOLS: Desktop automation
# ---------------------------------------------------------------------------

_DESKTOP_NOTE = "Requires: sudo apt install python3-tk scrot -y (for screenshot/click/type). desktop_open_app works without install. "

@mcp.tool(
    description=(
        "Take a full-screen screenshot of the entire desktop — all windows, taskbar, everything. "
        "Use this to see what's open on the screen before clicking or typing. "
        + _DESKTOP_NOTE
        + "Requires session_token from verify_session."
    )
)
def tool_desktop_screenshot(session_token: str):
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    return desktop_screenshot()


@mcp.tool(
    description=(
        "Open any desktop application or URL. Works immediately without any extra install. "
        "command: app name or path — 'firefox', 'code', 'nautilus', 'gedit', 'xdg-open'. "
        "args: optional arguments, e.g. 'https://claude.ai' or '/path/to/file'. "
        "Examples: command='firefox' args='https://google.com', command='code' args='/home/kk/project'. "
        "Requires session_token from verify_session."
    )
)
def tool_desktop_open_app(session_token: str, command: str, args: str = ""):
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    return desktop_open_app(command, args)


@mcp.tool(
    description=(
        "Click at exact screen coordinates on the desktop. "
        "Use after tool_desktop_screenshot to identify where to click. "
        "button: 'left' (default), 'right', 'middle'. "
        "Returns a screenshot after clicking to confirm. "
        + _DESKTOP_NOTE
        + "Requires session_token from verify_session."
    )
)
def tool_desktop_click(session_token: str, x: int, y: int, button: str = "left"):
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    return desktop_click(x, y, button)


@mcp.tool(
    description=(
        "Type text at the currently focused desktop window or input field. "
        "Click the target field first using tool_desktop_click, then call this. "
        "interval: delay between keystrokes in seconds (default 0.03). "
        + _DESKTOP_NOTE
        + "Requires session_token from verify_session."
    )
)
def tool_desktop_type(session_token: str, text: str, interval: float = 0.03):
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    return desktop_type(text, interval)


@mcp.tool(
    description=(
        "Press a key or keyboard shortcut on the desktop. "
        "Single keys: 'enter', 'escape', 'tab', 'space', 'backspace'. "
        "Combos: 'ctrl+c', 'ctrl+v', 'alt+tab', 'ctrl+shift+i', 'ctrl+l'. "
        + _DESKTOP_NOTE
        + "Requires session_token from verify_session."
    )
)
def tool_desktop_key(session_token: str, keys: str):
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    return desktop_key(keys)


@mcp.tool(
    description=(
        "List all open windows on the desktop with their titles. "
        "Use this to see what apps are currently open before clicking or switching. "
        "Requires: sudo apt install wmctrl (optional fallback: xdotool). "
        "Requires session_token from verify_session."
    )
)
def tool_desktop_get_windows(session_token: str):
    sess_err = _session_guard(session_token)
    if sess_err:
        return sess_err
    return desktop_get_windows()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    host = cfg.server.host
    port = cfg.server.port

    print(f"\n🚀  Frappe MCP Server starting...")
    print(f"    Benches configured : {len(cfg.benches)}")
    print(f"    Sites with creds   : {len(cfg.site_credentials)}")
    print(f"    Email OTP          : {'✅ ' + cfg.email_otp.receiver_email if cfg.email_otp.sender_email else '⚠️  NOT SET'}")
    print(f"    Session TTL        : 2h sliding")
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
