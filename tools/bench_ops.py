"""
tools/bench_ops.py — Bench-level operations.

Phase 1:  bench_restart  (fully implemented)
Phase 2:  stubs scaffolded — raise NotImplementedError
"""

import shlex
import subprocess
import time
from typing import Literal, Optional

from config import get_config
from logger import audit_log, now_iso
from memory.memory_manager import memory
from security import validate_bench_id, validate_bench_command

# In-memory Docker container state cache — avoids repeated subprocess calls
_bench_running_cache: dict[str, tuple[bool, float]] = {}
_BENCH_CACHE_TTL = 60  # seconds before re-checking Docker
_OUTPUT_TAIL_LINES = 20


# ---------------------------------------------------------------------------
# Docker helpers
# ---------------------------------------------------------------------------

def _extract_docker_container(bench_cmd: str) -> Optional[str]:
    """
    Parse container name from a 'docker exec ... CONTAINER bench' command string.
    Returns None if bench_cmd is not a docker exec command.
    """
    parts = bench_cmd.split()
    if not parts or parts[0] != "docker":
        return None
    try:
        exec_idx = parts.index("exec")
    except ValueError:
        return None

    flags_with_value = {"-w", "--workdir", "-u", "--user", "-e", "--env", "--entrypoint"}
    i = exec_idx + 1
    while i < len(parts):
        p = parts[i]
        if p.startswith("-"):
            i += 2 if p in flags_with_value else 1
        else:
            return p  # first non-flag token after 'exec' is the container name
    return None


def ensure_bench_running(bench_id: str) -> Optional[dict]:
    """
    If the bench uses Docker, check whether the container is running.
    Start it automatically if it is stopped.
    Returns an error dict on failure, None if everything is OK.
    Uses a 60s in-memory cache to avoid repeated Docker subprocess calls.
    """
    try:
        cfg = get_config()
        bc = cfg.get_bench(bench_id)
    except Exception:
        return None  # invalid bench_id — let the caller handle it

    container = _extract_docker_container(bc.bench_cmd)
    if not container:
        return None  # not a Docker-based bench

    # Cache hit — skip subprocess if recently checked
    if bench_id in _bench_running_cache:
        is_running, expires_at = _bench_running_cache[bench_id]
        if time.time() < expires_at:
            return None if is_running else {
                "error": f"Docker container '{container}' is not running (cached).",
                "hint": "docker-compose up -d chalao ya Docker Desktop open karo.",
            }

    try:
        check = subprocess.run(
            ["docker", "inspect", "--format", "{{.State.Running}}", container],
            capture_output=True, text=True, timeout=10,
        )
        if check.returncode != 0:
            _bench_running_cache[bench_id] = (False, time.time() + 10)
            return {
                "error": (
                    f"Docker container '{container}' nahi mila. "
                    "Docker environment shuru karo pehle."
                ),
                "hint": "docker-compose up -d chalao ya Docker Desktop open karo.",
            }

        if check.stdout.strip() == "true":
            _bench_running_cache[bench_id] = (True, time.time() + _BENCH_CACHE_TTL)
            return None  # already running — cached for 60s

        # Container exists but is stopped — start it
        start = subprocess.run(
            ["docker", "start", container],
            capture_output=True, text=True, timeout=30,
        )
        if start.returncode != 0:
            _bench_running_cache[bench_id] = (False, time.time() + 10)
            return {
                "error": (
                    f"Container '{container}' start nahi ho saka: "
                    f"{start.stderr.strip()}"
                ),
                "hint": f"Manually try: docker start {container}",
            }

        time.sleep(3)  # container ko ready hone do
        _bench_running_cache[bench_id] = (True, time.time() + _BENCH_CACHE_TTL)
        return None

    except subprocess.TimeoutExpired:
        _bench_running_cache.pop(bench_id, None)  # invalidate on timeout
        return {"error": f"Docker container '{container}' check karne mein timeout."}
    except FileNotFoundError:
        return None  # docker not installed — skip silently
    except Exception:
        return None  # unexpected error — skip silently


