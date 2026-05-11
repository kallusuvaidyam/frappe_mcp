"""
tools/file_manager.py — Read, write, delete, and search files in bench directories.
All paths are relative to the bench root and validated against path traversal.
"""

import re
from pathlib import Path
from typing import Optional

from config import get_config
from logger import audit_log
from memory.memory_manager import memory
from security import validate_bench_id

MAX_READ_BYTES  = 100 * 1024   # 100 KB
MAX_WRITE_BYTES = 200 * 1024   # 200 KB
MAX_SEARCH_RESULTS = 50

ALLOWED_WRITE_EXTENSIONS = {
    ".py", ".js", ".ts", ".css", ".html", ".json", ".txt", ".md",
    ".xml", ".csv", ".jinja2", ".vue", ".jsx", ".tsx", ".yaml", ".yml",
    ".sh", ".ini", ".cfg", ".toml",
}

BLOCKED_FILENAMES = {
    "site_config.json", "common_site_config.json",
    ".env", "password.json", "passwords.json",
}


def _resolve(bench_id: str, rel_path: str) -> "Path | dict":
    """
    Resolve rel_path relative to bench root.
    Returns a Path if safe, or an error dict if invalid / traversal detected.
    """
    err = validate_bench_id(bench_id)
    if err:
        return err

    cfg = get_config()
    bench_root = Path(cfg.benches[bench_id].path).resolve()

    clean = rel_path.lstrip("/").lstrip("\\").replace("..", "")
    target = (bench_root / clean).resolve()

    try:
        target.relative_to(bench_root)
    except ValueError:
        return {"error": f"Path '{rel_path}' is outside bench directory. Path traversal not allowed."}

    return target


# ---------------------------------------------------------------------------
# list_directory
# ---------------------------------------------------------------------------

def list_directory(
    bench_id: str,
    rel_path: str = ".",
    _ip: str = "unknown",
) -> dict:
    """
    List files and directories at rel_path inside the bench.
    rel_path is relative to bench root, e.g. 'apps/wlp/wlp/public/js'.
    Hidden dirs (node_modules, __pycache__, .git) are excluded automatically.
    """
    target = _resolve(bench_id, rel_path)
    if isinstance(target, dict):
        return {"success": False, **target}

    if not target.exists():
        return {"success": False, "error": f"Path not found: {rel_path}"}
    if not target.is_dir():
        return {"success": False, "error": f"Not a directory: {rel_path}"}

    SKIP_DIRS = {"node_modules", "__pycache__", ".git", ".tox", "dist", "build", "venv", "env"}

    items = []
    for entry in sorted(target.iterdir(), key=lambda e: (e.is_file(), e.name)):
        if entry.name in SKIP_DIRS:
            continue
        if entry.name.startswith(".") and entry.name not in {".gitignore", ".eslintrc"}:
            continue
        item = {"name": entry.name, "type": "dir" if entry.is_dir() else "file"}
        if entry.is_file():
            item["size_kb"] = round(entry.stat().st_size / 1024, 1)
        items.append(item)

    cfg = get_config()
    bench_root = Path(cfg.benches[bench_id].path)
    display_path = str(target.relative_to(bench_root))

    return {
        "success": True,
        "bench_id": bench_id,
        "path": display_path,
        "items": items,
        "count": len(items),
    }


# ---------------------------------------------------------------------------
# read_file
# ---------------------------------------------------------------------------

