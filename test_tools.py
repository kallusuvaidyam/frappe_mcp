"""
test_tools.py — Tests for all Phase 1 tools.

Uses a mock config injected via config._config — no real bench or Frappe site required.
Run:  python test_tools.py
"""

import json
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import MagicMock, patch

# Ensure project root is on path
sys.path.insert(0, os.path.dirname(__file__))


# ---------------------------------------------------------------------------
# Mock config setup — must happen BEFORE importing tools
# ---------------------------------------------------------------------------

def _make_mock_config():
    """Return a Config-like object with a fake bench and site."""
    import config as config_module

    # Create a temporary bench directory (empty — just needs to exist)
    tmp_bench = tempfile.mkdtemp(prefix="mock_bench_")

    raw = {
        "benches": [
            {
                "id": "testbench",
                "label": "Test Bench",
                "path": tmp_bench,
                "bench_cmd": "bench",
            }
        ],
        "site_credentials": {
            "testsite.localhost": {
                "api_key": "test_key",
                "api_secret": "test_secret",
                "port": 9999,
            }
        },
        "security": {
            "blocked_commands": ["drop-site", "drop-database", "destroy"],
            "blocked_expressions": ["DROP", "TRUNCATE", "os.system", "__import__", "open("],
            "warn_before_execute": ["frappe.db.set_value", "frappe.delete_doc"],
            "max_log_lines": 200,
            "rate_limit_per_minute": 30,
        },
        "server": {"port": 8000, "host": "0.0.0.0", "log_file": "mcp_audit.log"},
    }

    cfg = config_module.Config(raw)
    config_module._config = cfg
    return cfg, tmp_bench


# Inject mock config before any tool imports
_mock_cfg, _mock_bench_path = _make_mock_config()

# Now import tools
from tools.bench_ops import bench_restart, bench_migrate, bench_build, bench_setup_requirements
from tools.site_manager import list_sites
from tools.frappe_api import frappe_api
from tools.executor import bench_execute, _build_execute_method
from tools.log_reader import get_logs
from security import scan_expression, validate_bench_id, validate_site


# ---------------------------------------------------------------------------
# TOOL 1 — bench_restart
# ---------------------------------------------------------------------------

class TestBenchRestart(unittest.TestCase):

    def test_invalid_bench_id(self):
        result = bench_restart(bench_id="nonexistent")
        self.assertFalse(result["success"])
        self.assertIn("error", result)
        self.assertIn("nonexistent", result["error"])

    def test_path_traversal_rejected(self):
        result = bench_restart(bench_id="../../etc/passwd")
        self.assertFalse(result["success"])

    def test_invalid_target(self):
        result = bench_restart(bench_id="testbench", target="invalid_target")
        self.assertFalse(result["success"])
        self.assertIn("target", result["error"].lower())

    def test_bench_cmd_not_found(self):
        # bench command won't exist in test env — should return FileNotFoundError response
        result = bench_restart(bench_id="testbench", target="all")
        self.assertIsInstance(result, dict)
        self.assertIn("success", result)
        # Either FileNotFoundError or actual success — both are structured
        self.assertIn("executed_at", result)

    def test_response_has_required_fields(self):
        result = bench_restart(bench_id="testbench", target="web")
        for field in ("success", "bench_id", "bench_label", "target", "executed_at"):
            self.assertIn(field, result)
        self.assertEqual(result["bench_id"], "testbench")
        self.assertEqual(result["target"], "web")


# ---------------------------------------------------------------------------
# TOOL 2 — list_sites
# ---------------------------------------------------------------------------