# ---------------------------------------------------------------------------
# Command builder
# ---------------------------------------------------------------------------

def _build_bench_cmd(bc, subargs: list) -> list:
    """
    Build the final subprocess command for a bench operation.

    If bc.node_version is set and bench_cmd uses 'docker exec', wraps the
    bench call inside bash -c so nvm can activate the required Node version
    before bench runs.  Without node_version it just does bench_cmd.split() + subargs.

    Example output (node_version="24"):
      docker exec -w /path container bash -c
        "export NVM_DIR=... && . nvm.sh && nvm use 24 && bench restart"
    """
    if not bc.node_version:
        return bc.bench_cmd.split() + subargs

    # Docker + nvm path: replace trailing "bench" with bash -c wrapper
    container = _extract_docker_container(bc.bench_cmd)
    if not container:
        return bc.bench_cmd.split() + subargs  # non-Docker bench — fall back

    # Everything before the final "bench" token
    parts = bc.bench_cmd.split()
    base_parts = parts[:-1]  # drop "bench"; keep ["docker","exec","-w",path,container]

    sub_cmd = shlex.join(["bench"] + subargs)  # properly quoted bench subcommand
    nvm_cmd = (
        'export NVM_DIR="$HOME/.nvm" && '
        '[ -s "$NVM_DIR/nvm.sh" ] && . "$NVM_DIR/nvm.sh" && '
        f'nvm use {bc.node_version} > /dev/null 2>&1 && '
        f'{sub_cmd}'
    )
    return base_parts + ["bash", "-c", nvm_cmd]


def _summarize_output(stdout: str = "", stderr: str = "", max_lines: int = _OUTPUT_TAIL_LINES) -> dict:
    """
    Return only the last N combined output lines to keep MCP responses compact.
    stdout lines come first, followed by stderr lines, preserving rough chronology.
    """
    lines = []
    if stdout:
        lines.extend(stdout.splitlines())
    if stderr:
        lines.extend(stderr.splitlines())

    total_lines = len(lines)
    tail_lines = lines[-max_lines:]
    output = "\n".join(tail_lines).strip() or None
    last_error_line = next((line.strip() for line in reversed(stderr.splitlines()) if line.strip()), "")

    return {
        "output": output,
        "output_truncated": total_lines > len(tail_lines),
        "total_output_lines": total_lines,
        "returned_output_lines": len(tail_lines),
        "last_error_line": last_error_line,
    }


# ---------------------------------------------------------------------------
# TOOL 1 — bench_restart
# ---------------------------------------------------------------------------

