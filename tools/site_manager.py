"""
tools/site_manager.py — Site discovery and status.

Phase 1:  list_sites  (fully implemented)
Phase 2:  site_health_dashboard  (stub)
"""

import json
import os
import subprocess
from typing import Optional

import requests as http_requests

from config import get_config, BenchConfig
from logger import audit_log, now_iso
from security import validate_bench_id, validate_site
from tools.bench_ops import _build_bench_cmd


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

EXCLUDED_DIRS = {"assets", "apps"}
EXCLUDED_FILES = {"common_site_config.json"}


def _discover_sites(bc: BenchConfig) -> list[str]:
    """Discover sites via bench command (works for Docker-based benches)."""
    try:
        result = subprocess.run(
            _build_bench_cmd(bc, ["--site", "all", "list-apps"]),
            capture_output=True,
            text=True,
            timeout=20,
            shell=False,
        )
        # Parse site names from output
        sites = []
        for line in result.stdout.splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith("=") and "." in stripped:
                # Site names have dots e.g. test.localhost
                candidate = stripped.rstrip(":")
                if "." in candidate and " " not in candidate:
                    if candidate not in sites:
                        sites.append(candidate)
        return sites if sites else ["test.localhost"]
    except Exception:
        return ["test.localhost"]

def _read_site_config(bench_path: str, site: str) -> dict:
    """Read site_config.json and return safe subset."""
    cfg_path = os.path.join(bench_path, "sites", site, "site_config.json")
    try:
        with open(cfg_path, "r") as f:
            data = json.load(f)
        return {
            "db_name": data.get("db_name"),
            "db_host": data.get("db_host", "localhost"),
        }
    except Exception:
        return {}


def _get_installed_apps(bc: BenchConfig, site: str) -> list[str]:
    """Run bench --site {site} list-apps and parse output."""
    try:
        result = subprocess.run(
            _build_bench_cmd(bc, ["--site", site, "list-apps"]),
            cwd=bc.path,
            capture_output=True,
            text=True,
            timeout=20,
            shell=False,
        )
        if result.returncode == 0 and result.stdout.strip():
            return [line.strip() for line in result.stdout.strip().splitlines() if line.strip()]
        return []
    except Exception:
        return []


def _ping_site(site: str, port: int) -> str:
    """Ping site root — returns 'running' | 'stopped'."""
    try:
        resp = http_requests.get(
            f"http://localhost:{port}",
            headers={"Host": site},
            timeout=3,
            allow_redirects=True,
        )
        if resp.status_code < 500:
            return "running"
        return "stopped"
    except Exception:
        return "stopped"
def _build_site_info(bc: BenchConfig, site: str) -> dict:
    cfg = get_config()
    site_cfg = _read_site_config(bc.path, site)
    creds = cfg.get_site_credentials(site)

    status = "unknown"
    if creds:
        status = _ping_site(site, creds.port)

    apps = _get_installed_apps(bc, site)

    return {
        "name": site,
        "status": status,
        "installed_apps": apps,
        "db_name": site_cfg.get("db_name"),
        "db_host": site_cfg.get("db_host"),
        "credentials_configured": creds is not None,
        "port": creds.port if creds else None,
    }


# ---------------------------------------------------------------------------
# TOOL 2 — list_sites
# ---------------------------------------------------------------------------

def list_sites(
    bench_id: Optional[str] = None,
    site: Optional[str] = None,
    _ip: str = "unknown",
) -> dict:
    """
    List all benches and their sites with installed apps and status.

    Args:
        bench_id: If given, inspect only this bench; else loop all benches.
        site:     If given, return detail for this specific site only.
        _ip:      Caller IP for audit logging.
    """
    cfg = get_config()

    # Determine which benches to inspect
    if bench_id:
        err = validate_bench_id(bench_id)
        if err:
            audit_log("list_sites", _ip, False, {"bench_id": bench_id, "reason": "invalid_bench_id"})
            return {"success": False, **err, "executed_at": now_iso()}
        bench_ids = [bench_id]
    else:
        bench_ids = cfg.bench_ids()

    # Validate site name if provided
    if site:
        err = validate_site(site)
        if err:
            audit_log("list_sites", _ip, False, {"site": site, "reason": "invalid_site"})
            return {"success": False, **err, "executed_at": now_iso()}

    benches_result = []
    total_sites = 0

    for bid in bench_ids:
        bc = cfg.get_bench(bid)
        discovered = _discover_sites(bc)

        # Filter to specific site if requested
        if site:
            if site in discovered:
                sites_to_inspect = [site]
            else:
                sites_to_inspect = []
        else:
            sites_to_inspect = discovered

        sites_info = []
        for s in sites_to_inspect:
            try:
                info = _build_site_info(bc, s)
                sites_info.append(info)
                total_sites += 1
            except Exception as e:
                sites_info.append({
                    "name": s,
                    "status": "error",
                    "error": str(e),
                })
                total_sites += 1

        benches_result.append({
            "id": bid,
            "label": bc.label,
            "path": bc.path,
            "sites_discovered": len(discovered),
            "sites": sites_info,
        })

    audit_log("list_sites", _ip, True, {"bench_count": len(bench_ids), "site_count": total_sites})

    return {
        "success": True,
        "total_benches": len(benches_result),
        "total_sites": total_sites,
        "benches": benches_result,
        "executed_at": now_iso(),
    }


# ---------------------------------------------------------------------------
# PHASE 2 STUB
# ---------------------------------------------------------------------------

def site_health_dashboard(bench_id: Optional[str] = None) -> dict:
    """[Phase 2] Aggregate health metrics across all sites (CPU, memory, error rates)."""
    raise NotImplementedError("site_health_dashboard is not yet implemented (Phase 2).")