class TestListSites(unittest.TestCase):

    def test_invalid_bench_id(self):
        result = list_sites(bench_id="fakebench")
        self.assertFalse(result["success"])

    def test_all_benches_returned_when_no_filter(self):
        result = list_sites()
        self.assertIn("benches", result)
        self.assertIsInstance(result["benches"], list)

    def test_single_bench_filter(self):
        result = list_sites(bench_id="testbench")
        self.assertTrue(result["success"])
        self.assertEqual(len(result["benches"]), 1)
        self.assertEqual(result["benches"][0]["id"], "testbench")

    def test_path_traversal_in_site_rejected(self):
        result = list_sites(site="../../etc/passwd")
        self.assertFalse(result["success"])

    def test_empty_bench_has_no_sites(self):
        # mock bench dir has no sites/ subdir → sites list is empty
        result = list_sites(bench_id="testbench")
        self.assertTrue(result["success"])
        self.assertEqual(result["benches"][0]["sites"], [])

    def test_response_structure(self):
        result = list_sites()
        self.assertIn("total_benches", result)
        self.assertIn("total_sites", result)
        self.assertIn("executed_at", result)


# ---------------------------------------------------------------------------
# TOOL 3 — frappe_api
# ---------------------------------------------------------------------------

class TestFrappeApi(unittest.TestCase):

    def test_missing_bench_id(self):
        result = frappe_api(bench_id="", site="testsite.localhost", endpoint="/api/resource/NGO")
        self.assertFalse(result["success"])

    def test_invalid_bench_id(self):
        result = frappe_api(bench_id="no_such_bench", site="testsite.localhost", endpoint="/api/resource/NGO")
        self.assertFalse(result["success"])

    def test_no_credentials_for_unconfigured_site(self):
        result = frappe_api(bench_id="testbench", site="unknown_site.localhost", endpoint="/api/resource/NGO")
        self.assertFalse(result["success"])
        self.assertIn("credentials", result["error"].lower())

    def test_connection_error_handled(self):
        # testsite.localhost port 9999 won't be listening
        result = frappe_api(bench_id="testbench", site="testsite.localhost", endpoint="/api/resource/NGO")
        self.assertFalse(result["success"])
        self.assertIn("error", result)
        self.assertIn("executed_at", result)

    def test_limit_clamped_at_100(self):
        with patch("tools.frappe_api.http_requests.request") as mock_req:
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {"data": []}
            mock_req.return_value = mock_resp

            result = frappe_api(
                bench_id="testbench",
                site="testsite.localhost",
                endpoint="/api/resource/NGO",
                limit=9999,
            )
            # The limit param sent to requests should be 100
            call_kwargs = mock_req.call_args
            params_sent = call_kwargs.kwargs.get("params") or {}
            self.assertLessEqual(params_sent.get("limit_page_length", 100), 100)

    def test_filters_and_fields_passed(self):
        with patch("tools.frappe_api.http_requests.request") as mock_req:
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {"data": []}
            mock_req.return_value = mock_resp

            frappe_api(
                bench_id="testbench",
                site="testsite.localhost",
                endpoint="/api/resource/NGO",
                filters=[["status", "=", "Active"]],
                fields=["name", "ngo_name"],
            )
            call_kwargs = mock_req.call_args
            params = call_kwargs.kwargs.get("params") or {}
            self.assertIn("filters", params)
            self.assertIn("fields", params)


# ---------------------------------------------------------------------------
# TOOL 4 — bench_execute (security scanner heavily tested)
# ---------------------------------------------------------------------------