def bench_restart(
    bench_id: str,
    target: Literal["all", "web", "worker", "scheduler"] = "all",
    _ip: str = "unknown",
) -> dict:
    """
    Restart supervisor/bench services for a given bench.

    Args:
        bench_id: Must match a key in config.benches[].id
        target:   'all' | 'web' | 'worker' | 'scheduler'  (default: 'all')
        _ip:      Caller IP for audit logging (injected by MCP layer).
    """
    # --- Validation ---
    err = validate_bench_id(bench_id)
    if err:
        audit_log("bench_restart", _ip, False, {"bench_id": bench_id, "reason": "invalid_bench_id"})
        return {"success": False, **err}

    valid_targets = {"all", "web", "worker", "scheduler"}
    if target not in valid_targets:
        audit_log("bench_restart", _ip, False, {"bench_id": bench_id, "reason": "invalid_target"})
        return {
            "success": False,
            "error": f"Invalid target '{target}'. Must be one of: {sorted(valid_targets)}",
        }

    # Ensure Docker container is running before issuing bench commands
    docker_err = ensure_bench_running(bench_id)
    if docker_err:
        audit_log("bench_restart", _ip, False, {"bench_id": bench_id, "reason": "docker_not_running"})
        return {"success": False, **docker_err}

    cfg = get_config()
    bc = cfg.get_bench(bench_id)

    # Build command — nvm-aware if node_version is configured
    subargs = ["restart"] if target == "all" else ["restart", target]
    cmd = _build_bench_cmd(bc, subargs)

    # Security: check blocked commands
    block_err = validate_bench_command(cmd)
    if block_err:
        audit_log("bench_restart", _ip, False, {"bench_id": bench_id, "reason": "blocked_command"})
        return {"success": False, **block_err}

    # --- Execute ---
    try:
        result = subprocess.run(
            cmd,
            cwd=bc.path,
            capture_output=True,
            text=True,
            timeout=60,
            shell=False,
        )
        success = result.returncode == 0
        audit_log(
            "bench_restart", _ip, success,
            {"bench_id": bench_id, "target": target, "returncode": result.returncode},
        )
        return {
            "success": success,
            "bench_id": bench_id,
            "bench_label": bc.label,
            "target": target,
            "output": result.stdout.strip() or None,
            "error": result.stderr.strip() if not success else None,
            "return_code": result.returncode,
        }
    except subprocess.TimeoutExpired:
        audit_log("bench_restart", _ip, False, {"bench_id": bench_id, "reason": "timeout"})
        memory.save_error(
            "bench restart timed out after 60 seconds.",
            "bench restart timed out. Try: docker restart <container> then bench restart manually.",
            tool_name="bench_restart", context_key="timeout_restart",
        )
        return {
            "success": False,
            "bench_id": bench_id,
            "bench_label": bc.label,
            "target": target,
            "error": "Command timed out after 60 seconds. The bench may be unresponsive.",
            "hint": f"Try running manually: cd {bc.path} && {bc.bench_cmd} restart",
        }
    except FileNotFoundError:
        audit_log("bench_restart", _ip, False, {"bench_id": bench_id, "reason": "bench_cmd_not_found"})
        return {
            "success": False,
            "bench_id": bench_id,
            "bench_label": bc.label,
            "target": target,
            "error": f"bench command not found: '{bc.bench_cmd}'",
            "hint": (
                "Check config.json → benches[].bench_cmd. "
                "Use the full path e.g. /home/user/frappe-bench/env/bin/bench"
            ),
        }
    except Exception as e:
        audit_log("bench_restart", _ip, False, {"bench_id": bench_id, "reason": str(type(e).__name__)})
        return {
            "success": False,
            "bench_id": bench_id,
            "error": f"Unexpected error: {e}",
        }


# ---------------------------------------------------------------------------
# TOOL 2 — bench_start
# ---------------------------------------------------------------------------

