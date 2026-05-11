import sqlite3
import json
import time
from pathlib import Path

DB_PATH = Path(__file__).parent / "memory.db"


class MemoryManager:
    def __init__(self):
        self._create_tables()
        self._migrate_tables()

    def _connect(self):
        conn = sqlite3.connect(DB_PATH, timeout=30)
        conn.row_factory = sqlite3.Row
        return conn

    def _create_tables(self):
        conn = self._connect()
        try:
            cursor = conn.cursor()

            # ------------------------------------------------------------------
            # Workflow Memory
            # ------------------------------------------------------------------
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS workflow_memory (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workflow_name TEXT,
                steps_json TEXT,
                success_count INTEGER DEFAULT 0,
                fail_count INTEGER DEFAULT 0,
                last_used REAL
            )
            """)

            # ------------------------------------------------------------------
            # Selector Memory
            # ------------------------------------------------------------------
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS selector_memory (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                selector TEXT,
                alternative_selector TEXT,
                success_count INTEGER DEFAULT 0,
                fail_count INTEGER DEFAULT 0,
                last_success REAL
            )
            """)

            # ------------------------------------------------------------------
            # Error Memory
            # ------------------------------------------------------------------
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS error_memory (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                error_text TEXT,
                fix_strategy TEXT,
                resolved INTEGER DEFAULT 0,
                created_at REAL
            )
            """)

            # ------------------------------------------------------------------
            # Site Memory — persists site topology across server restarts
            # ------------------------------------------------------------------
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS site_memory (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                site_name TEXT NOT NULL,
                bench_id TEXT NOT NULL,
                port INTEGER,
                installed_apps TEXT DEFAULT '[]',
                status TEXT DEFAULT 'unknown',
                last_verified REAL,
                UNIQUE(site_name, bench_id) ON CONFLICT REPLACE
            )
            """)

            # ------------------------------------------------------------------
            # API Endpoint Memory — tracks which endpoints returned 200
            # ------------------------------------------------------------------
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS api_endpoint_memory (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                endpoint TEXT NOT NULL,
                method TEXT NOT NULL,
                site_name TEXT NOT NULL,
                success_count INTEGER DEFAULT 1,
                last_used REAL,
                UNIQUE(endpoint, method, site_name) ON CONFLICT REPLACE
            )
            """)

            conn.commit()
        finally:
            conn.close()

    def _migrate_tables(self):
        """Idempotent schema migration — adds new columns if not already present."""
        conn = self._connect()
        try:
            cursor = conn.cursor()
            for sql in [
                "ALTER TABLE error_memory ADD COLUMN tool_name TEXT DEFAULT ''",
                "ALTER TABLE error_memory ADD COLUMN context_key TEXT DEFAULT ''",
                "ALTER TABLE error_memory ADD COLUMN occurrence_count INTEGER DEFAULT 1",
                "ALTER TABLE error_memory ADD COLUMN last_seen REAL",
            ]:
                try:
                    cursor.execute(sql)
                except Exception:
                    pass  # column already exists
            conn.commit()
        finally:
            conn.close()

    # ======================================================================
    # WORKFLOW MEMORY
    # ======================================================================

    def save_workflow(self, workflow_name, steps):
        conn = self._connect()
        try:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT INTO workflow_memory (
                workflow_name,
                steps_json,
                last_used
            )
            VALUES (?, ?, ?)
            """, (
                workflow_name,
                json.dumps(steps),
                time.time()
            ))
            conn.commit()
        finally:
            conn.close()

    def get_workflows(self, workflow_name):
        conn = self._connect()
        try:
            cursor = conn.cursor()
            cursor.execute("""
            SELECT * FROM workflow_memory
            WHERE workflow_name = ?
            ORDER BY success_count DESC
            """, (workflow_name,))
            rows = cursor.fetchall()
            return [dict(row) for row in rows]
        finally:
            conn.close()

    # ======================================================================
    # SELECTOR MEMORY
    # ======================================================================

    def save_selector_success(self, selector):
        conn = self._connect()
        try:
            cursor = conn.cursor()
            cursor.execute("""
            SELECT * FROM selector_memory
            WHERE selector = ?
            """, (selector,))
            row = cursor.fetchone()

            if row:
                cursor.execute("""
                UPDATE selector_memory
                SET success_count = success_count + 1,
                    last_success = ?
                WHERE selector = ?
                """, (
                    time.time(),
                    selector
                ))
            else:
                cursor.execute("""
                INSERT INTO selector_memory (
                    selector,
                    success_count,
                    last_success
                )
                VALUES (?, ?, ?)
                """, (
                    selector,
                    1,
                    time.time()
                ))

            conn.commit()
        finally:
            conn.close()

    def save_selector_failure(self, selector):
        conn = self._connect()
        try:
            cursor = conn.cursor()
            cursor.execute("""
            SELECT * FROM selector_memory
            WHERE selector = ?
            """, (selector,))
            row = cursor.fetchone()

            if row:
                cursor.execute("""
                UPDATE selector_memory
                SET fail_count = fail_count + 1
                WHERE selector = ?
                """, (selector,))
            else:
                cursor.execute("""
                INSERT INTO selector_memory (
                    selector,
                    fail_count
                )
                VALUES (?, ?)
                """, (
                    selector,
                    1
                ))

            conn.commit()
        finally:
            conn.close()

    def get_best_selector(self, selector):
        conn = self._connect()
        try:
            cursor = conn.cursor()
            cursor.execute("""
            SELECT * FROM selector_memory
            WHERE selector = ?
            ORDER BY success_count DESC
            LIMIT 1
            """, (selector,))
            row = cursor.fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    # ======================================================================
    # ERROR MEMORY
    # ======================================================================

    def save_error(self, error_text, fix_strategy="", tool_name="", context_key=""):
        conn = self._connect()
        try:
            cursor = conn.cursor()
            now = time.time()

            if tool_name and context_key:
                cursor.execute(
                    "SELECT id FROM error_memory WHERE tool_name=? AND context_key=?",
                    (tool_name, context_key),
                )
                row = cursor.fetchone()
                if row:
                    cursor.execute(
                        """UPDATE error_memory
                           SET occurrence_count = occurrence_count + 1,
                               last_seen = ?,
                               error_text = ?,
                               fix_strategy = ?
                           WHERE id = ?""",
                        (now, error_text, fix_strategy, row["id"]),
                    )
                    conn.commit()
                    return

            cursor.execute(
                """INSERT INTO error_memory
                   (error_text, fix_strategy, tool_name, context_key,
                    occurrence_count, last_seen, created_at, resolved)
                   VALUES (?, ?, ?, ?, 1, ?, ?, 0)""",
                (error_text, fix_strategy, tool_name, context_key, now, now),
            )
            conn.commit()
        finally:
            conn.close()

    def get_tool_hints(self, tool_name, context_key=""):
        """Return up to 3 fix hints for a tool, optionally filtered by context_key."""
        conn = self._connect()
        try:
            cursor = conn.cursor()
            if context_key:
                cursor.execute(
                    """SELECT fix_strategy, occurrence_count, context_key FROM error_memory
                       WHERE tool_name=? AND context_key=? AND resolved=0
                       ORDER BY last_seen DESC LIMIT 3""",
                    (tool_name, context_key),
                )
            else:
                cursor.execute(
                    """SELECT fix_strategy, occurrence_count, context_key FROM error_memory
                       WHERE tool_name=? AND resolved=0
                       ORDER BY last_seen DESC LIMIT 3""",
                    (tool_name,),
                )
            rows = cursor.fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def get_similar_errors(self, text):
        conn = self._connect()
        try:
            cursor = conn.cursor()
            cursor.execute("""
            SELECT * FROM error_memory
            WHERE error_text LIKE ?
            ORDER BY id DESC
            LIMIT 10
            """, (f"%{text}%",))
            rows = cursor.fetchall()
            return [dict(row) for row in rows]
        finally:
            conn.close()

    # ======================================================================
    # SITE MEMORY
    # ======================================================================

    def save_site_facts(self, site_name, bench_id, port=None, installed_apps=None, status="unknown"):
        """Upsert site topology — replaces existing row for same site+bench."""
        conn = self._connect()
        try:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT INTO site_memory (site_name, bench_id, port, installed_apps, status, last_verified)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(site_name, bench_id) DO UPDATE SET
                port = COALESCE(excluded.port, port),
                installed_apps = COALESCE(excluded.installed_apps, installed_apps),
                status = excluded.status,
                last_verified = excluded.last_verified
            """, (
                site_name, bench_id, port,
                json.dumps(installed_apps) if installed_apps is not None else None,
                status, time.time(),
            ))
            conn.commit()
        finally:
            conn.close()

    def get_site_facts(self, site_name):
        """Return latest known facts for a site, or None."""
        conn = self._connect()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM site_memory WHERE site_name=? ORDER BY last_verified DESC LIMIT 1",
                (site_name,),
            )
            row = cursor.fetchone()
            if not row:
                return None
            result = dict(row)
            try:
                result["installed_apps"] = json.loads(result["installed_apps"] or "[]")
            except Exception:
                result["installed_apps"] = []
            return result
        finally:
            conn.close()

    def get_all_known_sites(self):
        """Return all sites in memory, most recently verified first."""
        conn = self._connect()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM site_memory ORDER BY last_verified DESC")
            rows = cursor.fetchall()
            results = []
            for row in rows:
                r = dict(row)
                try:
                    r["installed_apps"] = json.loads(r["installed_apps"] or "[]")
                except Exception:
                    r["installed_apps"] = []
                results.append(r)
            return results
        finally:
            conn.close()

    # ======================================================================
    # API ENDPOINT MEMORY
    # ======================================================================

    def save_api_endpoint(self, endpoint, method, site_name):
        """Upsert a successful API endpoint — increments success_count."""
        conn = self._connect()
        try:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT INTO api_endpoint_memory (endpoint, method, site_name, success_count, last_used)
            VALUES (?, ?, ?, 1, ?)
            ON CONFLICT(endpoint, method, site_name) DO UPDATE SET
                success_count = success_count + 1,
                last_used = excluded.last_used
            """, (endpoint, method, site_name, time.time()))
            conn.commit()
        finally:
            conn.close()

    def get_known_endpoints(self, site_name, limit=10):
        """Return most-used working endpoints for a site."""
        conn = self._connect()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """SELECT endpoint, method, success_count FROM api_endpoint_memory
                   WHERE site_name=? ORDER BY success_count DESC, last_used DESC LIMIT ?""",
                (site_name, limit),
            )
            return [dict(r) for r in cursor.fetchall()]
        finally:
            conn.close()


memory = MemoryManager()
