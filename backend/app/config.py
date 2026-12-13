from __future__ import annotations

import getpass
import os
from pathlib import Path
from typing import List

from dotenv import dotenv_values, load_dotenv

APP_ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = APP_ROOT / ".env"
DATA_DIR = Path(os.getenv("DATA_DIR", str(APP_ROOT / "data"))).resolve()
DB_PATH = DATA_DIR / "agybot.db"
TMP_UPLOAD_DIR = Path(os.getenv("TMP_UPLOAD_DIR", str(DATA_DIR / "tmp_uploads"))).resolve()
RUNNER_LOGS_DIR = DATA_DIR / "runner_logs"
SUDO_BIN_DIR = DATA_DIR / "sudo_bin"
SUDO_VAULT_FILE = DATA_DIR / "sudo_vault.enc"
SUDO_VAULT_KEY_FILE = DATA_DIR / ".vault_key"

load_dotenv(ENV_FILE)

USER_HOME = Path(os.getenv("AGY_HOME", str(Path.home()))).expanduser().resolve()
LINUX_USER = os.getenv("AGY_USER") or getpass.getuser()
GEMINI_DIR = USER_HOME / ".gemini"
AGENTS_DIR = USER_HOME / ".agents"
AGY_CLI_DIR = GEMINI_DIR / "antigravity-cli"
BRAIN_DIR = AGY_CLI_DIR / "brain"

AGY_BIN = os.getenv("AGY_BIN", "/usr/local/bin/agy")
AGY_GODEBUG = os.getenv("AGY_GODEBUG", "netdns=cgo")
JWT_SECRET = os.getenv("JWT_SECRET", "")
JWT_EXPIRE_HOURS = int(os.getenv("JWT_EXPIRE_HOURS", "168"))
JWT_ISSUER = os.getenv("APP_DOMAIN", "agybot")
DEFAULT_WORKSPACE = os.getenv("DEFAULT_WORKSPACE", str(APP_ROOT))
PORT = int(os.getenv("PORT", "8190"))
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "95"))
TMP_UPLOAD_TTL_MINUTES = int(os.getenv("TMP_UPLOAD_TTL_MINUTES", "60"))

# Redis multi-chat synchronization & restart-proof runner settings
REDIS_URL = os.getenv("REDIS_URL", "redis://127.0.0.1:6379/11").strip()
MAX_CONCURRENT_RUNS = int(os.getenv("MAX_CONCURRENT_RUNS", "3"))
MIN_AVAILABLE_MB_FOR_PARALLEL = int(os.getenv("MIN_AVAILABLE_MB_FOR_PARALLEL", "1100"))


def get_cors_origins() -> List[str]:
    raw = os.getenv("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173")
    return [x.strip() for x in raw.split(",") if x.strip()]


def get_admin_password() -> str:
    """Reads ADMIN_PASSWORD from .env dynamically so edits take effect immediately."""
    if ENV_FILE.exists():
        vals = dotenv_values(ENV_FILE)
        pw = vals.get("ADMIN_PASSWORD")
        if pw:
            return str(pw)
    return os.getenv("ADMIN_PASSWORD", "")


def get_jwt_secret() -> str:
    if JWT_SECRET:
        return JWT_SECRET
    if ENV_FILE.exists():
        vals = dotenv_values(ENV_FILE)
        sec = vals.get("JWT_SECRET")
        if sec:
            return str(sec)
    raise RuntimeError("JWT_SECRET is not configured in .env")


def get_configured_workspaces() -> List[str]:
    raw = os.getenv("ALLOWED_WORKSPACES", "").strip()
    out: List[str] = []
    for item in raw.split(","):
        p = item.strip()
        if not p:
            continue
        rp = Path(p).expanduser().resolve()
        if rp.exists() and rp.is_dir():
            s = str(rp)
            if s not in out:
                out.append(s)
    return out


def validate_workspace(path_str: str) -> str:
    """Ensures workspace is an existing directory inside USER_HOME."""
    raw = (path_str or "").strip() or DEFAULT_WORKSPACE
    target = Path(raw).expanduser().resolve()
    try:
        target.relative_to(USER_HOME)
    except ValueError as exc:
        raise ValueError(f"Workspace must be inside {USER_HOME}") from exc
    if not target.exists() or not target.is_dir():
        raise ValueError(f"Workspace directory not found: {target}")
    return str(target)
