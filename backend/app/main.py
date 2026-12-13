from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from . import agy_inspector, db, redis_bus, sudo_vault, uploads
from .agy_worker import worker_manager
from .auth import create_access_token, require_auth, verify_password
from .config import DEFAULT_WORKSPACE, JWT_ISSUER, LINUX_USER, MAX_CONCURRENT_RUNS, MAX_UPLOAD_MB, get_cors_origins, validate_workspace

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s")
logger = logging.getLogger("agybot.api")


async def _periodic_upload_sweeper() -> None:
    while True:
        await asyncio.sleep(900)
        try:
            uploads.sweep_expired_uploads()
        except Exception:
            pass


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init_db()
    uploads.sweep_expired_uploads()
    try:
        sudo_vault.ensure_sudo_helpers()
        sudo_vault.install_log_redaction_filter()
    except Exception as exc:
        logger.warning("Failed to initialize sudo helper scripts: %s", exc)
    worker_manager.reset_shutdown()
    sweeper = asyncio.create_task(_periodic_upload_sweeper())
    logger.info("AGYBot backend initialized (Granian ASGI)")
    try:
        yield
    finally:
        worker_manager.signal_shutdown()
        sweeper.cancel()


app = FastAPI(title="AGYBot Control Panel API", version="1.7.2", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_cors_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class LoginRequest(BaseModel):
    password: str = Field(..., min_length=1, max_length=256)


class SudoPasswordRequest(BaseModel):
    password: str = Field(..., min_length=1, max_length=512)
    verify: bool = Field(default=True)


class CreateChatRequest(BaseModel):
    title: Optional[str] = Field(default=None, max_length=160)
    workspace: Optional[str] = Field(default=None, max_length=300)
    model: Optional[str] = Field(default=None, max_length=120)
    effort: Optional[str] = Field(default=None, max_length=32)
    mode: str = Field(default="accept-edits", pattern="^(accept-edits|auto|plan)$")
    agy_conversation_id: Optional[str] = Field(default=None, max_length=80)


class UpdateChatRequest(BaseModel):
    title: Optional[str] = Field(default=None, max_length=160)
    workspace: Optional[str] = Field(default=None, max_length=300)
    model: Optional[str] = Field(default=None, max_length=120)
    effort: Optional[str] = Field(default=None, max_length=32)
    mode: Optional[str] = Field(default=None, pattern="^(accept-edits|auto|plan)$")


class SendMessageRequest(BaseModel):
    prompt: str = Field(default="", max_length=50000)
    upload_ids: List[str] = Field(default_factory=list, max_length=20)
    model: Optional[str] = Field(default=None, max_length=120)
    effort: Optional[str] = Field(default=None, max_length=32)
    mode: Optional[str] = Field(default=None, pattern="^(accept-edits|auto|plan)$")


@app.get("/health")
@app.get("/api/health")
async def health() -> Dict[str, Any]:
    rhealth = redis_bus.check_redis_health()
    return {
        "status": "ok",
        "service": JWT_ISSUER,
        "engine": "granian-rust-asgi",
        "redis_connected": rhealth.get("connected", False),
        "active_runs": len(worker_manager.list_active_runs()),
    }


SSE_HEADERS = {
    "Cache-Control": "no-cache, no-store, no-transform, must-revalidate",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
    "Content-Encoding": "identity",
}


@app.get("/api/events")
async def global_events(
    request: Request,
    _user: Dict[str, Any] = Depends(require_auth),
) -> StreamingResponse:
    async def _gen():
        yield ": connected\n\n"
        async for ev in worker_manager.subscribe_global(is_disconnected=request.is_disconnected):
            yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


@app.post("/api/auth/login")
async def login(body: LoginRequest) -> Dict[str, Any]:
    if not verify_password(body.password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Şifre hatalı.")
    token, expires_at = create_access_token(LINUX_USER)
    return {"token": token, "expires_at": expires_at, "user": LINUX_USER}


@app.get("/api/auth/me")
async def auth_me(user: Dict[str, Any] = Depends(require_auth)) -> Dict[str, Any]:
    return {"user": user.get("sub", LINUX_USER), "exp": user.get("exp")}


@app.get("/api/security/sudo")
async def get_sudo_vault_status(_user: Dict[str, Any] = Depends(require_auth)) -> Dict[str, Any]:
    return {"sudo_vault": sudo_vault.get_status()}


@app.post("/api/security/sudo")
async def save_sudo_vault_password(
    body: SudoPasswordRequest,
    _user: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    try:
        st = await asyncio.to_thread(sudo_vault.save_sudo_password, body.password, body.verify)
    except ValueError as exc:
        code = str(exc)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=code) from exc
    return {"saved": True, "sudo_vault": st}


@app.post("/api/security/sudo/test")
async def test_sudo_vault_password(_user: Dict[str, Any] = Depends(require_auth)) -> Dict[str, Any]:
    ok, reason = await asyncio.to_thread(sudo_vault.test_stored_password)
    return {"ok": ok, "reason": reason, "sudo_vault": sudo_vault.get_status()}


@app.delete("/api/security/sudo")
async def delete_sudo_vault_password(_user: Dict[str, Any] = Depends(require_auth)) -> Dict[str, Any]:
    st = await asyncio.to_thread(sudo_vault.delete_sudo_password)
    return {"deleted": True, "sudo_vault": st}


@app.post("/api/uploads")
async def upload_temp_media(
    file: UploadFile = File(...),
    _user: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    uploads.sweep_expired_uploads()
    meta = await uploads.save_temp_upload(file)
    return {"upload": meta, "max_upload_mb": MAX_UPLOAD_MB}


@app.delete("/api/uploads/{upload_id}")
async def remove_temp_media(
    upload_id: str,
    _user: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    deleted = uploads.delete_upload(upload_id)
    return {"deleted": deleted, "upload_id": upload_id}


@app.get("/api/uploads/stats")
async def temp_media_stats(_user: Dict[str, Any] = Depends(require_auth)) -> Dict[str, Any]:
    return uploads.get_temp_stats()


@app.get("/api/agent/overview")
async def agent_overview(
    workspace: Optional[str] = Query(default=None),
    _user: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    try:
        ws = validate_workspace(workspace or DEFAULT_WORKSPACE)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    version = await worker_manager.get_version()
    settings = agy_inspector.get_agy_settings_and_auth()
    mcp_plugins = agy_inspector.get_mcp_and_plugins()
    skills = agy_inspector.list_skills(ws)
    rules = agy_inspector.list_instructions_and_rules(ws)
    metrics = agy_inspector.get_system_metrics()
    workspaces = agy_inspector.list_workspaces()

    return {
        "agy_version": version,
        "workspace": ws,
        "default_workspace": DEFAULT_WORKSPACE,
        "max_upload_mb": MAX_UPLOAD_MB,
        "max_concurrent_runs": MAX_CONCURRENT_RUNS,
        "redis": redis_bus.check_redis_health(),
        "sudo_vault": sudo_vault.get_status(),
        "temp_uploads": uploads.get_temp_stats(),
        "settings": settings,
        "mcp_servers": mcp_plugins["mcp_servers"],
        "plugins": mcp_plugins["plugins"],
        "cached_mcp_tools": mcp_plugins["cached_mcp_tools"],
        "skills_count": len(skills),
        "rules_count": len(rules),
        "system": metrics,
        "active_runs": worker_manager.list_active_runs(),
        "workspaces": workspaces,
    }


@app.get("/api/agent/usage")
async def agent_usage(
    refresh: bool = Query(default=False),
    _user: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    return await worker_manager.get_usage(refresh=refresh)


@app.get("/api/agent/models")
async def agent_models(
    refresh: bool = Query(default=False),
    _user: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    models = await worker_manager.get_models(refresh=refresh)
    settings = agy_inspector.get_agy_settings_and_auth()
    return {"models": models, "active_model": settings["active_model"]}


@app.get("/api/agent/skills")
async def agent_skills(
    workspace: Optional[str] = Query(default=None),
    _user: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    try:
        ws = validate_workspace(workspace or DEFAULT_WORKSPACE)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    skills = agy_inspector.list_skills(ws)
    return {"workspace": ws, "count": len(skills), "skills": skills}


@app.get("/api/agent/skills/{skill_id}")
async def agent_skill_detail(
    skill_id: str,
    workspace: Optional[str] = Query(default=None),
    _user: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    try:
        ws = validate_workspace(workspace or DEFAULT_WORKSPACE)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    skill = agy_inspector.read_skill_by_id(skill_id, ws)
    if not skill:
        raise HTTPException(status_code=404, detail="Skill bulunamadı.")
    return skill


@app.get("/api/agent/rules")
async def agent_rules(
    workspace: Optional[str] = Query(default=None),
    _user: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    try:
        ws = validate_workspace(workspace or DEFAULT_WORKSPACE)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    rules = agy_inspector.list_instructions_and_rules(ws)
    return {"workspace": ws, "count": len(rules), "rules": rules}


@app.get("/api/agent/native-conversations")
async def agent_native_conversations(
    limit: int = Query(default=30, ge=1, le=100),
    include_auto: bool = Query(default=False),
    _user: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    items = await worker_manager.list_native_conversations(limit=limit, include_auto=include_auto)
    return {"count": len(items), "conversations": items}


@app.get("/api/chats")
async def list_chats(_user: Dict[str, Any] = Depends(require_auth)) -> Dict[str, Any]:
    chats = db.list_chats()
    active_map = {r["chat_id"]: r for r in worker_manager.list_active_runs()}
    for c in chats:
        run = active_map.get(c["id"])
        c["is_running"] = run is not None
        c["run_status"] = run.get("status") if run else None
        c["active_status"] = run.get("active_status") if run else None
    return {"chats": chats, "active_count": len(active_map)}


@app.post("/api/chats")
async def create_chat(
    body: CreateChatRequest,
    _user: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    try:
        ws = validate_workspace(body.workspace or DEFAULT_WORKSPACE)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    chat = db.create_chat(
        title=body.title,
        workspace=ws,
        model=body.model,
        effort=body.effort,
        mode=body.mode,
        agy_conversation_id=body.agy_conversation_id,
    )
    chat["is_running"] = False
    return {"chat": chat}


@app.get("/api/chats/{chat_id}")
async def get_chat(
    chat_id: str,
    _user: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    chat = db.get_chat(chat_id)
    if not chat:
        raise HTTPException(status_code=404, detail="Sohbet bulunamadı.")
    messages = db.list_messages(chat_id)
    run = worker_manager.get_active_run(chat_id)
    chat["is_running"] = run is not None
    chat["run_status"] = run.get("status") if run else None
    chat["active_status"] = run.get("active_status") if run else None
    brain_files = agy_inspector.list_brain_files(chat.get("agy_conversation_id"))
    return {
        "chat": chat,
        "messages": messages,
        "active_run": run,
        "brain_files": brain_files,
    }


@app.patch("/api/chats/{chat_id}")
async def patch_chat(
    chat_id: str,
    body: UpdateChatRequest,
    _user: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    chat = db.get_chat(chat_id)
    if not chat:
        raise HTTPException(status_code=404, detail="Sohbet bulunamadı.")
    updates: Dict[str, Any] = {}
    if body.title is not None:
        updates["title"] = body.title.strip() or chat["title"]
    if body.workspace is not None:
        try:
            updates["workspace"] = validate_workspace(body.workspace)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if body.model is not None:
        updates["model"] = body.model.strip() or None
    if body.effort is not None:
        updates["effort"] = body.effort.strip() or None
    if body.mode is not None:
        updates["mode"] = body.mode
    updated = db.update_chat(chat_id, **updates)
    if updated:
        updated["is_running"] = worker_manager.get_active_run(chat_id) is not None
    return {"chat": updated}


@app.delete("/api/chats/{chat_id}")
async def delete_chat(
    chat_id: str,
    _user: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    chat = db.get_chat(chat_id)
    if not chat:
        raise HTTPException(status_code=404, detail="Sohbet bulunamadı.")
    await worker_manager.stop_run(chat_id)
    db.delete_chat(chat_id)
    return {"deleted": True, "chat_id": chat_id}


@app.post("/api/chats/{chat_id}/messages")
async def send_message(
    chat_id: str,
    body: SendMessageRequest,
    _user: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    chat = db.get_chat(chat_id)
    if not chat:
        raise HTTPException(status_code=404, detail="Sohbet bulunamadı.")
    if worker_manager.get_active_run(chat_id) is not None:
        raise HTTPException(status_code=409, detail="Bu sohbette zaten çalışan bir AGY görevi var.")

    resolved_atts = uploads.resolve_uploads(body.upload_ids) if body.upload_ids else []
    prompt_text = body.prompt.strip()
    if not prompt_text and not resolved_atts:
        raise HTTPException(status_code=400, detail="Mesaj veya dosya gerekli.")
    if not prompt_text:
        prompt_text = "Ekli dosyaları incele ve ayrıntılı analiz et."

    updates: Dict[str, Any] = {}
    if body.model is not None:
        updates["model"] = body.model.strip() or None
    if body.effort is not None:
        updates["effort"] = body.effort.strip() or None
    if body.mode is not None:
        updates["mode"] = body.mode
    if chat["title"] == "Yeni Sohbet":
        clean_title = prompt_text.splitlines()[0][:64]
        updates["title"] = clean_title or "Dosya İnceleme"
    if updates:
        chat = db.update_chat(chat_id, **updates) or chat

    public_atts = [
        {
            "id": a["id"],
            "name": a["name"],
            "media_type": a["media_type"],
            "mime": a["mime"],
            "size_bytes": a["size_bytes"],
            "cleaned": False,
        }
        for a in resolved_atts
    ]
    user_msg = db.add_message(
        chat_id=chat_id,
        role="user",
        content=prompt_text,
        attachments=public_atts,
    )
    try:
        run = worker_manager.start_run(
            chat,
            prompt_text,
            attachments=resolved_atts,
            user_message_id=user_msg["id"],
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    chat["is_running"] = True
    return {"chat": chat, "user_message": user_msg, "run_id": run["run_id"]}


@app.get("/api/chats/{chat_id}/stream")
async def stream_chat(
    chat_id: str,
    request: Request,
    _user: Dict[str, Any] = Depends(require_auth),
) -> StreamingResponse:
    chat = db.get_chat(chat_id)
    if not chat:
        raise HTTPException(status_code=404, detail="Sohbet bulunamadı.")

    async def _gen():
        yield ": connected\n\n"
        async for ev in worker_manager.subscribe(chat_id, is_disconnected=request.is_disconnected):
            payload = json.dumps(ev, ensure_ascii=False)
            yield f"data: {payload}\n\n"

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


@app.post("/api/chats/{chat_id}/stop")
async def stop_chat(
    chat_id: str,
    _user: Dict[str, Any] = Depends(require_auth),
) -> Dict[str, Any]:
    stopped = await worker_manager.stop_run(chat_id)
    return {"stopped": stopped, "chat_id": chat_id}