def bench_start(bench_id: str, _ip: str = "unknown") -> dict:
    """
    Start the Frappe bench server (bench start) in background inside Docker.

    Runs 'bench start' detached so the call returns immediately.
    The bench takes 15-30 seconds to be fully ready after this.

    Args:
        bench_id: Bench to start (must be a Docker-based bench in config)
    """
    err = validate_bench_id(bench_id)
    if err:
        audit_log("bench_start", _ip, False, {"bench_id": bench_id, "reason": "invalid_bench_id"})
        return {"success": False, **err}

    # Ensure container is running first
    docker_err = ensure_bench_running(bench_id)
    if docker_err:
        audit_log("bench_start", _ip, False, {"bench_id": bench_id, "reason": "docker_not_running"})
        return {"success": False, **docker_err}

    cfg = get_config()
    bc = cfg.get_bench(bench_id)

    container = _extract_docker_container(bc.bench_cmd)
    if not container:
        return {
            "success": False,
            "error": "bench_start only works for Docker-based benches.",
        }

    # Extract the working directory from bench_cmd (-w flag)
    parts = bc.bench_cmd.split()
    workdir = None
    try:
        w_idx = parts.index("-w")
        workdir = parts[w_idx + 1]
    except (ValueError, IndexError):
        pass

    # nvm setup if node_version is configured
    nvm_part = ""
    if bc.node_version:
        nvm_part = (
            'export NVM_DIR="$HOME/.nvm" && '
            '[ -s "$NVM_DIR/nvm.sh" ] && . "$NVM_DIR/nvm.sh" && '
            f'nvm use {bc.node_version} > /dev/null 2>&1 && '
        )

    log_file = f"/tmp/{bench_id}-start.log"

    # Use nohup + & so bench start runs in background after bash exits.
    # bash -l (login shell) sources the full profile so PATH includes bench.
    # We do NOT use 'docker exec -d' because it silently swallows startup errors.
    start_cmd = f'{nvm_part}nohup bench start > {log_file} 2>&1 &'

    # Build docker exec args — include -w if we have a workdir
    exec_args = ["docker", "exec"]
    if workdir:
        exec_args += ["-w", workdir]
    exec_args += [container, "bash", "-l", "-c", start_cmd]

    try:
        result = subprocess.run(
            exec_args,
            capture_output=True,
            text=True,
            timeout=20,  # bash returns immediately after backgrounding nohup
        )

        if result.returncode == 0:
            audit_log("bench_start", _ip, True, {"bench_id": bench_id})
            _bench_running_cache[bench_id] = (True, time.time() + _BENCH_CACHE_TTL)
            return {
                "success": True,
                "bench_id": bench_id,
                "bench_label": bc.label,
                "message": "bench start background mein chal raha hai.",
                "note": "Server ready hone mein 20-40 seconds lag sakte hain.",
                "log_file": f"docker exec {container} cat {log_file}",
            }
        else:
            err_msg = result.stderr.strip() or result.stdout.strip() or "Unknown error"
            audit_log("bench_start", _ip, False, {"bench_id": bench_id, "error": err_msg})
            return {
                "success": False,
                "bench_id": bench_id,
                "error": err_msg,
                "hint": f"Manually try: docker exec -w {workdir} {container} bench start",
            }

    except subprocess.TimeoutExpired:
        audit_log("bench_start", _ip, False, {"bench_id": bench_id, "reason": "timeout"})
        return {
            "success": False,
            "bench_id": bench_id,
            "error": "docker exec timed out after 20s.",
        }
    except FileNotFoundError:
        return {
            "success": False,
            "error": "docker command not found on host.",
        }
    except Exception as e:
        audit_log("bench_start", _ip, False, {"bench_id": bench_id, "reason": str(type(e).__name__)})
        return {
            "success": False,
            "bench_id": bench_id,
            "error": f"Unexpected error: {e}",
        }


# ---------------------------------------------------------------------------
# TOOL — bench_migrate
# ---------------------------------------------------------------------------

