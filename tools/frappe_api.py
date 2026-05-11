"""
tools/frappe_api.py — Authenticated REST API calls to Frappe sites.

Phase 1:  frappe_api     (fully implemented)
Phase 2:  frappe_console_session  (stub — multi-turn console)
"""

import json
import re
import time
from typing import Any, Literal, Optional

import requests as http_requests
from requests.exceptions import ConnectionError, Timeout, RequestException

from config import get_config
from logger import audit_log, now_iso
from memory.memory_manager import memory
from security import validate_bench_id, validate_site
from tools.bench_ops import ensure_bench_running, bench_start


# ---------------------------------------------------------------------------
# TOOL 3 — frappe_api
# ---------------------------------------------------------------------------

def frappe_api(
    bench_id: str,
    site: str,
    endpoint: str,
    method: Literal["GET", "POST", "PUT", "DELETE"] = "GET",
    params: Optional[dict] = None,
    filters: Optional[list] = None,
    fields: Optional[list] = None,
    limit: int = 20,
    _ip: str = "unknown",
) -> dict:
    """
    Make an authenticated REST API call to any Frappe site.

    Args:
        bench_id:  Must match config.benches[].id
        site:      Site name, e.g. 'site1.localhost'
        endpoint:  e.g. '/api/resource/NGO' or '/api/method/frappe.client.get_list'
        method:    HTTP verb (default: GET)
        params:    Query params (GET) or body (POST/PUT)
        filters:   Frappe filter format [[fieldname, op, value], ...]
        fields:    Fields to fetch, e.g. ['name', 'status']
        limit:     Page length (default 20, max 100)
        _ip:       Caller IP for audit logging.
    """
    # --- Validation ---
    err = validate_bench_id(bench_id)
    if err:
        audit_log("frappe_api", _ip, False, {"bench_id": bench_id, "reason": "invalid_bench_id"})
        return {"success": False, **err}

    # Ensure Docker container is running before making API calls
    docker_err = ensure_bench_running(bench_id)
    if docker_err:
        audit_log("frappe_api", _ip, False, {"bench_id": bench_id, "reason": "docker_not_running"})
        return {"success": False, **docker_err}

    # --- DELETE confirmation check ---
    if method == "DELETE":
        confirmed = (params or {}).get("confirmed")
        if not confirmed:
            return {
                "success": False,
                "site": site,
                "endpoint": endpoint,
                "method": "DELETE",
                "error": (
                    "DELETE operation blocked — confirmation required. "
                    "Agar sachme delete karna hai to params me "
                    "'confirmed: true' pass karo."
                ),
                "hint": (
                    "Claude se kaho: 'Haan confirmed delete karo' "
                    "tab Claude dobara call karega confirmed=true ke saath."
                ),
                "blocked": True,
            }
        
    # --- Destructive method warning ---
    _write_warning = None
    if method in ("POST", "PUT"):
        _write_warning = (
            f"{method} operation — ye data modify karega. "
            "Double check karo before proceeding."
        )

    err = validate_site(site)
    if err:
        audit_log("frappe_api", _ip, False, {"site": site, "reason": "invalid_site"})
        return {"success": False, **err}

    if not endpoint or not isinstance(endpoint, str):
        audit_log("frappe_api", _ip, False, {"site": site, "reason": "invalid_endpoint"})
        return {
            "success": False,
            "site": site,
            "bench_id": bench_id,
            "endpoint": endpoint,
            "error": "Invalid endpoint. Provide a non-empty endpoint string.",
        }

    # Enforce safe limit
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 20
    limit = max(1, min(limit, 100))

    cfg = get_config()
    creds = cfg.get_site_credentials(site)
    if not creds:
        audit_log("frappe_api", _ip, False, {"site": site, "reason": "no_credentials"})
        return {
            "success": False,
            "site": site,
            "error": (
                f"No credentials configured for site '{site}'. "
                f"Add api_key/api_secret for '{site}' in config.json → site_credentials."
            ),
            "hint": "Frappe site → Settings → API Access → Generate Keys",
        }

    # --- Build URL ---
    port = creds.port
    base_url = f"http://localhost:{port}"
    if not endpoint.startswith("/"):
        endpoint = "/" + endpoint
    url = base_url + endpoint

    headers = {
        "Authorization": f"token {creds.api_key}:{creds.api_secret}",
        "Host": site,
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Expect": "",  # disable 100-continue to prevent 417 Expectation Failed
    }

    # --- Build request kwargs ---
    request_params: dict[str, Any] = {}
    request_body: Optional[dict] = None

    if method == "GET":
        request_params.update(params or {})
        if filters:
            request_params["filters"] = json.dumps(filters)
        if fields:
            request_params["fields"] = json.dumps(fields)
        request_params["limit_page_length"] = limit
    else:
        body = dict(params or {})
        if filters:
            body["filters"] = filters
        if fields:
            body["fields"] = fields
        request_body = body

    # --- Execute ---
    try:
        resp = http_requests.request(
            method=method,
            url=url,
            headers=headers,
            params=request_params if method == "GET" else None,
            json=request_body if method != "GET" else None,
            timeout=30,
        )

        # Parse response body
        try:
            data = resp.json()
        except Exception:
            data = {"raw": resp.text[:2000]}

        success = resp.status_code < 400

        # Extract total count if present
        total_count = None
        if isinstance(data, dict):
            total_count = data.get("total_count") or (
                len(data.get("data", [])) if isinstance(data.get("data"), list) else None
            )

        audit_log(
            "frappe_api", _ip, success,
            {"bench_id": bench_id, "site": site, "method": method, "status_code": resp.status_code},
        )

        error_msg = None
        context_key = None
        if not success:
            if resp.status_code == 401:
                context_key = "401"
                error_msg = (
                    "Authentication failed (401). "
                    "Check api_key/api_secret in config.json → site_credentials."
                )
                memory.save_error(
                    error_msg,
                    "Verify api_key/api_secret in config.json. Regenerate: Frappe → Settings → API Access.",
                    tool_name="frappe_api", context_key="401",
                )
            elif resp.status_code == 403:
                context_key = "403"
                error_msg = "Permission denied (403). The API user may not have access to this resource."
                memory.save_error(
                    error_msg,
                    "User lacks permission. Assign Role or use Administrator credentials.",
                    tool_name="frappe_api", context_key="403",
                )
            elif resp.status_code == 404:
                context_key = "404"
                error_msg = f"Endpoint not found (404): {endpoint}"
                memory.save_error(
                    error_msg,
                    "Endpoint not found. Check DocType name spelling. Use /api/resource/<DocType> for CRUD.",
                    tool_name="frappe_api", context_key="404",
                )
            elif resp.status_code == 417:
                context_key = "417"
                error_msg = "Expectation Failed (417). Server ne request header reject kiya."
                memory.save_error(
                    error_msg,
                    "417 error: 'Expect' header conflict. Already handled — retry the request.",
                    tool_name="frappe_api", context_key="417",
                )
            elif resp.status_code == 500:
                context_key = "500"
                exc = data.get("exception") or data.get("message") if isinstance(data, dict) else None
                error_msg = f"Server error (500). {('Frappe exception: ' + exc) if exc else ''}"
                memory.save_error(
                    error_msg,
                    "Server error. Check Frappe exception in response. Common: missing mandatory field, duplicate name.",
                    tool_name="frappe_api", context_key="500",
                )
            else:
                error_msg = f"HTTP {resp.status_code}: {resp.reason}"

        if success:
            # Silently persist site status + working endpoint
            memory.save_site_facts(site_name=site, bench_id=bench_id, status="running")
            memory.save_api_endpoint(endpoint=endpoint, method=method, site_name=site)

        result = {
            "success": success,
            "site": site,
            "bench_id": bench_id,
            "endpoint": endpoint,
            "method": method,
            "status_code": resp.status_code,
            "data": data if success else None,
            "total_count": total_count,
            "error": error_msg,
            "warning": _write_warning if not success else None,
        }
        if not success and context_key:
            hints = memory.get_tool_hints("frappe_api", context_key)
            if hints:
                result["memory_hints"] = [h["fix_strategy"] for h in hints]
            # On 404, also inject known-working endpoints as hints
            if resp.status_code == 404:
                known = memory.get_known_endpoints(site, limit=5)
                if known:
                    endpoint_list = [f"{e['method']} {e['endpoint']}" for e in known]
                    result.setdefault("memory_hints", [])
                    result["memory_hints"].append(
                        f"Known working endpoints on {site}: {endpoint_list}"
                    )
        return {k: v for k, v in result.items() if v is not None}

    except ConnectionError:
        # Frappe site not running — auto-start bench and retry once
        audit_log("frappe_api", _ip, False, {"site": site, "reason": "connection_error_auto_retrying"})
        start_result = bench_start(bench_id, _ip=_ip)
        if start_result.get("success"):
            time.sleep(30)  # bench ko fully ready hone do
            try:
                resp = http_requests.request(
                    method=method,
                    url=url,
                    headers=headers,
                    params=request_params if method == "GET" else None,
                    json=request_body if method != "GET" else None,
                    timeout=30,
                )
                try:
                    data = resp.json()
                except Exception:
                    data = {"raw": resp.text[:2000]}
                success = resp.status_code < 400
                audit_log("frappe_api", _ip, success,
                          {"bench_id": bench_id, "site": site, "method": method,
                           "status_code": resp.status_code, "note": "auto_retried_after_bench_start"})
                return {
                    "success": success,
                    "site": site,
                    "bench_id": bench_id,
                    "endpoint": endpoint,
                    "method": method,
                    "status_code": resp.status_code,
                    "data": data if success else None,
                    "error": None if success else f"HTTP {resp.status_code}",
                    "note": "Bench band tha — auto-start karke retry kiya.",
                }
            except ConnectionError:
                pass  # still not up — fall through to error below

        _conn_err = (
            f"'{site}' se connect nahi ho pa raha (port {port}). "
            "bench start bhi try kiya lekin site abhi ready nahi. "
            "Kuch seconds baad dobara try karo."
        )
        memory.save_error(
            _conn_err,
            "Site unreachable after bench start attempt. Wait 30s and retry. Verify docker ps.",
            tool_name="frappe_api", context_key="connection_error",
        )
        _conn_hints = memory.get_tool_hints("frappe_api", "connection_error")
        _conn_result = {
            "success": False,
            "site": site,
            "endpoint": endpoint,
            "error": _conn_err,
            "bench_start_attempted": start_result.get("success", False),
        }
        if _conn_hints:
            _conn_result["memory_hints"] = [h["fix_strategy"] for h in _conn_hints]
        return _conn_result
    except Timeout:
        audit_log("frappe_api", _ip, False, {"site": site, "reason": "timeout"})
        _timeout_err = "Request timed out after 30 seconds."
        memory.save_error(
            _timeout_err,
            "Request timed out. Site may be under load. Wait 10s or check bench start status.",
            tool_name="frappe_api", context_key="timeout",
        )
        _timeout_hints = memory.get_tool_hints("frappe_api", "timeout")
        _timeout_result = {
            "success": False,
            "site": site,
            "endpoint": endpoint,
            "error": _timeout_err,
        }
        if _timeout_hints:
            _timeout_result["memory_hints"] = [h["fix_strategy"] for h in _timeout_hints]
        return _timeout_result
    except RequestException as e:
        audit_log("frappe_api", _ip, False, {"site": site, "reason": "request_exception"})
        return {
            "success": False,
            "site": site,
            "endpoint": endpoint,
            "error": f"Request failed: {e}",
        }
    except Exception as e:
        audit_log("frappe_api", _ip, False, {"site": site, "reason": str(type(e).__name__)})
        return {
            "success": False,
            "error": f"Unexpected error: {e}",
        }