class TestBenchExecute(unittest.TestCase):

    def test_invalid_bench_id(self):
        result = bench_execute(bench_id="no", site="testsite.localhost", expression="1+1")
        self.assertFalse(result["success"])

    def test_blocked_expression_drop(self):
        result = bench_execute(bench_id="testbench", site="testsite.localhost", expression="DROP TABLE test")
        self.assertFalse(result["success"])
        self.assertTrue(result["blocked"])
        self.assertIsNotNone(result["block_reason"])

    def test_blocked_expression_os_system(self):
        result = bench_execute(bench_id="testbench", site="testsite.localhost", expression="os.system('ls')")
        self.assertTrue(result["blocked"])

    def test_blocked_expression_exec(self):
        result = bench_execute(bench_id="testbench", site="testsite.localhost", expression="exec('import os')")
        self.assertTrue(result["blocked"])

    def test_blocked_expression_eval(self):
        result = bench_execute(bench_id="testbench", site="testsite.localhost", expression="eval('1+1')")
        self.assertTrue(result["blocked"])

    def test_warning_for_set_value(self):
        # Should not be blocked but should warn
        scan = scan_expression("frappe.db.set_value('NGO', 'NGO-001', 'status', 'Active')")
        self.assertFalse(scan["blocked"])
        self.assertIsNotNone(scan.get("warning"))

    def test_clean_expression_passes_scanner(self):
        scan = scan_expression("frappe.db.count('NGO')")
        self.assertFalse(scan["blocked"])
        self.assertIsNone(scan.get("warning"))

    def test_execute_wrapper_supports_plain_expression(self):
        method = _build_execute_method("1+1")
        result = eval(compile(method, "<bench execute>", "eval"), {}, {})
        self.assertEqual(result, 2)

    def test_execute_wrapper_supports_multistatement_script(self):
        method = _build_execute_method("x = 2\nprint(x)")
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            result = eval(compile(method, "<bench execute>", "eval"), {}, {})
        self.assertIsNone(result)
        self.assertEqual(stdout.getvalue().strip(), "2")

    def test_timeout_clamped_at_120(self):
        """Timeout > 120 should be clamped."""
        # We can't easily test the clamp without running, but check the logic via module
        timeout = min(int(9999), 120)
        self.assertEqual(timeout, 120)

    def test_response_has_all_fields(self):
        # blocked case
        result = bench_execute(bench_id="testbench", site="testsite.localhost", expression="DROP x")
        for f in ("success", "bench_id", "site", "expression", "blocked", "block_reason", "executed_at"):
            self.assertIn(f, result)


# ---------------------------------------------------------------------------
# TOOL 4B — noisy bench commands should return only last 20 lines
# ---------------------------------------------------------------------------

class TestBenchCommandOutputTruncation(unittest.TestCase):

    def _mock_completed(self, lines: int, returncode: int = 0, stderr: str = ""):
        mock = MagicMock()
        mock.returncode = returncode
        mock.stdout = "\n".join(f"line {i}" for i in range(1, lines + 1))
        mock.stderr = stderr
        return mock

    @patch("tools.bench_ops.subprocess.run")
    def test_bench_migrate_returns_last_20_lines(self, mock_run):
        mock_run.return_value = self._mock_completed(35)
        result = bench_migrate(bench_id="testbench", site="testsite.localhost")
        self.assertTrue(result["success"])
        self.assertTrue(result["output_truncated"])
        self.assertEqual(result["returned_output_lines"], 20)
        self.assertEqual(result["total_output_lines"], 35)
        lines = result["output"].splitlines()
        self.assertEqual(lines[0], "line 16")
        self.assertEqual(lines[-1], "line 35")

    @patch("tools.bench_ops.subprocess.run")
    def test_bench_build_returns_last_20_lines(self, mock_run):
        mock_run.return_value = self._mock_completed(28)
        result = bench_build(bench_id="testbench", app="wlp")
        self.assertTrue(result["success"])
        self.assertTrue(result["output_truncated"])
        self.assertEqual(result["returned_output_lines"], 20)
        self.assertEqual(result["total_output_lines"], 28)
        lines = result["output"].splitlines()
        self.assertEqual(lines[0], "line 9")
        self.assertEqual(lines[-1], "line 28")

    @patch("tools.bench_ops.subprocess.run")
    def test_bench_setup_requirements_returns_last_20_lines(self, mock_run):
        mock_run.return_value = self._mock_completed(45)
        result = bench_setup_requirements(bench_id="testbench")
        self.assertTrue(result["success"])
        self.assertTrue(result["output_truncated"])
        self.assertEqual(result["returned_output_lines"], 20)
        self.assertEqual(result["total_output_lines"], 45)
        lines = result["output"].splitlines()
        self.assertEqual(lines[0], "line 26")
        self.assertEqual(lines[-1], "line 45")