def bench_migrate(
    bench_id: str,
    site: str,
    force: bool = False,
    _ip: str = "unknown",
) -> dict:
    """
    Run database migrations for a Frappe site (bench --site {site} migrate).
    Use after installing/updating apps. Can take 1-5 minutes on large sites.

    Args:
        bench_id: Bench containing the site
        site:     Site name, e.g. 'test.localhost'
        force:    Pass --force to skip confirmation prompts
    """
    err = validate_bench_id(bench_id)
    if err:
        audit_log("bench_migrate", _ip, False, {"bench_id": bench_id, "reason": "invalid_bench_id"})
        return {"success": False, **err}

    docker_err = ensure_bench_running(bench_id)
    if docker_err:
        audit_log("bench_migrate", _ip, False, {"bench_id": bench_id, "reason": "docker_not_running"})
        return {"success": False, **docker_err}

    cfg = get_config()
    bc = cfg.get_bench(bench_id)

    subargs = ["--site", site, "migrate"]
    if force:
        subargs.append("--force")
    cmd = _build_bench_cmd(bc, subargs)

    try:
        result = subprocess.run(
            cmd,
            cwd=bc.path,
            capture_output=True,
            text=True,
            timeout=300,  # migrations on large sites can take several minutes
            shell=False,
        )
        success = result.returncode == 0
        audit_log(
            "bench_migrate", _ip, success,
            {"bench_id": bench_id, "site": site, "force": force, "returncode": result.returncode},
        )
        output_meta = _summarize_output(result.stdout or "", result.stderr or "")
        if not success:
            _mig_err = output_meta["last_error_line"] or "Migration failed."
            memory.save_error(
                _mig_err[:200],
                f"Migration failed. Check stderr. Fix: bench --site {site} migrate --skip-failing",
                tool_name="bench_migrate", context_key="migrate_error",
            )
            _mig_hints = memory.get_tool_hints("bench_migrate", "migrate_error")
            _mig_result = {
                "success": False,
                "bench_id": bench_id,
                "site": site,
                "force": force,
                "output": output_meta["output"],
                "output_truncated": output_meta["output_truncated"],
                "total_output_lines": output_meta["total_output_lines"],
                "returned_output_lines": output_meta["returned_output_lines"],
                "error": _mig_err,
                "return_code": result.returncode,
            }
            if _mig_hints:
                _mig_result["memory_hints"] = [h["fix_strategy"] for h in _mig_hints]
            return _mig_result
        return {
            "success": True,
            "bench_id": bench_id,
            "site": site,
            "force": force,
            "output": output_meta["output"],
            "output_truncated": output_meta["output_truncated"],
            "total_output_lines": output_meta["total_output_lines"],
            "returned_output_lines": output_meta["returned_output_lines"],
            "return_code": result.returncode,
        }
    except subprocess.TimeoutExpired:
        audit_log("bench_migrate", _ip, False, {"bench_id": bench_id, "reason": "timeout"})
        memory.save_error(
            "bench migrate timed out after 5 minutes.",
            f"Migration timed out. Check with: bench --site {site} doctor",
            tool_name="bench_migrate", context_key="timeout_migrate",
        )
        _mto_hints = memory.get_tool_hints("bench_migrate", "timeout_migrate")
        _mto_result = {
            "success": False,
            "bench_id": bench_id,
            "site": site,
            "error": "Migration timed out after 5 minutes. Site may still be migrating in background.",
            "hint": f"Check logs: bench --site {site} doctor",
        }
        if _mto_hints:
            _mto_result["memory_hints"] = [h["fix_strategy"] for h in _mto_hints]
        return _mto_result
    except Exception as e:
        audit_log("bench_migrate", _ip, False, {"bench_id": bench_id, "reason": str(type(e).__name__)})


# ---------------------------------------------------------------------------
# TOOL — bench_backup
# ---------------------------------------------------------------------------

