from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Dict, Iterator, List, Optional

from .config import DATA_DIR, DB_PATH, DEFAULT_WORKSPACE


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS chats (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                workspace TEXT NOT NULL,
                model TEXT,
                effort TEXT,
                mode TEXT NOT NULL DEFAULT 'accept-edits',
                agy_conversation_id TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
                role TEXT NOT NULL,
                content TEXT NOT NULL DEFAULT '',
                thinking TEXT NOT NULL DEFAULT '',
                tool_calls_json TEXT NOT NULL DEFAULT '[]',
                steps_json TEXT NOT NULL DEFAULT '[]',
                attachments_json TEXT NOT NULL DEFAULT '[]',
                usage_json TEXT NOT NULL DEFAULT '{}',
                duration_seconds REAL,
                status TEXT NOT NULL DEFAULT 'done',
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_messages_chat_id ON messages(chat_id, id);
            CREATE INDEX IF NOT EXISTS idx_chats_updated_at ON chats(updated_at DESC);
            """
        )
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(messages)").fetchall()}
        if "steps_json" not in cols:
            conn.execute("ALTER TABLE messages ADD COLUMN steps_json TEXT NOT NULL DEFAULT '[]'")
        if "attachments_json" not in cols:
            conn.execute("ALTER TABLE messages ADD COLUMN attachments_json TEXT NOT NULL DEFAULT '[]'")


def _row_to_chat(row: sqlite3.Row) -> Dict[str, Any]:
    keys = row.keys()
    return {
        "id": row["id"],
        "title": row["title"],
        "workspace": row["workspace"],
        "model": row["model"],
        "effort": row["effort"],
        "mode": row["mode"],
        "agy_conversation_id": row["agy_conversation_id"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "message_count": row["message_count"] if "message_count" in keys else 0,
        "last_preview": row["last_preview"] if "last_preview" in keys else "",
    }


def _row_to_message(row: sqlite3.Row) -> Dict[str, Any]:
    keys = row.keys()
    try:
        tool_calls = json.loads(row["tool_calls_json"] or "[]")
    except Exception:
        tool_calls = []
    try:
        steps = json.loads(row["steps_json"] or "[]") if "steps_json" in keys else []
    except Exception:
        steps = []
    try:
        attachments = json.loads(row["attachments_json"] or "[]") if "attachments_json" in keys else []
    except Exception:
        attachments = []
    try:
        usage = json.loads(row["usage_json"] or "{}")
    except Exception:
        usage = {}
    return {
        "id": row["id"],
        "chat_id": row["chat_id"],
        "role": row["role"],
        "content": row["content"],
        "thinking": row["thinking"],
        "tool_calls": tool_calls,
        "steps": steps,
        "attachments": attachments,
        "usage": usage,
        "duration_seconds": row["duration_seconds"],
        "status": row["status"],
        "created_at": row["created_at"],
    }


def list_chats(limit: int = 100) -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT c.*,
                   (SELECT COUNT(*) FROM messages m WHERE m.chat_id = c.id) AS message_count,
                   (SELECT substr(m.content, 1, 140) FROM messages m WHERE m.chat_id = c.id ORDER BY m.id DESC LIMIT 1) AS last_preview
            FROM chats c
            ORDER BY c.updated_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [_row_to_chat(r) for r in rows]


def get_chat(chat_id: str) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT c.*,
                   (SELECT COUNT(*) FROM messages m WHERE m.chat_id = c.id) AS message_count,
                   (SELECT substr(m.content, 1, 140) FROM messages m WHERE m.chat_id = c.id ORDER BY m.id DESC LIMIT 1) AS last_preview
            FROM chats c
            WHERE c.id = ?
            """,
            (chat_id,),
        ).fetchone()
        return _row_to_chat(row) if row else None


def create_chat(
    title: Optional[str] = None,
    workspace: Optional[str] = None,
    model: Optional[str] = None,
    effort: Optional[str] = None,
    mode: str = "accept-edits",
    agy_conversation_id: Optional[str] = None,
) -> Dict[str, Any]:
    chat_id = uuid.uuid4().hex[:12]
    now = _now_iso()
    clean_title = (title or "").strip() or "Yeni Sohbet"
    clean_ws = (workspace or "").strip() or DEFAULT_WORKSPACE
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO chats (id, title, workspace, model, effort, mode, agy_conversation_id, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (chat_id, clean_title, clean_ws, model or None, effort or None, mode or "accept-edits", agy_conversation_id or None, now, now),
        )
    return get_chat(chat_id)  # type: ignore[return-value]


def update_chat(chat_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
    allowed = {"title", "workspace", "model", "effort", "mode", "agy_conversation_id"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return get_chat(chat_id)
    updates["updated_at"] = _now_iso()
    cols = ", ".join(f"{k} = ?" for k in updates.keys())
    vals = list(updates.values()) + [chat_id]
    with get_conn() as conn:
        conn.execute(f"UPDATE chats SET {cols} WHERE id = ?", vals)
    return get_chat(chat_id)


def delete_chat(chat_id: str) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM chats WHERE id = ?", (chat_id,))
        return cur.rowcount > 0


def add_message(
    chat_id: str,
    role: str,
    content: str = "",
    thinking: str = "",
    tool_calls: Optional[List[Dict[str, Any]]] = None,
    steps: Optional[List[Dict[str, Any]]] = None,
    attachments: Optional[List[Dict[str, Any]]] = None,
    usage: Optional[Dict[str, Any]] = None,
    duration_seconds: Optional[float] = None,
    status: str = "done",
) -> Dict[str, Any]:
    now = _now_iso()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO messages (chat_id, role, content, thinking, tool_calls_json, steps_json, attachments_json, usage_json, duration_seconds, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                chat_id,
                role,
                content,
                thinking,
                json.dumps(tool_calls or [], ensure_ascii=False),
                json.dumps(steps or [], ensure_ascii=False),
                json.dumps(attachments or [], ensure_ascii=False),
                json.dumps(usage or {}, ensure_ascii=False),
                duration_seconds,
                status,
                now,
            ),
        )
        msg_id = cur.lastrowid
        conn.execute("UPDATE chats SET updated_at = ? WHERE id = ?", (now, chat_id))
        row = conn.execute("SELECT * FROM messages WHERE id = ?", (msg_id,)).fetchone()
        return _row_to_message(row)


def mark_message_attachments_cleaned(message_id: Optional[int]) -> None:
    if not message_id:
        return
    with get_conn() as conn:
        row = conn.execute("SELECT attachments_json FROM messages WHERE id = ?", (message_id,)).fetchone()
        if not row:
            return
        try:
            atts = json.loads(row["attachments_json"] or "[]")
        except Exception:
            return
        if not atts:
            return
        for a in atts:
            if isinstance(a, dict):
                a["cleaned"] = True
        conn.execute(
            "UPDATE messages SET attachments_json = ? WHERE id = ?",
            (json.dumps(atts, ensure_ascii=False), message_id),
        )


def list_messages(chat_id: str) -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM messages WHERE chat_id = ? ORDER BY id ASC",
            (chat_id,),
        ).fetchall()
        return [_row_to_message(r) for r in rows]
