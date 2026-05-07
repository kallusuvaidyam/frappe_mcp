"""
tools/executor.py — Run Python expressions inside a Frappe site context.

Phase 1:  bench_execute  (fully implemented with security scanner)
"""

import subprocess
from typing import Any, Optional

from config import get_config
from logger import audit_log, now_iso
from security import validate_bench_id, validate_site, scan_expression
from tools.bench_ops import ensure_bench_running, _build_bench_cmd


# ---------------------------------------------------------------------------
# TOOL 4 — bench_execute
# ---------------------------------------------------------------------------

def bench_execute(
    bench_id: str,
    site: str,
    expression: str,
    timeout: int = 30,
    confirmed: bool = False,
    _ip: str = "unknown",
) -> dict:
    """
    Run a Python expression inside a Frappe site context via bench execute.

    Args:
        bench_id:   Must match config.benches[].id
        site:       Frappe site name, e.g. 'site1.localhost'
        expression: Python expression evaluated in frappe context
        timeout:    Seconds before kill (default 30, max 120)
        _ip:        Caller IP for audit logging.

    Security:
        - Hard-blocked patterns are rejected before execution.
        - Soft-warned patterns execute but add a warning to the response.
    """
    # --- Validation ---
    err = validate_bench_id(bench_id)
    if err:
        audit_log("bench_execute", _ip, False, {"bench_id": bench_id, "reason": "invalid_bench_id"})
        return {"success": False, **err}

    err = validate_site(site)
    if err:
        audit_log("bench_execute", _ip, False, {"site": site, "reason": "invalid_site"})
        return {"success": False, **err}

    if not expression or not isinstance(expression, str):
        audit_log("bench_execute", _ip, False, {"bench_id": bench_id, "site": site, "reason": "invalid_expression"})
        return {
            "success": False,
            "bench_id": bench_id,
            "site": site,
            "expression": expression,
            "error": "Invalid expression. Provide a non-empty Python expression string.",
            "blocked": False,
            "block_reason": None,
            "warning": None,
        }

    # Clamp timeout
    try:
        timeout = int(timeout)
    except (TypeError, ValueError):
        timeout = 30
    timeout = max(1, min(timeout, 120))

    # --- Security scan ---
    scan = scan_expression(expression)
    if scan.get("blocked"):
        audit_log(
            "bench_execute", _ip, False,
            {"bench_id": bench_id, "site": site, "reason": "expression_blocked"},
        )
        return {
            "success": False,
            "bench_id": bench_id,
            "site": site,
            "expression": expression,
            "blocked": True,
            "block_reason": scan["block_reason"],
            "warning": None,
            "result": None,
        }

    warning = scan.get("warning")

    # Warn-level expressions require explicit confirmation before running
    if warning and not confirmed:
        audit_log(
            "bench_execute", _ip, False,
            {"bench_id": bench_id, "site": site, "reason": "confirmation_required"},
        )
        return {
            "success": False,
            "step": "confirmation_required",
            "bench_id": bench_id,
            "site": site,
            "expression": expression,
            "warning": warning,
            "action": (
                "Yeh expression sensitive data modify kar sakta hai. "
                "Aage badhne ke liye confirmed=True ke saath dobara call karo."
            ),
            "blocked": False,
        }

    # Ensure Docker container is running before executing
    docker_err = ensure_bench_running(bench_id)
    if docker_err:
        audit_log("bench_execute", _ip, False, {"bench_id": bench_id, "reason": "docker_not_running"})
        return {
            "success": False, **docker_err,
            "blocked": False, "block_reason": None, "warning": warning,
        }

    cfg = get_config()
    bc = cfg.get_bench(bench_id)

    # --- Build command --- nvm-aware if node_version is configured
    cmd = _build_bench_cmd(bc, ["--site", site, "execute", "--args", expression])

    # --- Execute ---
    try:
        result = subprocess.run(
            cmd,
            cwd=bc.path,
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=False,
        )

        raw_output = result.stdout.strip()
        stderr_output = result.stderr.strip()
        success = result.returncode == 0

        # Parse the result from stdout
        parsed_result: Any = None
        if raw_output:
            # bench execute prints the repr of the return value
            # Try to parse common types
            parsed_result = _try_parse_output(raw_output)

        audit_log(
            "bench_execute", _ip, success,
            {"bench_id": bench_id, "site": site, "returncode": result.returncode},
        )

        error_msg = None
        if not success:
            # Common error patterns in bench execute stderr
            if "No such site" in stderr_output:
                error_msg = (
                    f"Site '{site}' not found on bench '{bench_id}'. "
                    "Run list_sites to see available sites."
                )
            elif "ModuleNotFoundError" in stderr_output or "ImportError" in stderr_output:
                error_msg = f"Python import error in expression: {stderr_output[:500]}"
            elif stderr_output:
                error_msg = stderr_output[:1000]
            else:
                error_msg = "Command failed with no error output. Check the expression syntax."

        return {
            "success": success,
            "bench_id": bench_id,
            "site": site,
            "expression": expression,
            "result": parsed_result if success else None,
            "raw_output": raw_output or None,
            "error": error_msg,
            "blocked": False,
            "block_reason": None,
            "warning": warning,
        }

    except subprocess.TimeoutExpired:
        audit_log("bench_execute", _ip, False, {"bench_id": bench_id, "reason": "timeout"})
        return {
            "success": False,
            "bench_id": bench_id,
            "site": site,
            "expression": expression,
            "error": (
                f"Expression timed out after {timeout} seconds. "
                "Use a smaller dataset or increase timeout (max 120s)."
            ),
            "blocked": False,
            "block_reason": None,
            "warning": warning,
        }
    except FileNotFoundError:
        audit_log("bench_execute", _ip, False, {"bench_id": bench_id, "reason": "bench_cmd_not_found"})
        return {
            "success": False,
            "bench_id": bench_id,
            "error": f"bench command not found: '{bc.bench_cmd}'",
            "hint": "Check config.json → benches[].bench_cmd",
            "blocked": False,
            "block_reason": None,
            "warning": warning,
        }
    except Exception as e:
        audit_log("bench_execute", _ip, False, {"bench_id": bench_id, "reason": str(type(e).__name__)})
        return {
            "success": False,
            "bench_id": bench_id,
            "error": f"Unexpected error: {e}",
            "blocked": False,
            "block_reason": None,
            "warning": warning,
        }


def _try_parse_output(raw: str) -> Any:
    """
    Attempt to parse bench execute stdout into a Python value.
    Falls back to raw string if parsing fails.
    """
    import ast
    # bench execute often prints repr(), try ast.literal_eval for safety
    try:
        return ast.literal_eval(raw)
    except Exception:
        pass
    # Return raw string
    return raw