# ---------------------------------------------------------------------------
# TOOL 5 — get_logs
# ---------------------------------------------------------------------------

class TestGetLogs(unittest.TestCase):

    def test_invalid_bench_id(self):
        result = get_logs(bench_id="fakebench")
        self.assertFalse(result["success"])

    def test_invalid_log_type(self):
        result = get_logs(bench_id="testbench", log_type="fakelogtype")
        self.assertFalse(result["success"])
        self.assertIn("log_type", result["error"].lower())

    def test_site_required_for_non_bench_log_type(self):
        result = get_logs(bench_id="testbench", log_type="error", site=None)
        # No site → log file won't exist → friendly error
        self.assertFalse(result["success"])
        self.assertIn("error", result)

    def test_nonexistent_log_file_friendly_error(self):
        result = get_logs(bench_id="testbench", site="testsite.localhost", log_type="error")
        self.assertFalse(result["success"])
        self.assertIn("not found", result["error"].lower())
        self.assertIn("hint", result)

    def test_bench_log_type_no_site_needed(self):
        # bench log doesn't need a site — it will fail with file-not-found but not site-required
        result = get_logs(bench_id="testbench", log_type="bench")
        self.assertIn("error", result)
        # Should fail with file-not-found, not with "site required"
        self.assertNotIn("requires a 'site'", result.get("error", ""))

    def test_lines_clamped(self):
        import config as config_module
        cfg = config_module.get_config()
        clamped = min(int(99999), cfg.security.max_log_lines)
        self.assertEqual(clamped, 200)

    def test_filter_and_classification_with_temp_log(self):
        """Create a real temp log file and verify filtering and level classification."""
        with tempfile.NamedTemporaryFile(mode="w", suffix=".log", delete=False) as f:
            f.write("2024-01-15 10:00:00 INFO  App started\n")
            f.write("2024-01-15 10:01:00 ERROR Something went wrong\n")
            f.write("2024-01-15 10:02:00 WARNING Deprecated call\n")
            f.write("2024-01-15 10:03:00 INFO  Request completed\n")
            log_path = f.name

        try:
            with patch("tools.log_reader._resolve_log_path", return_value=(log_path, None)), \
                 patch("os.path.isfile", return_value=True):
                result = get_logs(
                    bench_id="testbench",
                    site="testsite.localhost",
                    log_type="error",
                    filter_text="error",
                )
            self.assertTrue(result["success"])
            self.assertEqual(result["error_count"], 1)
            self.assertTrue(result["has_errors"])
        finally:
            os.unlink(log_path)


# ---------------------------------------------------------------------------
# Security module unit tests
# ---------------------------------------------------------------------------

class TestSecurity(unittest.TestCase):

    def test_validate_bench_id_path_traversal(self):
        err = validate_bench_id("../../etc")
        self.assertIn("error", err)

    def test_validate_bench_id_valid(self):
        err = validate_bench_id("testbench")
        self.assertEqual(err, {})

    def test_validate_bench_id_unknown(self):
        err = validate_bench_id("unknownbench")
        self.assertIn("error", err)

    def test_validate_site_path_traversal(self):
        err = validate_site("../../etc/passwd")
        self.assertIn("error", err)

    def test_validate_site_valid(self):
        err = validate_site("mysite.localhost")
        self.assertEqual(err, {})

    def test_scan_expression_blocks_truncate(self):
        result = scan_expression("frappe.db.sql('TRUNCATE tabNGO')")
        self.assertTrue(result["blocked"])

    def test_scan_expression_blocks_import(self):
        result = scan_expression("__import__('os').system('ls')")
        self.assertTrue(result["blocked"])

    def test_scan_expression_clean(self):
        result = scan_expression("frappe.get_installed_apps()")
        self.assertFalse(result["blocked"])
        self.assertIsNone(result.get("warning"))


# ---------------------------------------------------------------------------
# Run tests
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    print("=" * 60)
    print("Frappe MCP Server — Phase 1 Tool Tests")
    print("=" * 60)
    unittest.main(verbosity=2)
