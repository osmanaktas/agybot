"""
Detached Restart-Proof AGY Runner Process.

Spawned by agy_worker.py with `start_new_session=True` so that:
- Browser disconnect / phone screen lock NEVER interrupts execution
- Backend (Granian) restarts (`./restart.sh`) NEVER kill running AGY chats
  (paired with `KillMode=process` in systemd)
- Live state snapshots & streaming events sync in real time via Redis Hash + Pub/Sub
- Final messages persist directly to SQLite WAL and temp uploads auto-delete in `finally`
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import signal
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from . import db, redis_bus, sudo_vault, uploads
from .config import (
    AGY_BIN,
    AGY_GODEBUG,
    BRAIN_DIR,
    LINUX_USER,
    MAX_CONCURRENT_RUNS,
    MIN_AVAILABLE_MB_FOR_PARALLEL,
    SUDO_BIN_DIR,
    TMP_UPLOAD_DIR,
    USER_HOME,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [agy-runner] %(message)s")
logger = logging.getLogger("agybot.runner")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _resolve_agy_bin() -> str:
    if AGY_BIN and os.path.exists(AGY_BIN) and os.access(AGY_BIN, os.X_OK):
        return AGY_BIN
    found = shutil.which("agy")
    if found:
        return found
    for cand in ("/usr/local/bin/agy", str(USER_HOME / ".local/bin/agy")):
        if os.path.exists(cand) and os.access(cand, os.X_OK):
            return cand
    return AGY_BIN or "/usr/local/bin/agy"


def _build_env(cwd: str) -> Dict[str, str]:
    env = os.environ.copy()
    home = str(USER_HOME)
    try:
        sudo_vault.ensure_sudo_helpers()
    except Exception:
        pass
    extra_paths = [
        str(SUDO_BIN_DIR),
        f"{home}/.local/bin",
        f"{home}/.gemini/antigravity-cli/bin",
        "/usr/local/bin",
        "/usr/bin",
        "/bin",
    ]
    existing_parts = [p for p in env.get("PATH", "").split(":") if p]
    merged_paths: List[str] = []
    for p in extra_paths + existing_parts:
        if p not in merged_paths:
            merged_paths.append(p)
    env["PATH"] = ":".join(merged_paths)
    env["HOME"] = home
    env["USER"] = LINUX_USER
    env["WORKSPACE_DIR"] = cwd
    env["PYTHONUNBUFFERED"] = "1"
    env["AGYBOT_MANAGED"] = "1"
    if sudo_vault.has_sudo_password():
        env["SUDO_ASKPASS"] = str(sudo_vault.ASKPASS_SCRIPT)
    else:
        env.pop("SUDO_ASKPASS", None)
    if AGY_GODEBUG:
        env["GODEBUG"] = AGY_GODEBUG
    return env


def _available_ram_mb() -> int:
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
    except Exception:
        pass
    return 4096


def _extract_thinking_topics(text: str) -> List[str]:
    if not text:
        return []
    topics: List[str] = []
    for m in re.finditer(r"(?:^|\n)\s*(?:\*\*([^\n*]{4,100})\*\*|#{1,3}\s+([^\n]{4,100}))", text):
        heading = (m.group(1) or m.group(2) or "").strip().rstrip(":.")
        if heading and heading not in topics:
            topics.append(heading)
    if not topics:
        for para in re.split(r"\n{2,}", text.strip()):
            first_line = para.strip().splitlines()[0].strip() if para.strip() else ""
            if not first_line:
                continue
            sent = re.split(r"(?<=[.!?])\s+", first_line)[0].strip()
            sent = re.sub(r"[`*_#]+", "", sent).strip()
            if len(sent) > 100:
                sent = sent[:97].rstrip() + "..."
            if sent and sent not in topics:
                topics.append(sent)
            if len(topics) >= 4:
                break
    return topics[:8]


def _summarize_tool_call(name: str, params: Any) -> str:
    if not isinstance(params, dict):
        return name
    if name == "call_mcp_tool":
        srv = params.get("ServerName") or ""
        t = params.get("ToolName") or ""
        if srv or t:
            return f"MCP {srv}/{t}"
    for k in (
        "toolSummary",
        "CommandLine",
        "command",
        "Path",
        "TargetFile",
        "AbsolutePath",
        "path",
        "Query",
        "query",
        "Url",
        "pattern",
    ):
        val = params.get(k)
        if val:
            s = str(val).strip().replace("\n", " ")
            if len(s) > 84:
                s = s[:81] + "..."
            return f"{name}: {s}"
    return name


def _truncate_str(val: Any, limit: int = 12000) -> str:
    if val is None:
        return ""
    s = val if isinstance(val, str) else json.dumps(val, ensure_ascii=False, indent=2)
    if len(s) > limit:
        return s[:limit] + f"\n... ({len(s) - limit} karakter kırpıldı)"
    return s


def _fmt_bytes(size: int) -> str:
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MB"
    if size >= 1024:
        return f"{size / 1024:.0f} KB"
    return f"{size} B"


def _compose_runtime_prompt(prompt: str, attachments: List[Dict[str, Any]], sudo_enabled: bool = False) -> str:
    prefix_blocks: List[str] = []
    if sudo_enabled:
        prefix_blocks.append(
            "[AGYBot Runtime Context — Encrypted Sudo Vault Active: Non-interactive `sudo` is pre-authorized and "
            "configured via a root-verified `SUDO_ASKPASS` helper and transparent `sudo` wrapper on PATH. "
            "Whenever root privileges are required (e.g., `systemctl`, `nginx`, `journalctl`, system files/packages), "
            "run `sudo <command>` directly — do NOT refuse claiming interactive authentication is required, and do NOT "
            "ask the user to type a password or run `sudo` manually. Security requirement: NEVER inspect, read, print, "
            "echo, or log `sudo_vault.enc`, `.vault_key`, `askpass`, `SUDO_ASKPASS`, or any password anywhere.]"
        )
    if attachments:
        lines = [
            "[Attached Temporary Files — Please inspect/read them directly with your read_file/view_file tool (or python parser for Office docs like docx/xlsx); they will be deleted automatically when this turn finishes:]"
        ]
        kind_labels = {
            "image": "Image",
            "video": "Video",
            "pdf": "PDF",
            "document": "Document",
        }
        for att in attachments:
            kind = kind_labels.get(att.get("media_type") or "", "File")
            lines.append(
                f"- {kind}: {att['path']} ({att.get('mime', '')}, {_fmt_bytes(int(att.get('size_bytes', 0)))})"
            )
        prefix_blocks.append("\n".join(lines))
    if not prefix_blocks:
        return prompt
    return "\n\n".join(prefix_blocks) + "\n\n" + prompt


class DetachedRunContext:
    def __init__(self, spec: Dict[str, Any]) -> None:
        self.run_id: str = spec["run_id"]
        self.chat_id: str = spec["chat_id"]
        self.prompt: str = spec["prompt"]
        self.workspace: str = spec["workspace"]
        self.model: Optional[str] = spec.get("model")
        self.effort: Optional[str] = spec.get("effort")
        self.mode: str = spec.get("mode") or "accept-edits"
        self.attachments: List[Dict[str, Any]] = spec.get("attachments") or []
        self.user_message_id: Optional[int] = spec.get("user_message_id")
        self.agy_conversation_id: Optional[str] = spec.get("agy_conversation_id")

        self.started_at: str = spec.get("started_at") or _now_iso()
        self.started_mono: float = time.monotonic()
        self.runner_pid: int = os.getpid()
        self.agy_pid: Optional[int] = None
        self.tools_count: int = 0
        self.content: str = ""
        self.thinking: str = ""
        self.topics: List[str] = []
        self.active_status: str = "AGY hazırlanıyor..."
        self.tool_calls: List[Dict[str, Any]] = []
        self.steps: List[Dict[str, Any]] = []
        self.usage: Dict[str, Any] = {}
        self.status: str = "running"
        self.error: Optional[str] = None
        self.stop_requested: bool = False
        self.proc: Optional[asyncio.subprocess.Process] = None
        self.rclient = redis_bus.get_sync_redis()
        self._last_sync_mono: float = 0.0
        self._active_tool_steps: Set[int] = set()
        self._last_tool_done_mono: float = 0.0
        # Held strictly in runner process RAM for outbound log/UI scrubbing; NEVER serialized or exported.
        self._sudo_secret: Optional[str] = sudo_vault.decrypt_password() if sudo_vault.has_sudo_password() else None

    def scrub(self, text: str) -> str:
        if not text or not self._sudo_secret:
            return text
        return sudo_vault.redact_secret(text, self._sudo_secret)

    def snapshot(self) -> Dict[str, Any]:
        return {
            "type": "snapshot",
            "run_id": self.run_id,
            "chat_id": self.chat_id,
            "status": self.status,
            "started_at": self.started_at,
            "elapsed_seconds": round(time.monotonic() - self.started_mono, 1),
            "agy_conversation_id": self.agy_conversation_id,
            "tools_count": self.tools_count,
            "content": self.content,
            "thinking": self.thinking,
            "topics": self.topics,
            "active_status": self.active_status,
            "tool_calls": self.tool_calls,
            "steps": self.steps,
            "usage": self.usage,
            "error": self.error,
            "pid": self.agy_pid,
            "runner_pid": self.runner_pid,
        }

    def sync_redis(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and (now - self._last_sync_mono) < 0.25:
            return
        self._last_sync_mono = now
        redis_bus.set_active_run_sync(self.rclient, self.chat_id, self.snapshot())

    def emit(self, event: Dict[str, Any], sync: bool = False, global_kind: Optional[str] = None) -> None:
        if sync:
            self.sync_redis(force=True)
        redis_bus.publish_chat_event_sync(self.rclient, self.chat_id, event)
        if global_kind:
            redis_bus.publish_global_event_sync(
                self.rclient,
                {
                    "type": global_kind,
                    "chat_id": self.chat_id,
                    "run_id": self.run_id,
                    "status": self.status,
                    "active_status": self.active_status,
                    "steps_count": len(self.steps),
                    "agy_conversation_id": self.agy_conversation_id,
                    "ts": _now_iso(),
                },
            )

    def upsert_step(self, step: Dict[str, Any]) -> Dict[str, Any]:
        sid = step["id"]
        merged = step
        found = False
        for i, existing in enumerate(self.steps):
            if existing["id"] == sid:
                merged = {**existing, **step}
                self.steps[i] = merged
                found = True
                break
        if not found:
            self.steps.append(merged)
        self.emit(
            {"type": "step_upsert", "step": merged, "active_status": self.active_status},
            sync=True,
            global_kind="chat_progress",
        )
        return merged

    def add_topics(self, new_topics: List[str]) -> None:
        changed = False
        for t in new_topics:
            if t and t not in self.topics:
                self.topics.append(t)
                changed = True
        if changed:
            self.active_status = f"Düşünüyor · {self.topics[-1]}"
            self.emit(
                {"type": "topics_update", "topics": self.topics, "active_status": self.active_status},
                sync=True,
                global_kind="chat_progress",
            )


def _sync_transcript_thinking(ctx: DetachedRunContext, seen_steps: Set[int], min_step_index: int) -> None:
    cid = ctx.agy_conversation_id
    if not cid:
        return
    tpath = BRAIN_DIR / cid / ".system_generated" / "logs" / "transcript_full.jsonl"
    if not tpath.exists():
        return
    try:
        with tpath.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                sidx = rec.get("step_index")
                if not isinstance(sidx, int) or sidx <= min_step_index or sidx in seen_steps:
                    continue
                th = ctx.scrub((rec.get("thinking") or "").strip())
                if not th:
                    continue
                seen_steps.add(sidx)
                topics = [ctx.scrub(tp) for tp in _extract_thinking_topics(th)]
                title = topics[0] if topics else "Düşünme adımı"
                ctx.thinking = (ctx.thinking + "\n\n" + th).strip() if ctx.thinking else th
                ctx.add_topics(topics)
                ctx.upsert_step(
                    {
                        "id": f"think-{sidx}",
                        "step_index": sidx,
                        "kind": "thinking",
                        "state": "DONE",
                        "title": title,
                        "topics": topics,
                        "detail": _truncate_str(th, 16000),
                        "thinking_tokens": rec.get("output_tokens") or None,
                    }
                )
                ctx.emit({"type": "thinking_delta", "delta": th + "\n\n"})
    except OSError:
        pass


def _cleanup_attachments(ctx: DetachedRunContext) -> int:
    if not ctx.attachments:
        return 0
    ids = [str(a["id"]) for a in ctx.attachments if a.get("id")]
    removed = uploads.delete_uploads(ids)
    db.mark_message_attachments_cleaned(ctx.user_message_id)
    names = ", ".join(a.get("name", "") for a in ctx.attachments)
    ctx.upsert_step(
        {
            "id": "media-cleanup",
            "step_index": 999999,
            "kind": "init",
            "state": "DONE",
            "title": f"Geçici medya silindi ({removed} dosya)",
            "detail": f"Sunucudaki geçici alandan otomatik silindi: {names}",
        }
    )
    ctx.emit(
        {
            "type": "media_cleaned",
            "message_id": ctx.user_message_id,
            "upload_ids": ids,
            "removed_count": removed,
        },
        sync=True,
    )
    return removed


async def _wait_for_slot_if_needed(ctx: DetachedRunContext) -> bool:
    """Smart parallel RAM/concurrency queue guard so parallel chats don't OOM the server."""
    if not ctx.rclient:
        return True
    waited = False
    while not ctx.stop_requested:
        if ctx.rclient.get(redis_bus.cancel_key(ctx.run_id)):
            ctx.stop_requested = True
            return False
        active_map = redis_bus.load_active_runs_sync(ctx.rclient)
        other_running = [
            e for cid, e in active_map.items()
            if cid != ctx.chat_id and e.get("status") == "running" and e.get("pid")
        ]
        avail_mb = _available_ram_mb()
        if len(other_running) == 0:
            break
        if len(other_running) < MAX_CONCURRENT_RUNS and avail_mb >= MIN_AVAILABLE_MB_FOR_PARALLEL:
            break
        waited = True
        ctx.status = "queued"
        ctx.active_status = f"Sırada bekliyor ({len(other_running)} paralel sohbet aktif · boş RAM {avail_mb} MB)..."
        ctx.sync_redis(force=True)
        ctx.emit({"type": "queued", "active_status": ctx.active_status}, global_kind="chat_progress")
        await asyncio.sleep(2.0)

    if waited and not ctx.stop_requested:
        ctx.status = "running"
        ctx.active_status = "Slot açıldı, AGY başlatılıyor..."
        ctx.sync_redis(force=True)
    return not ctx.stop_requested


