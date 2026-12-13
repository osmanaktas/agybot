from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import (
    AGENTS_DIR,
    AGY_CLI_DIR,
    BRAIN_DIR,
    DEFAULT_WORKSPACE,
    GEMINI_DIR,
    LINUX_USER,
    USER_HOME,
    get_configured_workspaces,
    validate_workspace,
)

_SENSITIVE_ENV_RE = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|PASS|AUTH|CREDENTIAL)", re.I)


def _mtime_iso(p: Path) -> Optional[str]:
    try:
        return datetime.fromtimestamp(p.stat().st_mtime, tz=timezone.utc).isoformat()
    except OSError:
        return None


def _parse_skill_frontmatter(text: str, fallback_name: str) -> Dict[str, str]:
    name = fallback_name
    desc = ""
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            fm = parts[1]
            m_name = re.search(r"^name:\s*(.+)$", fm, flags=re.M)
            m_desc = re.search(r"^description:\s*(.+)$", fm, flags=re.M)
            if m_name:
                name = m_name.group(1).strip().strip("'\"")
            if m_desc:
                desc = m_desc.group(1).strip().strip("'\"")
    if not desc:
        for line in text.splitlines():
            s = line.strip()
            if s and not s.startswith("#") and not s.startswith("---"):
                desc = s[:220]
                break
    return {"name": name, "description": desc}


def _skill_id(path: Path) -> str:
    return hashlib.sha256(str(path.resolve()).encode("utf-8")).hexdigest()[:16]


def list_skills(workspace: Optional[str] = None) -> List[Dict[str, Any]]:
    ws = validate_workspace(workspace or DEFAULT_WORKSPACE)
    ws_path = Path(ws)

    roots = [
        (GEMINI_DIR / "config" / "skills", "user-gemini"),
        (AGENTS_DIR / "skills", "user-agents"),
        (AGY_CLI_DIR / "builtin" / "skills", "builtin"),
        (ws_path / ".agents" / "skills", "workspace"),
        (ws_path / ".gemini" / "skills", "workspace"),
    ]
    plugins_dir = GEMINI_DIR / "config" / "plugins"
    if plugins_dir.exists():
        for plugin_dir in sorted(plugins_dir.iterdir()):
            if plugin_dir.is_dir():
                roots.append((plugin_dir / "skills", f"plugin:{plugin_dir.name}"))

    seen: set[str] = set()
    skills: List[Dict[str, Any]] = []

    for base, source in roots:
        if not base.exists() or not base.is_dir():
            continue
        for skill_file in sorted(base.glob("*/SKILL.md")):
            resolved = str(skill_file.resolve())
            if resolved in seen:
                continue
            seen.add(resolved)
            try:
                raw = skill_file.read_text(encoding="utf-8", errors="replace")
                st = skill_file.stat()
            except OSError:
                continue
            meta = _parse_skill_frontmatter(raw, skill_file.parent.name)
            skills.append(
                {
                    "id": _skill_id(skill_file),
                    "name": meta["name"],
                    "folder": skill_file.parent.name,
                    "description": meta["description"],
                    "source": source,
                    "path": resolved,
                    "size_bytes": st.st_size,
                    "updated_at": _mtime_iso(skill_file),
                }
            )

    skills.sort(key=lambda s: (s["source"], s["name"].lower()))
    return skills


def read_skill_by_id(skill_id: str, workspace: Optional[str] = None) -> Optional[Dict[str, Any]]:
    for s in list_skills(workspace):
        if s["id"] == skill_id:
            p = Path(s["path"])
            content = p.read_text(encoding="utf-8", errors="replace")
            return {**s, "content": content[:120_000]}
    return None


def list_instructions_and_rules(workspace: Optional[str] = None) -> List[Dict[str, Any]]:
    ws = Path(validate_workspace(workspace or DEFAULT_WORKSPACE))
    candidates: List[tuple[Path, str, str]] = [
        (GEMINI_DIR / "GEMINI.md", "global", "GEMINI.md"),
        (USER_HOME / "AGENTS.md", "global", "~/AGENTS.md"),
        (ws / "AGENTS.md", "workspace", f"{ws.name}/AGENTS.md"),
        (ws / "MEMORY.md", "workspace", f"{ws.name}/MEMORY.md"),
    ]
    for rules_base, src in [
        (AGENTS_DIR / "rules", "user-rules"),
        (ws / ".agents" / "rules", "workspace-rules"),
    ]:
        if rules_base.exists() and rules_base.is_dir():
            for md in sorted(rules_base.glob("*.md")):
                candidates.append((md, src, md.name))

    plugins_dir = GEMINI_DIR / "config" / "plugins"
    if plugins_dir.exists():
        for plugin_dir in sorted(plugins_dir.iterdir()):
            rdir = plugin_dir / "rules"
            if rdir.exists() and rdir.is_dir():
                for md in sorted(rdir.glob("*.md")):
                    candidates.append((md, f"plugin:{plugin_dir.name}", f"{plugin_dir.name}/{md.name}"))

    seen: set[str] = set()
    items: List[Dict[str, Any]] = []
    for p, source, label in candidates:
        if not p.exists() or not p.is_file():
            continue
        rp = str(p.resolve())
        if rp in seen:
            continue
        seen.add(rp)
        try:
            content = p.read_text(encoding="utf-8", errors="replace")
            st = p.stat()
        except OSError:
            continue
        items.append(
            {
                "id": _skill_id(p),
                "label": label,
                "source": source,
                "path": rp,
                "size_bytes": st.st_size,
                "updated_at": _mtime_iso(p),
                "content": content[:64_000],
            }
        )
    return items