def bench_backup(
    bench_id: str,
    site: str,
    with_files: bool = False,
    _ip: str = "unknown",
) -> dict:
    """
    Create a database backup of a Frappe site (bench --site {site} backup).

    Args:
        bench_id:   Bench containing the site
        site:       Site name, e.g. 'test.localhost'
        with_files: Also backup public/private files (larger, slower)
    """
    err = validate_bench_id(bench_id)
    if err:
        audit_log("bench_backup", _ip, False, {"bench_id": bench_id, "reason": "invalid_bench_id"})
        return {"success": False, **err}

    docker_err = ensure_bench_running(bench_id)
    if docker_err:
        audit_log("bench_backup", _ip, False, {"bench_id": bench_id, "reason": "docker_not_running"})
        return {"success": False, **docker_err}

    cfg = get_config()
    bc = cfg.get_bench(bench_id)

    subargs = ["--site", site, "backup"]
    if with_files:
        subargs.append("--with-files")
    cmd = _build_bench_cmd(bc, subargs)

    try:
        result = subprocess.run(
            cmd,
            cwd=bc.path,
            capture_output=True,
            text=True,
            timeout=180,
            shell=False,
        )
        success = result.returncode == 0

        # Try to extract backup file path from output
        backup_file = None
        for line in (result.stdout + result.stderr).splitlines():
            if "backup" in line.lower() and (".sql" in line or ".gz" in line):
                parts = line.split()
                for p in parts:
                    if ".sql" in p or ".gz" in p:
                        backup_file = p.strip()
                        break

        audit_log(
            "bench_backup", _ip, success,
            {"bench_id": bench_id, "site": site, "with_files": with_files},
        )
        return {
            "success": success,
            "bench_id": bench_id,
            "site": site,
            "with_files": with_files,
            "backup_file": backup_file,
            "output": result.stdout.strip() or None,
            "error": result.stderr.strip() if not success else None,
        }
    except subprocess.TimeoutExpired:
        audit_log("bench_backup", _ip, False, {"bench_id": bench_id, "reason": "timeout"})
        return {
            "success": False,
            "bench_id": bench_id,
            "site": site,
            "error": "Backup timed out after 3 minutes.",
        }
    except Exception as e:
        audit_log("bench_backup", _ip, False, {"bench_id": bench_id, "reason": str(type(e).__name__)})


def bench_build(
    bench_id: str,
    app: str = "",
    _ip: str = "unknown",
) -> dict:
    """
    Run 'bench build' to compile JS/CSS assets after editing frontend files.
    app: specific app to build (e.g. 'wlp'). Leave empty to build all apps.
    Takes 30-120 seconds depending on app size.
    """
    err = validate_bench_id(bench_id)
    if err:
        audit_log("bench_build", _ip, False, {"bench_id": bench_id, "reason": "invalid_bench_id"})
        return {"success": False, **err}

    docker_err = ensure_bench_running(bench_id)
    if docker_err:
        audit_log("bench_build", _ip, False, {"bench_id": bench_id, "reason": "docker_not_running"})
        return {"success": False, **docker_err}

    cfg = get_config()
    bc = cfg.benches[bench_id]

    subargs = ["build"]
    if app:
        subargs += ["--app", app]

    cmd = _build_bench_cmd(bc, subargs)
    audit_log("bench_build", _ip, True, {"bench_id": bench_id, "app": app or "all"})

    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        success = result.returncode == 0
        audit_log("bench_build", _ip, success, {
            "bench_id": bench_id, "app": app or "all", "rc": result.returncode
        })
        output_meta = _summarize_output(result.stdout or "", result.stderr or "")

        if success:
            return {
                "success": True,
                "bench_id": bench_id,
                "app": app or "all",
                "message": f"Build complete{' — ' + app if app else ''}. Changes are live.",
                "output": output_meta["output"],
                "output_truncated": output_meta["output_truncated"],
                "total_output_lines": output_meta["total_output_lines"],
                "returned_output_lines": output_meta["returned_output_lines"],
            }
        memory.save_error(
            f"Build failed (exit {result.returncode})",
            f"Build failed. Check JS/CSS syntax errors. Run: bench build --app {app or '<app>'} for full error.",
            tool_name="bench_build", context_key="build_error",
        )
        _build_hints = memory.get_tool_hints("bench_build", "build_error")
        _build_result = {
            "success": False,
            "bench_id": bench_id,
            "app": app or "all",
            "error": output_meta["last_error_line"] or f"Build failed (exit {result.returncode})",
            "output": output_meta["output"],
            "output_truncated": output_meta["output_truncated"],
            "total_output_lines": output_meta["total_output_lines"],
            "returned_output_lines": output_meta["returned_output_lines"],
            "return_code": result.returncode,
        }
        if _build_hints:
            _build_result["memory_hints"] = [h["fix_strategy"] for h in _build_hints]
        return _build_result
    except subprocess.TimeoutExpired:
        memory.save_error(
            "bench build timed out after 5 minutes.",
            f"Build timed out. Try: bench build --app {app or '<specific_app>'}",
            tool_name="bench_build", context_key="timeout_build",
        )
        return {"success": False, "bench_id": bench_id, "error": "Build timed out after 5 minutes."}
    except Exception as e:
        return {"success": False, "bench_id": bench_id, "error": str(e)}