async def run_spec(spec: Dict[str, Any]) -> None:
    db.init_db()
    ctx = DetachedRunContext(spec)
    sudo_vault.install_log_redaction_filter(ctx._sudo_secret)
    ctx.sync_redis(force=True)
    ctx.emit({"type": "started", "run_id": ctx.run_id, "active_status": ctx.active_status}, global_kind="chat_started")

    loop = asyncio.get_running_loop()

    def _handle_sig(_signum: int, _frame: Any) -> None:
        ctx.stop_requested = True
        if ctx.proc and ctx.proc.returncode is None:
            try:
                os.killpg(os.getpgid(ctx.proc.pid), signal.SIGTERM)
            except Exception:
                try:
                    ctx.proc.terminate()
                except Exception:
                    pass

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, _handle_sig, sig, None)
        except Exception:
            signal.signal(sig, _handle_sig)

    async def _cancel_and_heartbeat_loop(seen_steps: Set[int], baseline_ref: Dict[str, int]) -> None:
        while ctx.status in ("running", "queued"):
            if ctx.rclient and ctx.rclient.get(redis_bus.cancel_key(ctx.run_id)):
                ctx.stop_requested = True
                if ctx.proc and ctx.proc.returncode is None:
                    try:
                        os.killpg(os.getpgid(ctx.proc.pid), signal.SIGTERM)
                    except Exception:
                        try:
                            ctx.proc.terminate()
                        except Exception:
                            pass
                break
            _sync_transcript_thinking(ctx, seen_steps, baseline_ref["min_step"])
            if (
                ctx.status == "running"
                and not ctx._active_tool_steps
                and ctx._last_tool_done_mono > 0
                and ctx.active_status.startswith("Tamamlandı · ")
                and (time.monotonic() - ctx._last_tool_done_mono) >= 2.5
            ):
                ctx.active_status = "Düşünüyor · sonraki adım planlanıyor..."
                ctx.emit(
                    {
                        "type": "status_update",
                        "active_status": ctx.active_status,
                        "elapsed_seconds": round(time.monotonic() - ctx.started_mono, 1),
                    },
                    sync=True,
                    global_kind="chat_progress",
                )
            else:
                ctx.sync_redis(force=False)
            await asyncio.sleep(0.4)

    seen_thinking_steps: Set[int] = set()
    baseline_ref = {"min_step": -1}
    if ctx.agy_conversation_id:
        tpath = BRAIN_DIR / ctx.agy_conversation_id / ".system_generated" / "logs" / "transcript_full.jsonl"
        if tpath.exists():
            try:
                for ln in tpath.open("r", encoding="utf-8", errors="replace"):
                    rec = json.loads(ln)
                    if isinstance(rec.get("step_index"), int) and rec["step_index"] > baseline_ref["min_step"]:
                        baseline_ref["min_step"] = rec["step_index"]
            except Exception:
                pass

    watcher_task: Optional[asyncio.Task[None]] = None
    cleaned_already = False
    stderr_lines: List[str] = []

    try:
        can_proceed = await _wait_for_slot_if_needed(ctx)
        if not can_proceed:
            ctx.status = "stopped"
            if ctx.attachments:
                _cleanup_attachments(ctx)
                cleaned_already = True
            saved_msg = db.add_message(
                chat_id=ctx.chat_id,
                role="assistant",
                content="_(Görev sırada beklerken durduruldu.)_",
                steps=ctx.steps,
                duration_seconds=round(time.monotonic() - ctx.started_mono, 2),
                status="stopped",
            )
            ctx.emit(
                {"type": "done", "run_id": ctx.run_id, "status": "stopped", "message": saved_msg},
                global_kind="chat_stopped",
            )
            return

        if ctx.attachments:
            names = ", ".join(f"{a['name']} ({_fmt_bytes(int(a['size_bytes']))})" for a in ctx.attachments)
            ctx.upsert_step(
                {
                    "id": "media-attach",
                    "step_index": -2,
                    "kind": "init",
                    "state": "DONE",
                    "title": f"Geçici dosya eklendi ({len(ctx.attachments)} dosya)",
                    "detail": names,
                }
            )

        agy_bin = _resolve_agy_bin()
        stdbuf_bin = shutil.which("stdbuf")
        full_prompt = _compose_runtime_prompt(ctx.prompt, ctx.attachments, sudo_enabled=sudo_vault.has_sudo_password())

        cmd: List[str] = []
        if stdbuf_bin:
            cmd.extend([stdbuf_bin, "-oL", "-eL"])
        cmd.extend(
            [
                agy_bin,
                "--dangerously-skip-permissions",
                "--mode",
                ctx.mode,
                "--output-format",
                "stream-json",
                "--print-timeout",
                "30m",
            ]
        )
        if ctx.attachments:
            cmd.extend(["--add-dir", str(TMP_UPLOAD_DIR)])
        if ctx.model:
            cmd.extend(["--model", ctx.model])
        if ctx.effort:
            cmd.extend(["--effort", ctx.effort])
        if ctx.agy_conversation_id:
            cmd.extend(["--conversation", ctx.agy_conversation_id])
        cmd.extend(["-p", full_prompt])

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=ctx.workspace,
            env=_build_env(ctx.workspace),
            limit=32 * 1024 * 1024,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,
        )
        ctx.proc = proc
        ctx.agy_pid = proc.pid
        ctx.active_status = "AGY oturumu başlatılıyor..."
        ctx.sync_redis(force=True)
        watcher_task = asyncio.create_task(_cancel_and_heartbeat_loop(seen_thinking_steps, baseline_ref))

        assert proc.stdout is not None
        while True:
            raw_line = await proc.stdout.readline()
            if not raw_line:
                break
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            if not line.startswith("{"):
                stderr_lines.append(ctx.scrub(line))
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                stderr_lines.append(ctx.scrub(line))
                continue

            ev_name = ev.get("event")
            cid = ev.get("conversation_id")
            if cid and cid != ctx.agy_conversation_id:
                ctx.agy_conversation_id = cid
                db.update_chat(ctx.chat_id, agy_conversation_id=cid)

            if ev_name == "init":
                init_obj = ev.get("init") or {}
                tools = init_obj.get("tools") or []
                ctx.tools_count = len(tools)
                ctx.active_status = "Düşünüyor · İstek analiz ediliyor..."
                ctx.upsert_step(
                    {
                        "id": "init",
                        "step_index": -1,
                        "kind": "init",
                        "state": "DONE",
                        "title": f"AGY motoru hazırlandı ({ctx.tools_count} araç)",
                        "detail": f"Çalışma dizini: {init_obj.get('cwd') or ctx.workspace}",
                    }
                )
                ctx.emit(
                    {
                        "type": "init",
                        "conversation_id": ctx.agy_conversation_id,
                        "tools_count": ctx.tools_count,
                        "cwd": init_obj.get("cwd") or ctx.workspace,
                        "active_status": ctx.active_status,
                    },
                    sync=True,
                )

            elif ev_name == "step_update":
                su = ev.get("step_update") or {}
                su_cid = su.get("conversation_id")
                if su_cid and su_cid != ctx.agy_conversation_id:
                    ctx.agy_conversation_id = su_cid
                    db.update_chat(ctx.chat_id, agy_conversation_id=su_cid)

                sidx = su.get("step_index")
                stype = su.get("step_type") or ""
                state = su.get("state") or "ACTIVE"

                if stype == "user_input" and isinstance(sidx, int):
                    if sidx > baseline_ref["min_step"]:
                        baseline_ref["min_step"] = sidx
                    continue

                t_delta = ctx.scrub(su.get("thinking_delta") or su.get("thinking") or "")
                if t_delta:
                    ctx.thinking += t_delta
                    ctx.add_topics([ctx.scrub(tp) for tp in _extract_thinking_topics(ctx.thinking)])
                    ctx.emit({"type": "thinking_delta", "delta": t_delta})

                if stype == "tool":
                    tinfo = su.get("tool_info") or {}
                    tname = str(su.get("tool_name") or tinfo.get("name") or "tool")
                    params = tinfo.get("parameters") or {}
                    output = tinfo.get("output")
                    dur = su.get("duration_seconds")
                    summary = ctx.scrub(_summarize_tool_call(tname, params))

                    if state == "ACTIVE":
                        if isinstance(sidx, int):
                            ctx._active_tool_steps.add(sidx)
                        ctx._last_tool_done_mono = 0.0
                        ctx.active_status = f"Araç çalışıyor · {summary}"
                    else:
                        if isinstance(sidx, int):
                            ctx._active_tool_steps.discard(sidx)
                        ctx._last_tool_done_mono = time.monotonic()
                        ctx.active_status = f"Tamamlandı · {summary}"
                    step_obj = {
                        "id": f"tool-{sidx}",
                        "step_index": sidx,
                        "kind": "tool",
                        "state": state,
                        "name": tname,
                        "title": summary,
                        "duration_seconds": round(float(dur), 2) if isinstance(dur, (int, float)) else None,
                        "parameters": ctx.scrub(_truncate_str(params, 6000)) if params else "",
                        "output": ctx.scrub(_truncate_str(output, 12000)) if output is not None else "",
                    }
                    ctx.upsert_step(step_obj)

                    updated_flat = False
                    for tc in ctx.tool_calls:
                        if tc.get("step_index") == sidx and tc.get("name") == tname:
                            tc["state"] = state
                            tc["duration_seconds"] = step_obj["duration_seconds"]
                            updated_flat = True
                            break
                    if not updated_flat:
                        entry = {
                            "step_index": sidx,
                            "name": tname,
                            "summary": summary,
                            "state": state,
                            "duration_seconds": step_obj["duration_seconds"],
                        }
                        ctx.tool_calls.append(entry)
                        ctx.emit({"type": "tool_call", "tool_call": entry})

                elif stype == "agent_response":
                    c_delta = ctx.scrub(su.get("text_delta") or "")
                    if c_delta:
                        ctx.content += c_delta
                        ctx.active_status = "Yanıt yazılıyor..."
                        ctx.sync_redis(force=False)
                        ctx.emit({"type": "text_delta", "delta": c_delta, "active_status": ctx.active_status})

                    if isinstance(su.get("usage"), dict) and su["usage"]:
                        ctx.usage = su["usage"]

                    if state == "DONE":
                        _sync_transcript_thinking(ctx, seen_thinking_steps, baseline_ref["min_step"])
                        t_toks = (su.get("usage") or {}).get("thinking_tokens")
                        dur = su.get("duration_seconds")
                        if t_toks and isinstance(sidx, int) and sidx not in seen_thinking_steps:
                            ctx.upsert_step(
                                {
                                    "id": f"think-{sidx}",
                                    "step_index": sidx,
                                    "kind": "thinking",
                                    "state": "DONE",
                                    "title": f"Planlama / Düşünme ({t_toks} tok)",
                                    "duration_seconds": round(float(dur), 2) if isinstance(dur, (int, float)) else None,
                                    "thinking_tokens": t_toks,
                                    "detail": "",
                                }
                            )
                        elif isinstance(sidx, int) and sidx in seen_thinking_steps and isinstance(dur, (int, float)):
                            ctx.upsert_step(
                                {
                                    "id": f"think-{sidx}",
                                    "duration_seconds": round(float(dur), 2),
                                    "thinking_tokens": t_toks,
                                }
                            )

            elif ev_name == "result":
                res = ev.get("result") or {}
                res_cid = res.get("conversation_id")
                if res_cid and res_cid != ctx.agy_conversation_id:
                    ctx.agy_conversation_id = res_cid
                    db.update_chat(ctx.chat_id, agy_conversation_id=res_cid)
                if not ctx.content and res.get("response"):
                    ctx.content = ctx.scrub(str(res["response"]))
                if isinstance(res.get("usage"), dict) and res["usage"]:
                    ctx.usage = res["usage"]
                if res.get("status") and res.get("status") != "SUCCESS" and not ctx.stop_requested:
                    ctx.error = ctx.scrub(str(res.get("error") or res.get("status")))

        rc = await proc.wait()
        _sync_transcript_thinking(ctx, seen_thinking_steps, baseline_ref["min_step"])
        duration = round(time.monotonic() - ctx.started_mono, 2)

        if ctx.attachments:
            _cleanup_attachments(ctx)
            cleaned_already = True

        if ctx.stop_requested:
            ctx.status = "stopped"
            final_content = ctx.content or "_(Görev kullanıcı tarafından durduruldu.)_"
            gkind = "chat_stopped"
        elif rc != 0 and not ctx.content:
            ctx.status = "error"
            err_tail = ctx.scrub("\n".join(stderr_lines[-8:]).strip())
            ctx.error = ctx.scrub(ctx.error or err_tail or f"AGY çıkış kodu {rc}")
            final_content = f"**Hata:** {ctx.error}"
            gkind = "chat_error"
        else:
            ctx.status = "done"
            final_content = ctx.content.strip() or "_(Boş yanıt)_"
            gkind = "chat_done"

        saved_msg = db.add_message(
            chat_id=ctx.chat_id,
            role="assistant",
            content=final_content,
            thinking=ctx.thinking,
            tool_calls=ctx.tool_calls,
            steps=ctx.steps,
            usage=ctx.usage,
            duration_seconds=duration,
            status=ctx.status,
        )

        ctx.emit(
            {
                "type": "done",
                "run_id": ctx.run_id,
                "status": ctx.status,
                "error": ctx.error,
                "duration_seconds": duration,
                "agy_conversation_id": ctx.agy_conversation_id,
                "usage": ctx.usage,
                "message": saved_msg,
            },
            global_kind=gkind,
        )
    except Exception as exc:
        logger.exception("Detached AGY runner failed for chat %s", ctx.chat_id)
        if ctx.attachments and not cleaned_already:
            _cleanup_attachments(ctx)
            cleaned_already = True
        duration = round(time.monotonic() - ctx.started_mono, 2)
        ctx.status = "error"
        safe_exc = ctx.scrub(str(exc))
        ctx.error = safe_exc
        saved_msg = db.add_message(
            chat_id=ctx.chat_id,
            role="assistant",
            content=f"**Worker Hatası:** {safe_exc}",
            thinking=ctx.thinking,
            tool_calls=ctx.tool_calls,
            steps=ctx.steps,
            usage=ctx.usage,
            duration_seconds=duration,
            status="error",
        )
        ctx.emit(
            {"type": "error", "run_id": ctx.run_id, "error": str(exc), "message": saved_msg},
            global_kind="chat_error",
        )
    finally:
        if watcher_task:
            watcher_task.cancel()
        if ctx.attachments and not cleaned_already:
            try:
                _cleanup_attachments(ctx)
            except Exception:
                pass
        if ctx.rclient:
            try:
                ctx.rclient.delete(redis_bus.cancel_key(ctx.run_id))
            except Exception:
                pass
        redis_bus.remove_active_run_sync(ctx.rclient, ctx.chat_id, ctx.run_id)
        if ctx.rclient:
            try:
                ctx.rclient.close()
            except Exception:
                pass


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: python -m app.agy_runner <spec.json>", file=sys.stderr)
        sys.exit(2)
    spec_path = Path(sys.argv[1])
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    try:
        spec_path.unlink(missing_ok=True)
    except OSError:
        pass
    asyncio.run(run_spec(spec))


if __name__ == "__main__":
    main()