def _mask_env(env_dict: Any) -> Dict[str, str]:
    if not isinstance(env_dict, dict):
        return {}
    out: Dict[str, str] = {}
    for k, v in env_dict.items():
        if _SENSITIVE_ENV_RE.search(str(k)):
            out[str(k)] = "***masked***"
        else:
            out[str(k)] = str(v)
    return out


def get_mcp_and_plugins() -> Dict[str, Any]:
    mcp_servers: List[Dict[str, Any]] = []
    seen_names: set[str] = set()

    def _load_mcp_file(path: Path, source: str) -> None:
        if not path.exists():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            return
        servers = data.get("mcpServers") if isinstance(data, dict) else None
        if not isinstance(servers, dict):
            return
        for name, cfg in servers.items():
            if not isinstance(cfg, dict):
                continue
            key = f"{source}:{name}"
            if key in seen_names:
                continue
            seen_names.add(key)
            mcp_servers.append(
                {
                    "name": name,
                    "source": source,
                    "transport": "http" if cfg.get("serverUrl") or cfg.get("url") else "stdio",
                    "server_url": cfg.get("serverUrl") or cfg.get("url"),
                    "command": cfg.get("command"),
                    "args": cfg.get("args") or [],
                    "env": _mask_env(cfg.get("env")),
                }
            )

    _load_mcp_file(GEMINI_DIR / "config" / "mcp_config.json", "user-config")
    plugins_dir = GEMINI_DIR / "config" / "plugins"
    if plugins_dir.exists():
        for plugin_dir in sorted(plugins_dir.iterdir()):
            if plugin_dir.is_dir():
                _load_mcp_file(plugin_dir / "mcp_config.json", f"plugin:{plugin_dir.name}")

    plugins: List[Dict[str, Any]] = []
    cfg_path = GEMINI_DIR / "config" / "config.json"
    if cfg_path.exists():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8", errors="replace"))
            for pname, pval in (cfg.get("plugins") or {}).items():
                info = pval.get("installedFrom") if isinstance(pval, dict) else {}
                plugins.append(
                    {
                        "name": pname,
                        "id": (info or {}).get("id") or pname,
                        "version": (info or {}).get("version") or "unknown",
                        "marketplace": (info or {}).get("marketplace") or "",
                        "enabled": pval.get("enabled", True) if isinstance(pval, dict) else True,
                    }
                )
        except Exception:
            pass

    cached_mcp_tools: Dict[str, List[str]] = {}
    mcp_cache_dir = AGY_CLI_DIR / "mcp"
    if mcp_cache_dir.exists():
        for d in sorted(mcp_cache_dir.iterdir()):
            if d.is_dir():
                cached_mcp_tools[d.name] = sorted(
                    f.stem for f in d.glob("*.json") if f.is_file()
                )

    return {
        "mcp_servers": mcp_servers,
        "plugins": plugins,
        "cached_mcp_tools": cached_mcp_tools,
    }