def read_file(
    bench_id: str,
    rel_path: str,
    _ip: str = "unknown",
) -> dict:
    """
    Read a file's content from the bench directory.
    Files larger than 100KB are truncated with a warning.
    """
    target = _resolve(bench_id, rel_path)
    if isinstance(target, dict):
        memory.save_error(
            target.get("error", "path_blocked"),
            "No '..' in paths. Use paths relative to bench root. Example: apps/myapp/myapp/file.py",
            tool_name="read_file", context_key="path_blocked",
        )
        return {"success": False, **target}

    if not target.exists():
        return {"success": False, "error": f"File not found: {rel_path}"}
    if not target.is_file():
        return {"success": False, "error": f"'{rel_path}' is a directory, not a file."}

    size = target.stat().st_size
    truncated = False

    try:
        raw = target.read_bytes()
        if len(raw) > MAX_READ_BYTES:
            raw = raw[:MAX_READ_BYTES]
            truncated = True
        content = raw.decode("utf-8", errors="replace")
        if truncated:
            content = content.rsplit("\n", 1)[0]
    except Exception as e:
        memory.save_error(
            str(e),
            "Cannot read file. May be binary or permission issue. Check with list_directory.",
            tool_name="read_file", context_key="read_error",
        )
        return {"success": False, "error": f"Cannot read file: {e}"}

    audit_log("read_file", _ip, True, {"bench_id": bench_id, "path": rel_path})

    result = {
        "success": True,
        "path": rel_path,
        "content": content,
        "lines": content.count("\n") + 1,
        "size_kb": round(size / 1024, 1),
    }
    if truncated:
        result["warning"] = f"Truncated at {MAX_READ_BYTES // 1024}KB. Full file is {size // 1024}KB — use offset/limit if needed."
    return result


# ---------------------------------------------------------------------------
# write_file
# ---------------------------------------------------------------------------

def write_file(
    bench_id: str,
    rel_path: str,
    content: str,
    create_dirs: bool = False,
    _ip: str = "unknown",
) -> dict:
    """
    Write (create or overwrite) a file inside the bench directory.
    create_dirs=True will create missing parent directories.
    """
    target = _resolve(bench_id, rel_path)
    if isinstance(target, dict):
        memory.save_error(
            target.get("error", "path_blocked"),
            "No '..' in paths. Use paths relative to bench root. Example: apps/myapp/myapp/file.py",
            tool_name="write_file", context_key="path_blocked",
        )
        return {"success": False, **target}

    if target.suffix.lower() not in ALLOWED_WRITE_EXTENSIONS:
        memory.save_error(
            f"Extension '{target.suffix}' not allowed for writing.",
            "Allowed extensions: .py .js .ts .json .html .css. Binary files cannot be written.",
            tool_name="write_file", context_key="ext_blocked",
        )
        _ext_hints = memory.get_tool_hints("write_file", "ext_blocked")
        _ext_result = {
            "success": False,
            "error": f"Extension '{target.suffix}' not allowed for writing.",
            "allowed": sorted(ALLOWED_WRITE_EXTENSIONS),
        }
        if _ext_hints:
            _ext_result["memory_hints"] = [h["fix_strategy"] for h in _ext_hints]
        return _ext_result

    if target.name in BLOCKED_FILENAMES:
        memory.save_error(
            f"Protected file: {target.name}",
            "site_config.json and .env are protected. Read-only for security.",
            tool_name="write_file", context_key="protected_file",
        )
        return {"success": False, "error": f"'{target.name}' is protected and cannot be modified."}

    encoded = content.encode("utf-8")
    if len(encoded) > MAX_WRITE_BYTES:
        return {
            "success": False,
            "error": f"Content is {len(encoded) // 1024}KB — exceeds {MAX_WRITE_BYTES // 1024}KB limit.",
        }

    if not target.parent.exists():
        if create_dirs:
            target.parent.mkdir(parents=True, exist_ok=True)
        else:
            return {
                "success": False,
                "error": f"Directory '{target.parent.name}' does not exist. Set create_dirs=True to create it.",
            }

    existed = target.exists()
    try:
        target.write_text(content, encoding="utf-8")
    except Exception as e:
        memory.save_error(
            str(e),
            "Cannot write. Check disk space and Docker container file permissions.",
            tool_name="write_file", context_key="write_error",
        )
        return {"success": False, "error": f"Cannot write file: {e}"}

    audit_log("write_file", _ip, True, {"bench_id": bench_id, "path": rel_path, "action": "updated" if existed else "created"})
    return {
        "success": True,
        "path": rel_path,
        "action": "updated" if existed else "created",
        "lines": content.count("\n") + 1,
        "size_kb": round(len(encoded) / 1024, 1),
    }


