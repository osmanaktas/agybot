"""
Encrypted Sudo Password Vault & Transparent Root-Verified SUDO_ASKPASS Pipeline.

Security properties:
- Stored encrypted at rest using AES-256-GCM in `data/sudo_vault.enc` (mode 0600).
- Encryption key derived via HKDF-SHA256 from `JWT_SECRET` + 32-byte random salt (`data/.vault_key`, mode 0600).
- Password is NEVER written to `.env`, SQLite, Redis, logs, or AGY subprocess environment variables.
- Write-only API: stored password is NEVER returned to the browser or any API response.
- The `askpass` helper refuses to emit the password unless its direct parent process is
  UID 0 (`root`) `sudo` / `sudo-rs` with non-TTY stdout.
- Transparent `sudo` wrapper in `data/sudo_bin/sudo` (prepended to AGY's PATH) injects `-A`
  only when the vault is configured and caller flags allow askpass (preserving `-S`, `-n`,
  `-h`, `-V`, `-K`, standalone `-k`, and stopping option parsing at the target command).
"""
from __future__ import annotations

import base64
import json
import os
import secrets
import shlex
import shutil
import stat
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from .config import (
    APP_ROOT,
    DATA_DIR,
    LINUX_USER,
    SUDO_BIN_DIR,
    SUDO_VAULT_FILE,
    SUDO_VAULT_KEY_FILE,
    USER_HOME,
    get_jwt_secret,
)

REAL_SUDO = shutil.which("sudo", path="/usr/bin:/bin:/usr/local/bin") or "/usr/bin/sudo"
ASKPASS_SCRIPT = SUDO_BIN_DIR / "askpass"
SUDO_WRAPPER_SCRIPT = SUDO_BIN_DIR / "sudo"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _aad() -> bytes:
    return f"agybot:sudo-vault:v1:{LINUX_USER}".encode("utf-8")