def get_agy_settings_and_auth() -> Dict[str, Any]:
    settings_path = AGY_CLI_DIR / "settings.json"
    settings_data: Dict[str, Any] = {}
    if settings_path.exists():
        try:
            settings_data = json.loads(settings_path.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            settings_data = {}

    perms = settings_data.get("permissions") or {}
    allow_rules = perms.get("allow") if isinstance(perms, dict) else []
    deny_rules = perms.get("deny") if isinstance(perms, dict) else []
    trusted_workspaces = settings_data.get("trustedWorkspaces") or []

    oauth_file = AGY_CLI_DIR / "antigravity-oauth-token"
    oauth_info = {
        "authenticated": oauth_file.exists() and oauth_file.stat().st_size > 0,
        "updated_at": _mtime_iso(oauth_file) if oauth_file.exists() else None,
        "token_file_exists": oauth_file.exists(),
    }

    return {
        "active_model": settings_data.get("model") or "Gemini 4 Hydrogen (Medium)",
        "allow_non_workspace_access": bool(settings_data.get("allowNonWorkspaceAccess", False)),
        "trusted_workspaces": trusted_workspaces,
        "trusted_workspaces_count": len(trusted_workspaces),
        "allow_rules": allow_rules if isinstance(allow_rules, list) else [],
        "allow_rules_count": len(allow_rules) if isinstance(allow_rules, list) else 0,
        "deny_rules": deny_rules if isinstance(deny_rules, list) else [],
        "oauth": oauth_info,
        "gemini_dir": str(GEMINI_DIR),
        "agy_cli_dir": str(AGY_CLI_DIR),
        "linux_user": LINUX_USER,
    }


def get_system_metrics() -> Dict[str, Any]:
    mem: Dict[str, int] = {}
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            parts = line.split()
            if len(parts) >= 2:
                mem[parts[0].rstrip(":")] = int(parts[1])
    except Exception:
        pass
    total_mb = round(mem.get("MemTotal", 0) / 1024)
    avail_mb = round(mem.get("MemAvailable", 0) / 1024)
    used_mb = max(0, total_mb - avail_mb)

    load1, load5, load15 = (0.0, 0.0, 0.0)
    try:
        load1, load5, load15 = [round(x, 2) for x in os.getloadavg()]
    except Exception:
        pass

    psi_mem_avg10 = 0.0
    try:
        psi = Path("/proc/pressure/memory").read_text()
        m = re.search(r"some\s+avg10=([0-9.]+)", psi)
        if m:
            psi_mem_avg10 = float(m.group(1))
    except Exception:
        pass

    agy_procs: List[Dict[str, Any]] = []
    try:
        out = subprocess.check_output(["ps", "-eo", "pid,etimes,rss,args"], text=True, timeout=3)
        for line in out.splitlines()[1:]:
            if "/agy " in line or line.strip().endswith("/agy") or " agy " in line:
                if "agybot" in line or "granian" in line:
                    continue
                parts = line.strip().split(None, 3)
                if len(parts) >= 4:
                    agy_procs.append(
                        {
                            "pid": int(parts[0]),
                            "elapsed_sec": int(parts[1]),
                            "rss_mb": round(int(parts[2]) / 1024, 1),
                            "cmd": parts[3][:140],
                        }
                    )
    except Exception:
        pass

    return {
        "ram_total_mb": total_mb,
        "ram_used_mb": used_mb,
        "ram_available_mb": avail_mb,
        "ram_used_pct": round((used_mb / total_mb) * 100, 1) if total_mb else 0.0,
        "load_avg": [load1, load5, load15],
        "psi_mem_avg10": psi_mem_avg10,
        "agy_process_count": len(agy_procs),
        "agy_processes": agy_procs,
    }


def list_workspaces() -> List[Dict[str, Any]]:
    """Lists project folders under USER_HOME that contain AGENTS.md (plus any explicit ALLOWED_WORKSPACES)."""
    configured = get_configured_workspaces()
    discovered: List[str] = []
    try:
        for entry in sorted(USER_HOME.iterdir()):
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            if not (entry / "AGENTS.md").is_file():
                continue
            s = str(entry.resolve())
            if s not in configured:
                discovered.append(s)
    except OSError:
        pass

    all_paths = configured + discovered
    if not all_paths:
        default_p = Path(DEFAULT_WORKSPACE).resolve()
        if default_p.exists() and default_p.is_dir():
            all_paths = [str(default_p)]

    result: List[Dict[str, Any]] = []
    for p_str in all_paths:
        p = Path(p_str)
        result.append(
            {
                "path": p_str,
                "name": p.name if p != USER_HOME else "~ (home)",
                "has_agents_md": (p / "AGENTS.md").is_file(),
                "has_git": (p / ".git").exists(),
                "is_default": p_str == str(Path(DEFAULT_WORKSPACE).resolve()),
            }
        )
    return result


def list_brain_files(agy_conversation_id: Optional[str]) -> List[Dict[str, Any]]:
    if not agy_conversation_id or not re.fullmatch(r"[A-Za-z0-9._-]{4,80}", agy_conversation_id):
        return []
    bdir = (BRAIN_DIR / agy_conversation_id).resolve()
    try:
        bdir.relative_to(BRAIN_DIR.resolve())
    except ValueError:
        return []
    if not bdir.exists() or not bdir.is_dir():
        return []
    files: List[Dict[str, Any]] = []
    for p in sorted(bdir.iterdir()):
        if p.name.startswith(".") or not p.is_file():
            continue
        try:
            st = p.stat()
            files.append(
                {
                    "name": p.name,
                    "size_bytes": st.st_size,
                    "updated_at": _mtime_iso(p),
                }
            )
        except OSError:
            continue
    return files