# ---------------------------------------------------------------------------
# delete_file
# ---------------------------------------------------------------------------

def delete_file(
    bench_id: str,
    rel_path: str,
    confirmed: bool = False,
    _ip: str = "unknown",
) -> dict:
    """
    Delete a file from the bench directory.
    confirmed=False (default) returns a preview without deleting.
    confirmed=True actually deletes.
    """
    if not confirmed:
        return {
            "success": False,
            "blocked": True,
            "path": rel_path,
            "error": "Delete blocked. confirmed=True pass karo actually delete karne ke liye.",
        }

    target = _resolve(bench_id, rel_path)
    if isinstance(target, dict):
        return {"success": False, **target}

    if not target.exists():
        return {"success": False, "error": f"File not found: {rel_path}"}
    if target.is_dir():
        return {"success": False, "error": f"'{rel_path}' is a directory. Only individual files can be deleted."}
    if target.name in BLOCKED_FILENAMES:
        return {"success": False, "error": f"'{target.name}' is protected and cannot be deleted."}

    try:
        target.unlink()
    except Exception as e:
        return {"success": False, "error": f"Cannot delete: {e}"}

    audit_log("delete_file", _ip, True, {"bench_id": bench_id, "path": rel_path})
    return {"success": True, "path": rel_path, "action": "deleted"}


# ---------------------------------------------------------------------------
# search_files
# ---------------------------------------------------------------------------

def search_files(
    bench_id: str,
    pattern: str,
    rel_path: str = ".",
    extensions: Optional[list] = None,
    _ip: str = "unknown",
) -> dict:
    """
    Search for a text pattern (regex) across files in the bench.
    extensions: e.g. ['.py', '.js'] to narrow scope (optional).
    Returns up to 50 matching files with line numbers and snippets.
    """
    root = _resolve(bench_id, rel_path)
    if isinstance(root, dict):
        return {"success": False, **root}

    if not root.is_dir():
        return {"success": False, "error": f"Not a directory: {rel_path}"}

    try:
        regex = re.compile(pattern, re.IGNORECASE)
    except re.error as e:
        return {"success": False, "error": f"Invalid regex: {e}"}

    ext_filter = {e.lower() if e.startswith(".") else f".{e.lower()}" for e in extensions} if extensions else None

    SKIP_DIRS = {"node_modules", "__pycache__", ".git", "dist", "build", "venv", "env"}
    results = []
    scanned = 0

    cfg = get_config()
    bench_root = Path(cfg.benches[bench_id].path)

    for file_path in sorted(root.rglob("*")):
        if not file_path.is_file():
            continue
        if any(skip in file_path.parts for skip in SKIP_DIRS):
            continue
        if ext_filter and file_path.suffix.lower() not in ext_filter:
            continue
        if file_path.stat().st_size > MAX_READ_BYTES:
            continue

        scanned += 1
        try:
            text = file_path.read_text(encoding="utf-8", errors="replace")
            matches = []
            for i, line in enumerate(text.splitlines(), 1):
                if regex.search(line):
                    matches.append({"line": i, "text": line.strip()[:200]})
            if matches:
                results.append({
                    "file": str(file_path.relative_to(bench_root)),
                    "matches": matches[:10],
                    "total_matches": len(matches),
                })
                if len(results) >= MAX_SEARCH_RESULTS:
                    break
        except Exception:
            continue

    audit_log("search_files", _ip, True, {"bench_id": bench_id, "pattern": pattern})
    return {
        "success": True,
        "pattern": pattern,
        "files_scanned": scanned,
        "files_with_matches": len(results),
        "results": results,
        **({"note": f"Stopped at {MAX_SEARCH_RESULTS} files. Narrow rel_path or add extensions filter."} if len(results) >= MAX_SEARCH_RESULTS else {}),
    }