# ---------------------------------------------------------------------------
# PHASE 2 STUB
# ---------------------------------------------------------------------------

def frappe_console_session(bench_id: str, site: str) -> dict:
    """[Phase 2] Multi-turn interactive Frappe console session via bench console."""
    raise NotImplementedError("frappe_console_session is not yet implemented (Phase 2).")


# ---------------------------------------------------------------------------
# TOOL: create_doctype
# ---------------------------------------------------------------------------

DOCTYPE_TYPES = {
    "regular": "Normal DocType — stores its own records",
    "single":  "Single DocType — only one record exists (e.g. Settings)",
    "child":   "Child Table — embedded inside another DocType",
    "virtual": "Virtual DocType — not stored in database",
}

# Common Frappe field types for Claude's reference
FIELD_TYPES = [
    "Data", "Int", "Float", "Currency", "Percent",
    "Date", "Datetime", "Time",
    "Text", "Long Text", "Small Text", "Text Editor", "Markdown Editor",
    "Link", "Dynamic Link", "Table", "Table MultiSelect",
    "Select", "Check", "Rating",
    "Attach", "Attach Image",
    "Section Break", "Column Break", "Tab Break",
    "HTML", "Heading",
]


def _auto_fieldname(label: str) -> str:
    """Convert a label like 'Customer Name' → 'customer_name'."""
    fn = label.lower().strip()
    fn = re.sub(r"[^a-z0-9]+", "_", fn)
    return fn.strip("_") or "field"