def bench_setup_requirements(
    bench_id: str,
    _ip: str = "unknown",
) -> dict:
    """
    Run 'bench setup requirements' and return only the last 20 output lines.
    Useful after pulling Python dependency changes.
    """
    err = validate_bench_id(bench_id)
    if err:
        audit_log("bench_setup_requirements", _ip, False, {"bench_id": bench_id, "reason": "invalid_bench_id"})
        return {"success": False, **err}

    docker_err = ensure_bench_running(bench_id)
    if docker_err:
        audit_log("bench_setup_requirements", _ip, False, {"bench_id": bench_id, "reason": "docker_not_running"})
        return {"success": False, **docker_err}

    cfg = get_config()
    bc = cfg.get_bench(bench_id)
    cmd = _build_bench_cmd(bc, ["setup", "requirements"])

    try:
        result = subprocess.run(
            cmd,
            cwd=bc.path,
            capture_output=True,
            text=True,
            timeout=600,
            shell=False,
        )
        success = result.returncode == 0
        audit_log(
            "bench_setup_requirements", _ip, success,
            {"bench_id": bench_id, "returncode": result.returncode},
        )
        output_meta = _summarize_output(result.stdout or "", result.stderr or "")

        if success:
            return {
                "success": True,
                "bench_id": bench_id,
                "message": "bench setup requirements complete.",
                "output": output_meta["output"],
                "output_truncated": output_meta["output_truncated"],
                "total_output_lines": output_meta["total_output_lines"],
                "returned_output_lines": output_meta["returned_output_lines"],
                "return_code": result.returncode,
            }

        _req_err = output_meta["last_error_line"] or f"bench setup requirements failed (exit {result.returncode})"
        memory.save_error(
            _req_err[:200],
            "Requirements setup failed. Check pip/npm dependency errors in the last output lines.",
            tool_name="bench_setup_requirements", context_key="requirements_error",
        )
        _req_hints = memory.get_tool_hints("bench_setup_requirements", "requirements_error")
        _req_result = {
            "success": False,
            "bench_id": bench_id,
            "error": _req_err,
            "output": output_meta["output"],
            "output_truncated": output_meta["output_truncated"],
            "total_output_lines": output_meta["total_output_lines"],
            "returned_output_lines": output_meta["returned_output_lines"],
            "return_code": result.returncode,
        }
        if _req_hints:
            _req_result["memory_hints"] = [h["fix_strategy"] for h in _req_hints]
        return _req_result
    except subprocess.TimeoutExpired:
        memory.save_error(
            "bench setup requirements timed out after 10 minutes.",
            "Requirements setup timed out. Retry, or run manually in terminal to inspect full output.",
            tool_name="bench_setup_requirements", context_key="timeout_requirements",
        )
        return {"success": False, "bench_id": bench_id, "error": "bench setup requirements timed out after 10 minutes."}
    except Exception as e:
        return {"success": False, "bench_id": bench_id, "error": str(e)}


def bench_new_site(bench_id: str, site_name: str, install_apps: Optional[list] = None) -> dict:
    """[Phase 2] Create a new Frappe site on a bench."""
    raise NotImplementedError("bench_new_site is not yet implemented (Phase 2).")


def bench_install_app(bench_id: str, site: str, app_name: str) -> dict:
    """[Phase 2] Install an app on a site."""
    raise NotImplementedError("bench_install_app is not yet implemented (Phase 2).")


def bench_update(bench_id: str, apps: Optional[list] = None) -> dict:
    """[Phase 2] Pull latest code and run patches for apps in a bench."""
    raise NotImplementedError("bench_update is not yet implemented (Phase 2).")
