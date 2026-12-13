from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import signal
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, AsyncGenerator, Dict, List, Optional, Set

from . import db, uploads
from .config import AGY_BIN, AGY_GODEBUG, BRAIN_DIR, LINUX_USER, TMP_UPLOAD_DIR, USER_HOME

logger = logging.getLogger("agybot.worker")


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
    extra_paths = [
        f"{home}/.local/bin",
        f"{home}/.gemini/antigravity-cli/bin",
        "/usr/local/bin",
        "/usr/bin",
        "/bin",
    ]
    env["PATH"] = ":".join(extra_paths) + ":" + env.get("PATH", "")
    env["HOME"] = home
    env["USER"] = LINUX_USER
    env["WORKSPACE_DIR"] = cwd
    env["PYTHONUNBUFFERED"] = "1"
    if AGY_GODEBUG:
        env["GODEBUG"] = AGY_GODEBUG
    return env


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


def _compose_prompt_with_attachments(prompt: str, attachments: List[Dict[str, Any]]) -> str:
    if not attachments:
        return prompt
    lines = [
        "[Ekli Geçici Medya Dosyaları — Lütfen bunları read_file/view_file aracınla doğrudan incele (işlem bittiğinde sunucudan otomatik silinecek):]"
    ]
    for att in attachments:
        kind = "Resim" if att.get("media_type") == "image" else "Video"
        lines.append(
            f"- {kind}: {att['path']} ({att.get('mime', '')}, {_fmt_bytes(int(att.get('size_bytes', 0)))})"
        )
    lines.append("")
    lines.append(prompt)
    return "\n".join(lines)


@dataclass
class ActiveRun:
    run_id: str
    chat_id: str
    prompt: str
    workspace: str
    model: Optional[str]
    effort: Optional[str]
    mode: str
    attachments: List[Dict[str, Any]] = field(default_factory=list)
    user_message_id: Optional[int] = None
    started_at: str = field(default_factory=_now_iso)
    started_mono: float = field(default_factory=time.monotonic)
    agy_conversation_id: Optional[str] = None
    tools_count: int = 0
    content: str = ""
    thinking: str = ""
    topics: List[str] = field(default_factory=list)
    active_status: str = "AGY hazırlanıyor..."
    tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    steps: List[Dict[str, Any]] = field(default_factory=list)
    usage: Dict[str, Any] = field(default_factory=dict)
    status: str = "running"  # running | done | stopped | error
    error: Optional[str] = None
    proc: Optional[asyncio.subprocess.Process] = None
    task: Optional[asyncio.Task[None]] = None
    stop_requested: bool = False
    subscribers: Set[asyncio.Queue[Dict[str, Any]]] = field(default_factory=set)

    def upsert_step(self, step: Dict[str, Any]) -> Dict[str, Any]:
        sid = step["id"]
        for i, existing in enumerate(self.steps):
            if existing["id"] == sid:
                merged = {**existing, **step}
                self.steps[i] = merged
                self.publish({"type": "step_upsert", "step": merged, "active_status": self.active_status, "topics": self.topics})
                return merged
        self.steps.append(step)
        self.publish({"type": "step_upsert", "step": step, "active_status": self.active_status, "topics": self.topics})
        return step

    def add_topics(self, new_topics: List[str]) -> None:
        changed = False
        for t in new_topics:
            if t and t not in self.topics:
                self.topics.append(t)
                changed = True
        if changed:
            self.active_status = f"Düşünüyor · {self.topics[-1]}"
            self.publish({"type": "topics_update", "topics": self.topics, "active_status": self.active_status})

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
            "pid": self.proc.pid if self.proc and self.proc.returncode is None else None,
        }

    def publish(self, event: Dict[str, Any]) -> None:
        dead: List[asyncio.Queue[Dict[str, Any]]] = []
        for q in self.subscribers:
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                dead.append(q)
        for q in dead:
            self.subscribers.discard(q)


