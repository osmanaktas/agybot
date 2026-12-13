from __future__ import annotations

import json
import logging
import os
import time
from typing import Any, Dict, List, Optional

import redis
import redis.asyncio as aioredis

from .config import REDIS_URL

logger = logging.getLogger("agybot.redis")

ACTIVE_RUNS_HASH = "agybot:active_runs"
CHAT_CHANNEL_PREFIX = "agybot:chat:"
GLOBAL_CHANNEL = "agybot:global"
CANCEL_KEY_PREFIX = "agybot:cancel:"


def chat_channel(chat_id: str) -> str:
    return f"{CHAT_CHANNEL_PREFIX}{chat_id}"


def cancel_key(run_id: str) -> str:
    return f"{CANCEL_KEY_PREFIX}{run_id}"


def pid_alive(pid: Any) -> bool:
    try:
        p = int(pid)
        if p <= 0:
            return False
        os.kill(p, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except Exception:
        return False


def get_sync_redis() -> Optional[redis.Redis]:
    if not REDIS_URL:
        return None
    try:
        client = redis.from_url(REDIS_URL, decode_responses=True, socket_connect_timeout=2, socket_timeout=5)
        client.ping()
        return client
    except Exception as exc:
        logger.warning("Redis unavailable (%s): %s", REDIS_URL, exc)
        return None


def get_async_redis() -> Optional[aioredis.Redis]:
    if not REDIS_URL:
        return None
    # Pub/Sub connections stay idle between events; never set a short socket_timeout.
    return aioredis.from_url(
        REDIS_URL,
        decode_responses=True,
        socket_connect_timeout=3,
        socket_timeout=None,
        socket_keepalive=True,
        health_check_interval=30,
    )


def summarize_run(entry: Dict[str, Any]) -> Dict[str, Any]:
    """Return lightweight run metadata without heavy steps/thinking/content payloads."""
    steps = entry.get("steps")
    return {
        "chat_id": entry.get("chat_id"),
        "run_id": entry.get("run_id"),
        "status": entry.get("status"),
        "active_status": entry.get("active_status"),
        "started_at": entry.get("started_at"),
        "elapsed_seconds": entry.get("elapsed_seconds"),
        "steps_count": len(steps) if isinstance(steps, list) else int(entry.get("steps_count") or 0),
        "tools_count": entry.get("tools_count") or 0,
        "agy_conversation_id": entry.get("agy_conversation_id"),
        "pid": entry.get("pid"),
        "runner_pid": entry.get("runner_pid"),
    }


def check_redis_health() -> Dict[str, Any]:
    if not REDIS_URL:
        return {"enabled": False, "connected": False, "url": ""}
    client = get_sync_redis()
    if not client:
        return {"enabled": True, "connected": False, "url": _mask_redis_url(REDIS_URL)}
    try:
        info = client.info("server")
        active = client.hlen(ACTIVE_RUNS_HASH)
        client.close()
        return {
            "enabled": True,
            "connected": True,
            "version": info.get("redis_version", ""),
            "active_runs_in_redis": active,
            "url": _mask_redis_url(REDIS_URL),
        }
    except Exception as exc:
        return {"enabled": True, "connected": False, "error": str(exc)[:120], "url": _mask_redis_url(REDIS_URL)}


def _mask_redis_url(url: str) -> str:
    if "@" in url:
        scheme, rest = url.split("://", 1)
        return f"{scheme}://***@{rest.split('@', 1)[1]}"
    return url


def is_run_entry_alive(entry: Dict[str, Any]) -> bool:
    if not isinstance(entry, dict):
        return False
    if entry.get("status") not in ("running", "queued"):
        return False
    rpid = entry.get("runner_pid")
    apid = entry.get("pid")
    if rpid and pid_alive(rpid):
        return True
    if apid and pid_alive(apid):
        return True
    # Short startup grace window (5s) before runner writes PID
    hb = float(entry.get("heartbeat_ts") or 0)
    if hb and (time.time() - hb) < 5.0:
        return True
    return False


def load_active_runs_sync(client: redis.Redis) -> Dict[str, Dict[str, Any]]:
    raw_map = client.hgetall(ACTIVE_RUNS_HASH) or {}
    alive: Dict[str, Dict[str, Any]] = {}
    stale_keys: List[str] = []
    for cid, raw in raw_map.items():
        try:
            entry = json.loads(raw)
        except Exception:
            stale_keys.append(cid)
            continue
        if is_run_entry_alive(entry):
            alive[cid] = entry
        else:
            stale_keys.append(cid)
    if stale_keys:
        try:
            client.hdel(ACTIVE_RUNS_HASH, *stale_keys)
        except Exception:
            pass
    return alive


def set_active_run_sync(client: Optional[redis.Redis], chat_id: str, snapshot: Dict[str, Any]) -> None:
    if not client:
        return
    try:
        snapshot["heartbeat_ts"] = time.time()
        client.hset(ACTIVE_RUNS_HASH, chat_id, json.dumps(snapshot, ensure_ascii=False))
    except Exception as exc:
        logger.debug("Redis hset failed: %s", exc)


def remove_active_run_sync(client: Optional[redis.Redis], chat_id: str, run_id: Optional[str] = None) -> None:
    if not client:
        return
    try:
        if run_id:
            raw = client.hget(ACTIVE_RUNS_HASH, chat_id)
            if raw:
                cur = json.loads(raw)
                if cur.get("run_id") != run_id:
                    return
        client.hdel(ACTIVE_RUNS_HASH, chat_id)
    except Exception as exc:
        logger.debug("Redis hdel failed: %s", exc)


def publish_chat_event_sync(client: Optional[redis.Redis], chat_id: str, event: Dict[str, Any]) -> None:
    if not client:
        return
    try:
        client.publish(chat_channel(chat_id), json.dumps(event, ensure_ascii=False))
    except Exception as exc:
        logger.debug("Redis publish chat failed: %s", exc)


def publish_global_event_sync(client: Optional[redis.Redis], event: Dict[str, Any]) -> None:
    if not client:
        return
    try:
        client.publish(GLOBAL_CHANNEL, json.dumps(event, ensure_ascii=False))
    except Exception as exc:
        logger.debug("Redis publish global failed: %s", exc)
