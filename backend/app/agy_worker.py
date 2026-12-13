from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import signal
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncGenerator, Awaitable, Callable, Dict, List, Optional

from . import db, redis_bus
from .agy_runner import _build_env, _resolve_agy_bin
from .config import APP_ROOT, DATA_DIR, RUNNER_LOGS_DIR, USER_HOME

logger = logging.getLogger("agybot.worker")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class AGYWorkerManager:
    """
    Coordinates detached restart-proof AGY runner processes via Redis Hash + Pub/Sub.
    Every chat runs in its own OS session (`start_new_session=True`), surviving
    browser closes, screen locks, AND backend (Granian) restarts (`KillMode=process`).
    """

    def __init__(self) -> None:
        self._version_cache: Optional[str] = None
        self._models_cache: tuple[float, List[Dict[str, str]]] = (0.0, [])
        self._usage_cache: tuple[float, Dict[str, Any]] = (0.0, {})
        self._fallback_tasks: Dict[str, asyncio.Task[None]] = {}
        self._shutdown_event: Optional[asyncio.Event] = None

    def reset_shutdown(self) -> None:
        self._shutdown_event = asyncio.Event()

    def signal_shutdown(self) -> None:
        if self._shutdown_event is not None:
            self._shutdown_event.set()

    def _is_shutting_down(self) -> bool:
        return self._shutdown_event is not None and self._shutdown_event.is_set()

    def _get_active_map(self) -> Dict[str, Dict[str, Any]]:
        r = redis_bus.get_sync_redis()
        if not r:
            return {}
        try:
            return redis_bus.load_active_runs_sync(r)
        finally:
            try:
                r.close()
            except Exception:
                pass

    def get_active_run(self, chat_id: str) -> Optional[Dict[str, Any]]:
        return self._get_active_map().get(chat_id)

    def list_active_runs(self) -> List[Dict[str, Any]]:
        return list(self._get_active_map().values())

    def list_active_run_summaries(self) -> List[Dict[str, Any]]:
        return [redis_bus.summarize_run(r) for r in self._get_active_map().values()]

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
    ) -> Dict[str, Any]:
        chat_id = chat["id"]
        if self.get_active_run(chat_id) is not None:
            raise RuntimeError("Bu sohbette zaten çalışan bir AGY görevi var.")

        run_id = uuid.uuid4().hex[:12]
        now = _now_iso()
        spec = {
            "run_id": run_id,
            "chat_id": chat_id,
            "prompt": prompt,
            "workspace": chat["workspace"],
            "model": chat.get("model"),
            "effort": chat.get("effort"),
            "mode": chat.get("mode") or "accept-edits",
            "attachments": attachments or [],
            "user_message_id": user_message_id,
            "agy_conversation_id": chat.get("agy_conversation_id"),
            "started_at": now,
        }

        # Pre-write initial Redis active entry so concurrent calls & immediate SSE connect see it
        initial_snap = {
            "type": "snapshot",
            "run_id": run_id,
            "chat_id": chat_id,
            "status": "running",
            "started_at": now,
            "elapsed_seconds": 0.0,
            "agy_conversation_id": chat.get("agy_conversation_id"),
            "tools_count": 0,
            "content": "",
            "thinking": "",
            "topics": [],
            "active_status": "AGY runner başlatılıyor...",
            "tool_calls": [],
            "steps": [],
            "usage": {},
            "error": None,
            "pid": None,
            "runner_pid": None,
            "heartbeat_ts": time.time(),
        }
        r = redis_bus.get_sync_redis()
        if r:
            try:
                redis_bus.set_active_run_sync(r, chat_id, initial_snap)
                redis_bus.publish_global_event_sync(
                    r,
                    {
                        "type": "chat_started",
                        "chat_id": chat_id,
                        "run_id": run_id,
                        "status": "running",
                        "active_status": initial_snap["active_status"],
                        "ts": now,
                    },
                )
            finally:
                try:
                    r.close()
                except Exception:
                    pass

        specs_dir = DATA_DIR / "runner_specs"
        specs_dir.mkdir(parents=True, exist_ok=True)
        RUNNER_LOGS_DIR.mkdir(parents=True, exist_ok=True)

        spec_path = specs_dir / f"{run_id}.json"
        spec_path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        try:
            os.chmod(spec_path, 0o600)
        except OSError:
            pass

        log_path = RUNNER_LOGS_DIR / "runner.log"
        env = _build_env(chat["workspace"])
        env["PYTHONPATH"] = str(APP_ROOT / "backend")

        with log_path.open("ab") as log_fh:
            proc = subprocess.Popen(
                [sys.executable, "-m", "app.agy_runner", str(spec_path)],
                cwd=str(APP_ROOT / "backend"),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log_fh,
                stderr=log_fh,
                start_new_session=True,
                close_fds=True,
            )

        initial_snap["runner_pid"] = proc.pid
        r2 = redis_bus.get_sync_redis()
        if r2:
            try:
                redis_bus.set_active_run_sync(r2, chat_id, initial_snap)
            finally:
                try:
                    r2.close()
                except Exception:
                    pass

        logger.info("Spawned detached AGY runner pid=%s chat=%s run=%s", proc.pid, chat_id, run_id)
        return initial_snap

    async def stop_run(self, chat_id: str) -> bool:
        entry = self.get_active_run(chat_id)
        if not entry:
            return False

        run_id = entry.get("run_id")
        r = redis_bus.get_sync_redis()
        if r and run_id:
            try:
                r.set(redis_bus.cancel_key(run_id), "1", ex=180)
            finally:
                try:
                    r.close()
                except Exception:
                    pass

        # Signal agy process group and/or runner process directly
        for pid_key in ("pid", "runner_pid"):
            pid = entry.get(pid_key)
            if pid and redis_bus.pid_alive(pid):
                try:
                    os.killpg(os.getpgid(int(pid)), signal.SIGTERM)
                except Exception:
                    try:
                        os.kill(int(pid), signal.SIGTERM)
                    except Exception:
                        pass

        # Wait briefly for clean exit, force SIGKILL if still alive
        for _ in range(15):
            await asyncio.sleep(0.25)
            cur = self.get_active_run(chat_id)
            if not cur or cur.get("run_id") != run_id:
                return True

        for pid_key in ("pid", "runner_pid"):
            pid = entry.get(pid_key)
            if pid and redis_bus.pid_alive(pid):
                try:
                    os.killpg(os.getpgid(int(pid)), signal.SIGKILL)
                except Exception:
                    try:
                        os.kill(int(pid), signal.SIGKILL)
                    except Exception:
                        pass
        return True

    async def subscribe(
        self,
        chat_id: str,
        is_disconnected: Optional[Callable[[], Awaitable[bool]]] = None,
    ) -> AsyncGenerator[Dict[str, Any], None]:
        aredis = redis_bus.get_async_redis()
        if not aredis:
            yield {"type": "idle", "chat_id": chat_id}
            return

        pubsub = aredis.pubsub()
        try:
            await pubsub.subscribe(redis_bus.chat_channel(chat_id))
            snap = self.get_active_run(chat_id)
            if not snap:
                yield {"type": "idle", "chat_id": chat_id}
                return

            yield snap
            if snap.get("status") not in ("running", "queued"):
                yield {
                    "type": "done",
                    "run_id": snap.get("run_id"),
                    "status": snap.get("status"),
                    "error": snap.get("error"),
                }
                return

            last_ping = time.monotonic()
            consecutive_err = 0
            while not self._is_shutting_down():
                if is_disconnected is not None:
                    try:
                        if await is_disconnected():
                            break
                    except Exception:
                        break
                try:
                    msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
                    consecutive_err = 0
                except asyncio.CancelledError:
                    break
                except Exception as exc:
                    consecutive_err += 1
                    logger.warning("Redis pubsub chat=%s error (%s): %s", chat_id, consecutive_err, exc)
                    if consecutive_err >= 5:
                        break
                    await asyncio.sleep(0.5)
                    try:
                        await pubsub.unsubscribe(redis_bus.chat_channel(chat_id))
                    except Exception:
                        pass
                    try:
                        await pubsub.subscribe(redis_bus.chat_channel(chat_id))
                        cur = self.get_active_run(chat_id)
                        if cur:
                            yield cur
                    except Exception:
                        pass
                    continue

                if msg and msg.get("type") == "message":
                    raw = msg.get("data")
                    try:
                        ev = json.loads(raw) if isinstance(raw, str) else raw
                    except Exception:
                        continue
                    yield ev
                    if ev.get("type") in ("done", "error"):
                        break
                    last_ping = time.monotonic()
                else:
                    if time.monotonic() - last_ping >= 5.0:
                        last_ping = time.monotonic()
                        cur = self.get_active_run(chat_id)
                        if not cur:
                            latest_msg = None
                            try:
                                msgs = db.list_messages(chat_id)
                                if msgs and msgs[-1].get("role") == "assistant":
                                    latest_msg = msgs[-1]
                            except Exception:
                                pass
                            done_ev: Dict[str, Any] = {"type": "done", "chat_id": chat_id, "status": "done"}
                            if latest_msg:
                                done_ev["message"] = latest_msg
                                done_ev["status"] = latest_msg.get("status") or "done"
                            yield done_ev
                            break
                        yield {
                            "type": "ping",
                            "ts": _now_iso(),
                            "status": cur.get("status"),
                            "active_status": cur.get("active_status"),
                            "elapsed_seconds": cur.get("elapsed_seconds"),
                            "steps_count": len(cur.get("steps") or []),
                            "content_len": len(cur.get("content") or ""),
                        }
        finally:
            try:
                await pubsub.unsubscribe(redis_bus.chat_channel(chat_id))
            except Exception:
                pass
            try:
                await pubsub.aclose()
            except Exception:
                pass
            try:
                await aredis.aclose()
            except Exception:
                pass

    async def subscribe_global(
        self,
        is_disconnected: Optional[Callable[[], Awaitable[bool]]] = None,
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """Global real-time status stream across ALL parallel chats via Redis Pub/Sub."""
        aredis = redis_bus.get_async_redis()
        if not aredis:
            yield {"type": "sync", "active_runs": [], "redis": False}
            return

        pubsub = aredis.pubsub()
        try:
            await pubsub.subscribe(redis_bus.GLOBAL_CHANNEL)
            yield {"type": "sync", "active_runs": self.list_active_run_summaries(), "redis": True}
            last_ping = time.monotonic()
            consecutive_err = 0
            while not self._is_shutting_down():
                if is_disconnected is not None:
                    try:
                        if await is_disconnected():
                            break
                    except Exception:
                        break
                try:
                    msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
                    consecutive_err = 0
                except asyncio.CancelledError:
                    break
                except Exception as exc:
                    consecutive_err += 1
                    logger.warning("Redis pubsub global error (%s): %s", consecutive_err, exc)
                    if consecutive_err >= 5:
                        break
                    await asyncio.sleep(0.5)
                    try:
                        await pubsub.subscribe(redis_bus.GLOBAL_CHANNEL)
                    except Exception:
                        pass
                    continue

                if msg and msg.get("type") == "message":
                    raw = msg.get("data")
                    try:
                        ev = json.loads(raw) if isinstance(raw, str) else raw
                    except Exception:
                        continue
                    yield ev
                    last_ping = time.monotonic()
                else:
                    if time.monotonic() - last_ping >= 10.0:
                        last_ping = time.monotonic()
                        yield {"type": "ping", "ts": _now_iso(), "active_count": len(self.list_active_runs())}
        finally:
            try:
                await pubsub.unsubscribe(redis_bus.GLOBAL_CHANNEL)
            except Exception:
                pass
            try:
                await pubsub.aclose()
            except Exception:
                pass
            try:
                await aredis.aclose()
            except Exception:
                pass

worker_manager = AGYWorkerManager()