def _write_private_file(path: Path, data: bytes, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.tmp.{os.getpid()}.{secrets.token_hex(6)}"
    fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        try:
            os.write(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
        os.chmod(path, mode)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass
        raise


def _derive_aes_key(create_salt: bool = False) -> bytes:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if SUDO_VAULT_KEY_FILE.is_file():
        salt = SUDO_VAULT_KEY_FILE.read_bytes()
        if len(salt) < 16:
            raise RuntimeError("Vault key file is invalid.")
    elif create_salt:
        salt = os.urandom(32)
        _write_private_file(SUDO_VAULT_KEY_FILE, salt, 0o600)
    else:
        raise FileNotFoundError("Vault key file not found.")

    secret = get_jwt_secret().encode("utf-8")
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        info=b"agybot-sudo-vault-v1",
    )
    return hkdf.derive(secret)


def has_sudo_password() -> bool:
    return SUDO_VAULT_FILE.is_file() and SUDO_VAULT_KEY_FILE.is_file()


def _read_envelope() -> Optional[Dict[str, Any]]:
    if not SUDO_VAULT_FILE.is_file():
        return None
    try:
        return json.loads(SUDO_VAULT_FILE.read_text(encoding="utf-8"))
    except Exception:
        return None


def decrypt_password() -> Optional[str]:
    env = _read_envelope()
    if not env:
        return None
    try:
        key = _derive_aes_key(create_salt=False)
        nonce = base64.b64decode(env["nonce"])
        ct = base64.b64decode(env["ct"])
        pt = AESGCM(key).decrypt(nonce, ct, _aad())
        payload = json.loads(pt.decode("utf-8"))
        pw = payload.get("password")
        if isinstance(pw, str) and pw:
            return pw
        return None
    except Exception:
        return None


def get_status() -> Dict[str, Any]:
    exists = SUDO_VAULT_FILE.is_file()
    env = _read_envelope() if exists else None
    decryptable = False
    if exists and env is not None:
        decryptable = decrypt_password() is not None
    return {
        "configured": bool(exists and decryptable),
        "decryptable": decryptable,
        "corrupted": bool(exists and not decryptable),
        "linux_user": LINUX_USER,
        "updated_at": env.get("updated_at") if isinstance(env, dict) else None,
        "algorithm": "AES-256-GCM",
        "sudo_available": Path(REAL_SUDO).exists(),
    }


def _resolve_backend_python() -> str:
    venv_py = APP_ROOT / "backend" / ".venv" / "bin" / "python"
    if venv_py.is_file() and os.access(venv_py, os.X_OK):
        return str(venv_py)
    return sys.executable


def ensure_sudo_helpers() -> Tuple[Path, Path]:
    """Creates/updates the 0700 sudo wrapper and askpass helper in data/sudo_bin/."""
    SUDO_BIN_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(SUDO_BIN_DIR, 0o700)

    backend_dir = str(APP_ROOT / "backend")
    py_bin = _resolve_backend_python()

    askpass_content = (
        "#!/bin/sh\n"
        f"PYTHONPATH={shlex.quote(backend_dir)} "
        f"exec {shlex.quote(py_bin)} -m app.sudo_vault askpass\n"
    ).encode("utf-8")

    wrapper_content = f"""#!/usr/bin/env bash
REAL_SUDO={shlex.quote(REAL_SUDO)}
ASKPASS_BIN={shlex.quote(str(ASKPASS_SCRIPT))}
VAULT_FILE={shlex.quote(str(SUDO_VAULT_FILE))}

if [ ! -f "$VAULT_FILE" ] || [ ! -x "$ASKPASS_BIN" ]; then
  exec "$REAL_SUDO" "$@"
fi

if [ -z "${{SUDO_ASKPASS:-}}" ]; then
  export SUDO_ASKPASS="$ASKPASS_BIN"
fi

if [ "$#" -eq 0 ]; then
  exec "$REAL_SUDO"
fi

use_askpass=1
has_action=0
has_k=0
skip_next=0

for arg in "$@"; do
  if [ "$skip_next" -eq 1 ]; then
    skip_next=0
    continue
  fi
  case "$arg" in
    --)
      has_action=1
      break
      ;;
    -D|-g|-p|-U|-u|--chdir|--group|--prompt|--other-user|--user)
      skip_next=1
      ;;
    --chdir=*|--group=*|--prompt=*|--other-user=*|--user=*|--preserve-env=*)
      ;;
    -A|--askpass|-S|--stdin|-n|--non-interactive|-h|--help|-V|--version|-K|--remove-timestamp)
      use_askpass=0
      break
      ;;
    -k|--reset-timestamp)
      has_k=1
      ;;
    -v|--validate|-l|--list|-i|--login|-s|--shell|-e|--edit)
      has_action=1
      ;;
    -*)
      flags="${{arg#-}}"
      while [ -n "$flags" ]; do
        ch="${{flags%"${{flags#?}}"}}"
        flags="${{flags#?}}"
        case "$ch" in
          A|S|n|h|V|K)
            use_askpass=0
            break 2
            ;;
          k)
            has_k=1
            ;;
          v|l|i|s|e)
            has_action=1
            ;;
          D|g|p|U|u)
            break
            ;;
        esac
      done
      ;;
    *)
      has_action=1
      break
      ;;
  esac
done

if [ "$has_k" -eq 1 ] && [ "$has_action" -eq 0 ]; then
  use_askpass=0
fi

if [ "$use_askpass" -eq 1 ]; then
  exec "$REAL_SUDO" -A "$@"
else
  exec "$REAL_SUDO" "$@"
fi
""".encode("utf-8")

    for target_path, content in ((ASKPASS_SCRIPT, askpass_content), (SUDO_WRAPPER_SCRIPT, wrapper_content)):
        needs_write = True
        if target_path.is_file():
            try:
                cur_mode = stat.S_IMODE(target_path.stat().st_mode)
                if cur_mode == 0o700 and target_path.read_bytes() == content:
                    needs_write = False
            except Exception:
                needs_write = True
        if needs_write:
            _write_private_file(target_path, content, 0o700)

    return SUDO_WRAPPER_SCRIPT, ASKPASS_SCRIPT


def verify_password_with_sudo(password: str, timeout: float = 10.0) -> Tuple[bool, str]:
    """Verifies candidate password directly against `/usr/bin/sudo -k -S -v` via memory stdin pipe."""
    if not Path(REAL_SUDO).exists():
        return False, "sudo binary not found on server"
    clean_env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(USER_HOME),
        "USER": LINUX_USER,
        "LC_ALL": "C",
    }
    try:
        proc = subprocess.run(
            [REAL_SUDO, "-k", "-S", "-p", "", "-v"],
            input=f"{password}\n",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=clean_env,
            start_new_session=True,
            timeout=timeout,
        )
        if proc.returncode == 0:
            return True, "ok"
        return False, "authentication_failed"
    except subprocess.TimeoutExpired:
        return False, "timeout"
    except Exception as exc:
        return False, f"error:{type(exc).__name__}"