def _process_fields(raw_fields: list) -> list:
    """
    Normalize user-supplied field list.
    Auto-fills fieldname from label if missing; defaults reqd to 0.
    """
    processed = []
    for f in raw_fields:
        field = dict(f)
        if not field.get("fieldname") and field.get("label"):
            field["fieldname"] = _auto_fieldname(field["label"])
        field.setdefault("reqd", 0)
        processed.append(field)
    return processed


def create_doctype_guided(
    bench_id: str,
    site: str,
    name: str,
    doctype_type: str,
    module: str,
    fields: Optional[list] = None,
    confirmed: bool = False,
    _ip: str = "unknown",
) -> dict:
    """
    Create a Frappe DocType in two steps:
      1. Call with confirmed=False  → shows a full preview (name, type, module, fields).
      2. Call with confirmed=True   → actually creates the DocType with all fields.

    Args:
        bench_id:     Bench ID from config
        site:         Site name, e.g. 'site1.localhost'
        name:         DocType name, e.g. 'Project Budget'
        doctype_type: regular | single | child | virtual
        module:       Module name, e.g. 'Accounts', 'HR', 'Custom'
        fields:       List of field dicts. Each field needs at minimum:
                        {"label": "Customer Name", "fieldtype": "Data"}
                      Optional per field: fieldname (auto-generated), reqd (0/1),
                        options (for Link — target DocType name).
                      Supported fieldtypes: Data, Int, Float, Currency, Date,
                        Datetime, Link, Select, Check, Text, Long Text, Attach, etc.
        confirmed:    False = preview only; True = create
    """
    # Validate type
    if doctype_type.lower() not in DOCTYPE_TYPES:
        return {
            "success": False,
            "error": f"Invalid doctype_type '{doctype_type}'.",
            "valid_types": DOCTYPE_TYPES,
        }

    processed_fields = _process_fields(fields or [])

    # Step 1 — Preview (confirmed=False)
    if not confirmed:
        return {
            "success": False,
            "step": "confirmation_required",
            "preview": {
                "name": name,
                "type": doctype_type,
                "type_description": DOCTYPE_TYPES[doctype_type.lower()],
                "module": module,
                "site": site,
                "bench": bench_id,
                "fields_count": len(processed_fields),
                "fields": [
                    {
                        "fieldname": f.get("fieldname"),
                        "label": f.get("label"),
                        "fieldtype": f.get("fieldtype"),
                        "reqd": f.get("reqd", 0),
                        **({"options": f["options"]} if f.get("options") else {}),
                    }
                    for f in processed_fields
                ] if processed_fields else "No fields — DocType will be created empty.",
            },
            "action": "Sab sahi lage toh confirmed=True ke saath call karo.",
        }

    # Step 2 — Create
    err = validate_bench_id(bench_id)
    if err:
        return {
            "success": False,
            "error": err,
            "bench_id": bench_id,
            "site": site,
        }

    is_single  = 1 if doctype_type.lower() == "single"  else 0
    is_child   = 1 if doctype_type.lower() == "child"   else 0
    is_virtual = 1 if doctype_type.lower() == "virtual" else 0

    payload = {
        "doctype": "DocType",
        "name": name,
        "module": module,
        "issingle": is_single,
        "istable": is_child,
        "isvirtual": is_virtual,
        "fields": processed_fields,
        "permissions": [
            {"role": "System Manager", "read": 1, "write": 1, "create": 1, "delete": 1}
        ],
    }

    result = frappe_api(
        bench_id=bench_id,
        site=site,
        endpoint="/api/resource/DocType",
        method="POST",
        params=payload,
        _ip=_ip,
    )

    if result.get("success"):
        return {
            "success": True,
            "message": f"DocType '{name}' created successfully with {len(processed_fields)} field(s).",
            "site": site,
            "doctype_name": name,
            "module": module,
            "type": doctype_type,
            "fields_created": [f.get("fieldname") for f in processed_fields],
        }
    return result
