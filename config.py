"""
config.py — Configuration loader, validator, and singleton for Frappe MCP Server.
Reads config.json on startup and exposes typed accessors.
"""

import json
import os
import sys
from dataclasses import dataclass, field
from typing import Optional

CONFIG_PATH = os.path.join(os.path.dirname(__file__), "config.json")


@dataclass
class BenchConfig:
    id: str
    label: str
    path: str
    bench_cmd: str
    node_version: Optional[str] = None  # e.g. "24" or "18.18.2" — set if bench needs a specific Node via nvm

    def validate(self):
        if not self.id or not self.id.strip():
            raise ValueError("Bench 'id' cannot be empty.")
        if not os.path.isdir(self.path):
            raise ValueError(
                f"Bench path '{self.path}' for bench '{self.id}' does not exist. "
                "Check config.json → benches[].path"
            )


@dataclass
class SiteCredentials:
    api_key: str
    api_secret: str
    port: int
    admin_user: str = "Administrator"
    admin_password: str = ""  # Fill in config.json for browser auto-login


@dataclass
class SecurityConfig:
    blocked_commands: list = field(default_factory=list)
    blocked_expressions: list = field(default_factory=list)
    warn_before_execute: list = field(default_factory=list)
    max_log_lines: int = 200
    rate_limit_per_minute: int = 30


@dataclass
class ServerConfig:
    port: int = 8000
    host: str = "0.0.0.0"
    log_file: str = "mcp_audit.log"


@dataclass
class EmailOTPConfig:
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    sender_email: str = ""
    sender_password: str = ""
    receiver_email: str = ""


class Config:
    """Singleton configuration object loaded from config.json."""

    _instance: Optional["Config"] = None

    def __init__(self, data: dict):
        # Benches
        raw_benches = data.get("benches", [])
        if not raw_benches:
            raise ValueError(
                "config.json → 'benches' list is empty. "
                "Add at least one bench entry with id, label, path, bench_cmd."
            )
        self.benches: dict[str, BenchConfig] = {}
        for b in raw_benches:
            for req in ("id", "label", "path", "bench_cmd"):
                if req not in b:
                    raise ValueError(
                        f"config.json → benches entry missing required field '{req}': {b}"
                    )
            bc = BenchConfig(**{k: b[k] for k in ("id", "label", "path", "bench_cmd")})
            bc.node_version = b.get("node_version")  # optional
            bc.validate()
            self.benches[bc.id] = bc

        # Site credentials
        raw_creds = data.get("site_credentials", {})
        self.site_credentials: dict[str, SiteCredentials] = {}
        for site, creds in raw_creds.items():
            self.site_credentials[site] = SiteCredentials(
                api_key=creds.get("api_key", ""),
                api_secret=creds.get("api_secret", ""),
                port=int(creds.get("port", 8000)),
                admin_user=creds.get("admin_user", "Administrator"),
                admin_password=creds.get("admin_password", ""),
            )

        # Security
        sec = data.get("security", {})
        self.security = SecurityConfig(
            blocked_commands=sec.get("blocked_commands", ["drop-site", "drop-database", "destroy", "drop"]),
            blocked_expressions=sec.get(
                "blocked_expressions",
                ["DROP", "TRUNCATE", "os.system", "subprocess", "__import__", "open(", "shutil.rmtree", "rm -"],
            ),
            warn_before_execute=sec.get(
                "warn_before_execute",
                ["frappe.db.set_value", "frappe.delete_doc", "frappe.submit"],
            ),
            max_log_lines=sec.get("max_log_lines", 200),
            rate_limit_per_minute=sec.get("rate_limit_per_minute", 30),
        )

        # Server
        srv = data.get("server", {})
        self.server = ServerConfig(
            port=int(srv.get("port", 8000)),
            host=srv.get("host", "0.0.0.0"),
            log_file=srv.get("log_file", "mcp_audit.log"),
        )

        # Email OTP
        em = data.get("email_otp", {})
        self.email_otp = EmailOTPConfig(
            smtp_host=em.get("smtp_host", "smtp.gmail.com"),
            smtp_port=int(em.get("smtp_port", 587)),
            sender_email=em.get("sender_email", ""),
            sender_password=em.get("sender_password", ""),
            receiver_email=em.get("receiver_email", ""),
        )

    def get_bench(self, bench_id: str) -> BenchConfig:
        """Return BenchConfig for a given bench_id, or raise a clean error."""
        if bench_id not in self.benches:
            valid = ", ".join(self.benches.keys())
            raise ValueError(
                f"Unknown bench_id '{bench_id}'. "
                f"Valid bench IDs in config.json: [{valid}]"
            )
        return self.benches[bench_id]

    def get_site_credentials(self, site: str) -> Optional[SiteCredentials]:
        return self.site_credentials.get(site)

    def bench_ids(self) -> list[str]:
        return list(self.benches.keys())

    def summary(self) -> dict:
        """Return a safe summary (no secrets) for the get_config_overview tool."""
        result = {"benches": [], "server": {"port": self.server.port, "host": self.server.host}}
        for bid, bc in self.benches.items():
            result["benches"].append(
                {
                    "id": bid,
                    "label": bc.label,
                    "path": bc.path,
                    "bench_cmd": bc.bench_cmd,
                    "sites_with_credentials": [
                        s for s in self.site_credentials
                    ],
                }
            )
        return result


def load_config(path: str = CONFIG_PATH) -> Config:
    """Load and validate config.json; print actionable errors and exit on failure."""
    if not os.path.exists(path):
        print(
            f"\n❌  config.json not found at: {path}\n"
            "   Run:  cp config.example.json config.json\n"
            "   Then fill in your bench paths and site credentials.\n",
            file=sys.stderr,
        )
        sys.exit(1)

    try:
        with open(path, "r") as f:
            data = json.load(f)
    except json.JSONDecodeError as e:
        print(f"\n❌  config.json is not valid JSON: {e}\n", file=sys.stderr)
        sys.exit(1)

    try:
        cfg = Config(data)
    except ValueError as e:
        print(f"\n❌  config.json validation error:\n   {e}\n", file=sys.stderr)
        sys.exit(1)

    return cfg


# Module-level singleton — loaded once on import
_config: Optional[Config] = None


def get_config() -> Config:
    global _config
    if _config is None:
        _config = load_config()
    return _config