class AGYWorkerManager:
    def __init__(self) -> None:
        self._runs: Dict[str, ActiveRun] = {}
        self._version_cache: Optional[str] = None
        self._models_cache: tuple[float, List[Dict[str, str]]] = (0.0, [])
        self._usage_cache: tuple[float, Dict[str, Any]] = (0.0, {})

    def get_active_run(self, chat_id: str) -> Optional[ActiveRun]:
        run = self._runs.get(chat_id)
        if run and run.status == "running":
            return run
        return None

    def list_active_runs(self) -> List[Dict[str, Any]]:
        return [run.snapshot() for run in self._runs.values() if run.status == "running"]

    async def get_version(self) -> str:
        if self._version_cache:
            return self._version_cache
        agy_bin = _resolve_agy_bin()
        try:
            proc = await asyncio.create_subprocess_exec(
                agy_bin,
                "--version",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=_build_env(str(USER_HOME)),
            )
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=10.0)
            v = out.decode("utf-8", errors="replace").strip().splitlines()
            if v:
                self._version_cache = v[0].strip()
                return self._version_cache
        except Exception as exc:
            logger.warning("Failed to get agy version: %s", exc)
        return "unknown"

    async def get_models(self, refresh: bool = False) -> List[Dict[str, str]]:
        now = time.monotonic()
        if not refresh and self._models_cache[1] and (now - self._models_cache[0] < 300.0):
            return self._models_cache[1]
        agy_bin = _resolve_agy_bin()
        models: List[Dict[str, str]] = []
        try:
            proc = await asyncio.create_subprocess_exec(
                agy_bin,
                "models",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=_build_env(str(USER_HOME)),
            )
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=20.0)
            for line in out.decode("utf-8", errors="replace").splitlines():
                line = line.strip()
                if not line or line.lower().startswith("fetching"):
                    continue
                if "\t" in line:
                    mid, label = line.split("\t", 1)
                    models.append({"id": mid.strip(), "label": label.strip()})
                else:
                    parts = re.split(r"\s{2,}", line, maxsplit=1)
                    if len(parts) == 2:
                        models.append({"id": parts[0].strip(), "label": parts[1].strip()})
            if models:
                self._models_cache = (now, models)
        except Exception as exc:
            logger.warning("Failed to fetch agy models: %s", exc)
            return self._models_cache[1]
        return models

    async def get_usage(self, refresh: bool = False) -> Dict[str, Any]:
        now = time.monotonic()
        if not refresh and self._usage_cache[1] and (now - self._usage_cache[0] < 60.0):
            return self._usage_cache[1]
        agy_bin = _resolve_agy_bin()
        try:
            proc = await asyncio.create_subprocess_exec(
                agy_bin,
                "-p",
                "/usage",
                "--output-format",
                "json",
                "--print-timeout",
                "20s",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=_build_env(str(USER_HOME)),
            )
            out, err = await asyncio.wait_for(proc.communicate(), timeout=25.0)
            raw = out.decode("utf-8", errors="replace").strip()
            if proc.returncode != 0 or not raw:
                return {
                    "ok": False,
                    "error": (err.decode("utf-8", errors="replace").strip() or f"Exit {proc.returncode}")[:300],
                    "groups": [],
                    "fetched_at": _now_iso(),
                }
            start = raw.find("{")
            end = raw.rfind("}")
            parsed = json.loads(raw[start : end + 1]) if start != -1 and end > start else {}
            groups_raw = (((parsed.get("command") or {}).get("data") or {}).get("groups")) or []
            groups: List[Dict[str, Any]] = []
            for g in groups_raw:
                buckets: List[Dict[str, Any]] = []
                for b in g.get("buckets") or []:
                    frac = b.get("remaining_fraction")
                    pct = round(float(frac) * 100, 1) if isinstance(frac, (int, float)) else None
                    reset = b.get("reset_time") or ""
                    if reset.startswith("1970-"):
                        reset = ""
                    buckets.append(
                        {
                            "id": b.get("id") or "",
                            "window": b.get("window") or "",
                            "remaining_pct": pct,
                            "reset_time": reset,
                        }
                    )
                groups.append(
                    {
                        "name": g.get("name") or "",
                        "description": g.get("description") or "",
                        "buckets": buckets,
                    }
                )
            res = {
                "ok": parsed.get("status") == "SUCCESS",
                "num_turns": parsed.get("num_turns", 0),
                "groups": groups,
                "fetched_at": _now_iso(),
            }
            self._usage_cache = (now, res)
            return res
        except Exception as exc:
            logger.warning("Failed to fetch agy /usage: %s", exc)
            return {"ok": False, "error": str(exc)[:300], "groups": [], "fetched_at": _now_iso()}

    async def list_native_conversations(self, limit: int = 30, include_auto: bool = False) -> List[Dict[str, Any]]:
        agy_bin = _resolve_agy_bin()
        items: List[Dict[str, Any]] = []
        try:
            proc = await asyncio.create_subprocess_exec(
                agy_bin,
                "conversations",
                "list",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=_build_env(str(USER_HOME)),
            )
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=15.0)
            lines = out.decode("utf-8", errors="replace").splitlines()
            row_re = re.compile(
                r"^([0-9a-f-]{36})\s+([0-9.]+\s+[KMG]?B)\s+(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2})\s+(\S+)\s+(.*)$"
            )
            for line in lines:
                m = row_re.match(line.strip())
                if not m:
                    continue
                cid, size, modified, status, title = m.groups()
                title = title.strip()
                if not include_auto:
                    if title.startswith("Read the image file /tmp/smart_src_") or title == "(untitled)":
                        continue
                items.append(
                    {
                        "conversation_id": cid,
                        "size": size,
                        "modified": modified,
                        "status": status,
                        "title": title,
                    }
                )
            items.sort(key=lambda x: x["modified"], reverse=True)
            return items[:limit]
        except Exception as exc:
            logger.warning("Failed to list native conversations: %s", exc)
            return []

    def start_run(
        self,
        chat: Dict[str, Any],
        prompt: str,
        attachments: Optional[List[Dict[str, Any]]] = None,
        user_message_id: Optional[int] = None,
    ) -> ActiveRun:
        chat_id = chat["id"]
        if self.get_active_run(chat_id) is not None:
            raise RuntimeError("Bu sohbette zaten çalışan bir AGY görevi var.")

        run = ActiveRun(
            run_id=uuid.uuid4().hex[:12],
            chat_id=chat_id,
            prompt=prompt,
            workspace=chat["workspace"],
            model=chat.get("model"),
            effort=chat.get("effort"),
            mode=chat.get("mode") or "accept-edits",
            attachments=attachments or [],
            user_message_id=user_message_id,
            agy_conversation_id=chat.get("agy_conversation_id"),
        )
        self._runs[chat_id] = run
        run.task = asyncio.create_task(self._execute_run(run))
        return run

    async def stop_run(self, chat_id: str) -> bool:
        run = self.get_active_run(chat_id)
        if not run:
            return False
        run.stop_requested = True
        proc = run.proc
        if proc and proc.returncode is None:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except Exception:
                try:
                    proc.terminate()
                except Exception:
                    pass
            try:
                await asyncio.wait_for(proc.wait(), timeout=3.0)
            except asyncio.TimeoutError:
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
        return True

    async def subscribe(self, chat_id: str) -> AsyncGenerator[Dict[str, Any], None]:
        run = self._runs.get(chat_id)
        if not run:
            yield {"type": "idle", "chat_id": chat_id}
            return

        q: asyncio.Queue[Dict[str, Any]] = asyncio.Queue(maxsize=800)
        run.subscribers.add(q)
        try:
            yield run.snapshot()
            if run.status != "running":
                yield {"type": "done", "run_id": run.run_id, "status": run.status, "error": run.error}
                return
            while True:
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=12.0)
                    yield ev
                    if ev.get("type") in ("done", "error"):
                        break
                except asyncio.TimeoutError:
                    if run.status != "running":
                        yield {"type": "done", "run_id": run.run_id, "status": run.status, "error": run.error}
                        break
                    yield {"type": "ping", "ts": _now_iso(), "elapsed_seconds": round(time.monotonic() - run.started_mono, 1)}
        finally:
            run.subscribers.discard(q)

    def _sync_transcript_thinking(self, run: ActiveRun, seen_steps: Set[int], min_step_index: int) -> None:
        cid = run.agy_conversation_id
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
                    th = (rec.get("thinking") or "").strip()
                    if not th:
                        continue
                    seen_steps.add(sidx)
                    topics = _extract_thinking_topics(th)
                    title = topics[0] if topics else "Düşünme adımı"
                    run.thinking = (run.thinking + "\n\n" + th).strip() if run.thinking else th
                    run.add_topics(topics)
                    run.upsert_step(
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
                    run.publish({"type": "thinking_delta", "delta": th + "\n\n"})
        except OSError:
            pass

    async def _watch_transcript_loop(self, run: ActiveRun, seen_steps: Set[int], baseline_ref: Dict[str, int]) -> None:
        while run.status == "running":
            self._sync_transcript_thinking(run, seen_steps, baseline_ref["min_step"])
            await asyncio.sleep(0.35)

    def _cleanup_run_attachments(self, run: ActiveRun) -> int:
        if not run.attachments:
            return 0
        ids = [str(a["id"]) for a in run.attachments if a.get("id")]
        removed = uploads.delete_uploads(ids)
        db.mark_message_attachments_cleaned(run.user_message_id)
        names = ", ".join(a.get("name", "") for a in run.attachments)
        run.upsert_step(
            {
                "id": "media-cleanup",
                "step_index": 999999,
                "kind": "init",
                "state": "DONE",
                "title": f"Geçici medya silindi ({removed} dosya)",
                "detail": f"Sunucudaki geçici alandan otomatik silindi: {names}",
            }
        )
        run.publish(
            {
                "type": "media_cleaned",
                "message_id": run.user_message_id,
                "upload_ids": ids,
                "removed_count": removed,
            }
        )
        return removed

    async def _execute_run(self, run: ActiveRun) -> None:
        agy_bin = _resolve_agy_bin()
        stdbuf_bin = shutil.which("stdbuf")
        full_prompt = _compose_prompt_with_attachments(run.prompt, run.attachments)

        cmd: List[str] = []
        if stdbuf_bin:
            cmd.extend([stdbuf_bin, "-oL", "-eL"])
        cmd.extend(
            [
                agy_bin,
                "--dangerously-skip-permissions",
                "--mode",
                run.mode or "accept-edits",
                "--output-format",
                "stream-json",
                "--print-timeout",
                "30m",
            ]
        )
        if run.attachments:
            cmd.extend(["--add-dir", str(TMP_UPLOAD_DIR)])
        if run.model:
            cmd.extend(["--model", run.model])
        if run.effort:
            cmd.extend(["--effort", run.effort])
        if run.agy_conversation_id:
            cmd.extend(["--conversation", run.agy_conversation_id])
        cmd.extend(["-p", full_prompt])

        stderr_lines: List[str] = []
        seen_thinking_steps: Set[int] = set()
        baseline_ref = {"min_step": -1}

        if run.agy_conversation_id:
            tpath = BRAIN_DIR / run.agy_conversation_id / ".system_generated" / "logs" / "transcript_full.jsonl"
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

        try:
            if run.attachments:
                names = ", ".join(f"{a['name']} ({_fmt_bytes(int(a['size_bytes']))})" for a in run.attachments)
                run.upsert_step(
                    {
                        "id": "media-attach",
                        "step_index": -2,
                        "kind": "init",
                        "state": "DONE",
                        "title": f"Geçici medya eklendi ({len(run.attachments)} dosya)",
                        "detail": names,
                    }
                )

            proc = await asyncio.create_subprocess_exec(
                *cmd,
                cwd=run.workspace,
                env=_build_env(run.workspace),
                limit=32 * 1024 * 1024,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                start_new_session=True,
            )
            run.proc = proc
            run.active_status = "AGY oturumu başlatılıyor..."
            run.publish({"type": "started", "run_id": run.run_id, "pid": proc.pid, "active_status": run.active_status})
            watcher_task = asyncio.create_task(self._watch_transcript_loop(run, seen_thinking_steps, baseline_ref))

            assert proc.stdout is not None
            while True:
                raw_line = await proc.stdout.readline()
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                if not line.startswith("{"):
                    stderr_lines.append(line)
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    stderr_lines.append(line)
                    continue

                ev_name = ev.get("event")
                cid = ev.get("conversation_id")
                if cid and cid != run.agy_conversation_id:
                    run.agy_conversation_id = cid
                    db.update_chat(run.chat_id, agy_conversation_id=cid)

                if ev_name == "init":
                    init_obj = ev.get("init") or {}
                    tools = init_obj.get("tools") or []
                    run.tools_count = len(tools)
                    run.active_status = "Düşünüyor · İstek analiz ediliyor..."
                    run.upsert_step(
                        {
                            "id": "init",
                            "step_index": -1,
                            "kind": "init",
                            "state": "DONE",
                            "title": f"AGY motoru hazırlandı ({run.tools_count} araç)",
                            "detail": f"Çalışma dizini: {init_obj.get('cwd') or run.workspace}",
                        }
                    )
                    run.publish(
                        {
                            "type": "init",
                            "conversation_id": run.agy_conversation_id,
                            "tools_count": run.tools_count,
                            "cwd": init_obj.get("cwd") or run.workspace,
                            "active_status": run.active_status,
                        }
                    )

                elif ev_name == "step_update":
                    su = ev.get("step_update") or {}
                    su_cid = su.get("conversation_id")
                    if su_cid and su_cid != run.agy_conversation_id:
                        run.agy_conversation_id = su_cid
                        db.update_chat(run.chat_id, agy_conversation_id=su_cid)

                    sidx = su.get("step_index")
                    stype = su.get("step_type") or ""
                    state = su.get("state") or "ACTIVE"

                    if stype == "user_input" and isinstance(sidx, int):
                        if sidx > baseline_ref["min_step"]:
                            baseline_ref["min_step"] = sidx
                        continue

                    t_delta = su.get("thinking_delta") or su.get("thinking") or ""
                    if t_delta:
                        run.thinking += t_delta
                        topics = _extract_thinking_topics(run.thinking)
                        run.add_topics(topics)
                        run.publish({"type": "thinking_delta", "delta": t_delta})

                    if stype == "tool":
                        tinfo = su.get("tool_info") or {}
                        tname = str(su.get("tool_name") or tinfo.get("name") or "tool")
                        params = tinfo.get("parameters") or {}
                        output = tinfo.get("output")
                        dur = su.get("duration_seconds")
                        summary = _summarize_tool_call(tname, params)

                        if state == "ACTIVE":
                            run.active_status = f"Araç çalışıyor · {summary}"
                        else:
                            run.active_status = f"Tamamlandı · {summary}"

                        step_obj = {
                            "id": f"tool-{sidx}",
                            "step_index": sidx,
                            "kind": "tool",
                            "state": state,
                            "name": tname,
                            "title": summary,
                            "duration_seconds": round(float(dur), 2) if isinstance(dur, (int, float)) else None,
                            "parameters": _truncate_str(params, 6000) if params else "",
                            "output": _truncate_str(output, 12000) if output is not None else "",
                        }
                        run.upsert_step(step_obj)

                        updated_flat = False
                        for tc in run.tool_calls:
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
                            run.tool_calls.append(entry)
                            run.publish({"type": "tool_call", "tool_call": entry})

                    elif stype == "agent_response":
                        c_delta = su.get("text_delta") or ""
                        if c_delta:
                            run.content += c_delta
                            run.active_status = "Yanıt yazılıyor..."
                            run.publish({"type": "text_delta", "delta": c_delta, "active_status": run.active_status})

                        if isinstance(su.get("usage"), dict) and su["usage"]:
                            run.usage = su["usage"]

                        if state == "DONE":
                            self._sync_transcript_thinking(run, seen_thinking_steps, baseline_ref["min_step"])
                            t_toks = (su.get("usage") or {}).get("thinking_tokens")
                            dur = su.get("duration_seconds")
                            if t_toks and isinstance(sidx, int) and sidx not in seen_thinking_steps:
                                run.upsert_step(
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
                                run.upsert_step(
                                    {
                                        "id": f"think-{sidx}",
                                        "duration_seconds": round(float(dur), 2),
                                        "thinking_tokens": t_toks,
                                    }
                                )

                elif ev_name == "result":
                    res = ev.get("result") or {}
                    res_cid = res.get("conversation_id")
                    if res_cid and res_cid != run.agy_conversation_id:
                        run.agy_conversation_id = res_cid
                        db.update_chat(run.chat_id, agy_conversation_id=res_cid)
                    if not run.content and res.get("response"):
                        run.content = str(res["response"])
                    if isinstance(res.get("usage"), dict) and res["usage"]:
                        run.usage = res["usage"]
                    if res.get("status") and res.get("status") != "SUCCESS" and not run.stop_requested:
                        run.error = str(res.get("error") or res.get("status"))

            rc = await proc.wait()
            self._sync_transcript_thinking(run, seen_thinking_steps, baseline_ref["min_step"])
            duration = round(time.monotonic() - run.started_mono, 2)

            # Immediately delete temp media files right after AGY finishes evaluating!
            if run.attachments:
                self._cleanup_run_attachments(run)
                cleaned_already = True

            if run.stop_requested:
                run.status = "stopped"
                final_content = run.content or "_(Görev kullanıcı tarafından durduruldu.)_"
            elif rc != 0 and not run.content:
                run.status = "error"
                err_tail = "\n".join(stderr_lines[-8:]).strip()
                run.error = run.error or err_tail or f"AGY çıkış kodu {rc}"
                final_content = f"**Hata:** {run.error}"
            else:
                run.status = "done"
                final_content = run.content.strip() or "_(Boş yanıt)_"

            saved_msg = db.add_message(
                chat_id=run.chat_id,
                role="assistant",
                content=final_content,
                thinking=run.thinking,
                tool_calls=run.tool_calls,
                steps=run.steps,
                usage=run.usage,
                duration_seconds=duration,
                status=run.status,
            )

            run.publish(
                {
                    "type": "done",
                    "run_id": run.run_id,
                    "status": run.status,
                    "error": run.error,
                    "duration_seconds": duration,
                    "agy_conversation_id": run.agy_conversation_id,
                    "usage": run.usage,
                    "message": saved_msg,
                }
            )
        except Exception as exc:
            logger.exception("AGY worker execution failed for chat %s", run.chat_id)
            if run.attachments and not cleaned_already:
                self._cleanup_run_attachments(run)
                cleaned_already = True
            duration = round(time.monotonic() - run.started_mono, 2)
            run.status = "error"
            run.error = str(exc)
            saved_msg = db.add_message(
                chat_id=run.chat_id,
                role="assistant",
                content=f"**Worker Hatası:** {exc}",
                thinking=run.thinking,
                tool_calls=run.tool_calls,
                steps=run.steps,
                usage=run.usage,
                duration_seconds=duration,
                status="error",
            )
            run.publish(
                {
                    "type": "error",
                    "run_id": run.run_id,
                    "error": str(exc),
                    "message": saved_msg,
                }
            )
        finally:
            if watcher_task:
                watcher_task.cancel()
            if run.attachments and not cleaned_already:
                try:
                    self._cleanup_run_attachments(run)
                except Exception:
                    pass
            asyncio.create_task(self._evict_later(run.chat_id, run.run_id))

    async def _evict_later(self, chat_id: str, run_id: str) -> None:
        await asyncio.sleep(30.0)
        cur = self._runs.get(chat_id)
        if cur and cur.run_id == run_id and cur.status != "running":
            self._runs.pop(chat_id, None)


worker_manager = AGYWorkerManager()