def save_sudo_password(password: str, verify: bool = True) -> Dict[str, Any]:
    if not isinstance(password, str) or not password:
        raise ValueError("Sudo password cannot be empty.")
    if len(password) > 512:
        raise ValueError("Sudo password is too long.")
    if any(ch in password for ch in ("\x00", "\n", "\r")):
        raise ValueError("Sudo password contains invalid control characters.")

    if verify:
        ok, reason = verify_password_with_sudo(password)
        if not ok:
            raise ValueError(reason)

    now = _now_iso()
    key = _derive_aes_key(create_salt=True)
    nonce = os.urandom(12)
    plaintext = json.dumps({"password": password, "updated_at": now}).encode("utf-8")
    ct = AESGCM(key).encrypt(nonce, plaintext, _aad())

    envelope = {
        "v": 1,
        "alg": "AES-256-GCM",
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "ct": base64.b64encode(ct).decode("ascii"),
        "linux_user": LINUX_USER,
        "updated_at": now,
    }
    _write_private_file(
        SUDO_VAULT_FILE,
        (json.dumps(envelope, indent=2) + "\n").encode("utf-8"),
        0o600,
    )
    ensure_sudo_helpers()
    status = get_status()
    status["verified"] = verify
    return status


def test_stored_password(timeout: float = 10.0) -> Tuple[bool, str]:
    """Tests the full transparent sudo wrapper + root-verified askpass pipeline end-to-end."""
    if not has_sudo_password():
        return False, "not_configured"
    if decrypt_password() is None:
        return False, "decrypt_failed"
    ensure_sudo_helpers()
    test_env = {
        "PATH": f"{SUDO_BIN_DIR}:/usr/bin:/bin",
        "HOME": str(USER_HOME),
        "USER": LINUX_USER,
        "LC_ALL": "C",
    }
    try:
        proc = subprocess.run(
            [str(SUDO_WRAPPER_SCRIPT), "-k", "-v"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=test_env,
            start_new_session=True,
            timeout=timeout,
        )
        if proc.returncode == 0:
            return True, "ok"
        return False, "authentication_failed"
    except subprocess.TimeoutExpired:
        return False, "timeout"
    except Exception as exc:
        return False, f"error:{type(exc).__name__}"


def delete_sudo_password() -> Dict[str, Any]:
    if SUDO_VAULT_FILE.is_file():
        try:
            size = SUDO_VAULT_FILE.stat().st_size
            with open(SUDO_VAULT_FILE, "r+b") as fh:
                fh.write(b"\x00" * max(size, 64))
                fh.flush()
                os.fsync(fh.fileno())
        except Exception:
            pass
        SUDO_VAULT_FILE.unlink(missing_ok=True)
    try:
        subprocess.run(
            [REAL_SUDO, "-K"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3,
        )
    except Exception:
        pass
    return get_status()


def _is_invoked_by_root_sudo() -> bool:
    """Allows askpass output ONLY when directly invoked by setuid-root sudo on a non-TTY pipe."""
    try:
        if sys.stdout.isatty():
            return False
        ppid = os.getppid()
        if ppid <= 1:
            return False
        proc_dir = Path(f"/proc/{ppid}")
        st = os.stat(proc_dir)
        if st.st_uid != 0:
            return False
        comm = (proc_dir / "comm").read_text(encoding="utf-8", errors="ignore").strip()
        return comm in ("sudo", "sudo-rs")
    except Exception:
        return False


def _run_askpass_cli() -> int:
    if not _is_invoked_by_root_sudo():
        sys.stderr.write("agybot-askpass: denied (caller must be sudo)\n")
        return 1
    pw = decrypt_password()
    if not pw:
        return 1
    sys.stdout.write(pw + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "askpass":
        raise SystemExit(_run_askpass_cli())
    raise SystemExit(2)
