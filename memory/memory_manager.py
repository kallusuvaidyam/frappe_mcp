import sqlite3
import json
import time
from pathlib import Path

DB_PATH = Path(__file__).parent / "memory.db"


class MemoryManager:
    def __init__(self):
        self.conn = sqlite3.connect(DB_PATH)
        self.conn.row_factory = sqlite3.Row
        self._create_tables()

    def _create_tables(self):
        cursor = self.conn.cursor()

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

        self.conn.commit()

    # ======================================================================
    # WORKFLOW MEMORY
    # ======================================================================

    def save_workflow(self, workflow_name, steps):
        cursor = self.conn.cursor()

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

        self.conn.commit()

    def get_workflows(self, workflow_name):
        cursor = self.conn.cursor()

        cursor.execute("""
        SELECT * FROM workflow_memory
        WHERE workflow_name = ?
        ORDER BY success_count DESC
        """, (workflow_name,))

        rows = cursor.fetchall()

        return [dict(row) for row in rows]

    # ======================================================================
    # SELECTOR MEMORY
    # ======================================================================

    def save_selector_success(self, selector):
        cursor = self.conn.cursor()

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

        self.conn.commit()

    def save_selector_failure(self, selector):
        cursor = self.conn.cursor()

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

        self.conn.commit()

    def get_best_selector(self, selector):
        cursor = self.conn.cursor()

        cursor.execute("""
        SELECT * FROM selector_memory
        WHERE selector = ?
        ORDER BY success_count DESC
        LIMIT 1
        """, (selector,))

        row = cursor.fetchone()

        return dict(row) if row else None

    # ======================================================================
    # ERROR MEMORY
    # ======================================================================

    def save_error(self, error_text, fix_strategy=""):
        cursor = self.conn.cursor()

        cursor.execute("""
        INSERT INTO error_memory (
            error_text,
            fix_strategy,
            created_at
        )
        VALUES (?, ?, ?)
        """, (
            error_text,
            fix_strategy,
            time.time()
        ))

        self.conn.commit()

    def get_similar_errors(self, text):
        cursor = self.conn.cursor()

        cursor.execute("""
        SELECT * FROM error_memory
        WHERE error_text LIKE ?
        ORDER BY id DESC
        LIMIT 10
        """, (f"%{text}%",))

        rows = cursor.fetchall()

        return [dict(row) for row in rows]


memory = MemoryManager()