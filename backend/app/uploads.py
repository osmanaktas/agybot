from __future__ import annotations

import json
import logging
import mimetypes
import re
import shutil
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from fastapi import HTTPException, UploadFile

from .config import MAX_UPLOAD_MB, TMP_UPLOAD_DIR, TMP_UPLOAD_TTL_MINUTES

logger = logging.getLogger("agybot.uploads")

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".heic", ".avif", ".svg"}
VIDEO_EXTS = {".mp4", ".webm", ".mov", ".m4v", ".mkv", ".avi", ".3gp"}
PDF_EXTS = {".pdf"}
DOC_EXTS = {
    # Documents, spreadsheets, presentations
    ".txt", ".md", ".markdown", ".rst", ".rtf", ".csv", ".tsv",
    ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".ods", ".odp", ".epub", ".tex",
    # Structured data, configs, logs
    ".json", ".jsonl", ".ndjson", ".yaml", ".yml", ".toml", ".xml", ".ini", ".cfg", ".conf",
    ".env", ".log", ".properties", ".ics", ".vcf", ".diff", ".patch",
    # Web & source code
    ".html", ".htm", ".css", ".scss", ".less", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx",
    ".vue", ".svelte", ".py", ".rb", ".php", ".go", ".rs", ".java", ".kt", ".swift",
    ".c", ".cc", ".cpp", ".h", ".hpp", ".cs", ".sql", ".sh", ".bash", ".zsh", ".ps1",
    ".graphql", ".proto", ".tf", ".hcl",
}
ALLOWED_EXTS = IMAGE_EXTS | VIDEO_EXTS | PDF_EXTS | DOC_EXTS
BLOCKED_EXTS = {
    ".exe", ".dll", ".so", ".dylib", ".msi", ".dmg", ".iso", ".apk", ".deb", ".rpm",
    ".com", ".bat", ".cmd", ".bin", ".img",
}
ALLOWED_DOC_MIMES = {
    "application/pdf",
    "application/json",
    "application/ld+json",
    "application/xml",
    "application/rtf",
    "application/javascript",
    "application/x-javascript",
    "application/typescript",
    "application/x-yaml",
    "application/yaml",
    "application/toml",
    "application/sql",
    "application/x-sh",
    "application/msword",
    "application/vnd.ms-excel",
    "application/vnd.ms-powerpoint",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/vnd.oasis.opendocument.text",
    "application/vnd.oasis.opendocument.spreadsheet",
    "application/epub+zip",
}

UPLOAD_ID_RE = re.compile(r"^[0-9a-f]{16}$")
CHUNK_SIZE = 1024 * 1024  # 1 MiB streaming chunks


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_filename(raw: str, fallback_ext: str = ".txt") -> str:
    base = Path(raw or "file").name
    clean = re.sub(r"[^A-Za-z0-9._-]", "_", base).strip("._")
    if not clean:
        clean = f"file{fallback_ext}"
    if len(clean) > 100:
        stem = Path(clean).stem[:80]
        ext = Path(clean).suffix[:16]
        clean = f"{stem}{ext}"
    return clean


def _classify_upload(filename: str, content_type: str) -> tuple[str, str]:
    ext = Path(filename or "").suffix.lower()
    mime = (content_type or "").split(";")[0].strip().lower()
    if not mime or mime == "application/octet-stream":
        guessed, _ = mimetypes.guess_type(filename or "")
        if guessed:
            mime = guessed.lower()

    if ext in BLOCKED_EXTS:
        raise HTTPException(
            status_code=400,
            detail="Çalıştırılabilir veya ikili sistem dosyaları yüklenemez / Executable binaries are not allowed.",
        )

    if ext in IMAGE_EXTS or mime.startswith("image/"):
        return "image", mime or "image/jpeg"
    if ext in VIDEO_EXTS or mime.startswith("video/"):
        return "video", mime or "video/mp4"
    if ext in PDF_EXTS or mime == "application/pdf":
        return "pdf", "application/pdf"
    if ext in DOC_EXTS or mime.startswith("text/") or mime in ALLOWED_DOC_MIMES:
        return "document", mime or "text/plain"

    raise HTTPException(
        status_code=400,
        detail=(
            "Desteklenmeyen dosya türü. Resim, video, PDF, belge (DOCX, XLSX, TXT, MD, CSV, JSON, YAML, XML, LOG) "
            "ve kaynak kod dosyaları desteklenir."
        ),
    )


async def save_temp_upload(file: UploadFile) -> Dict[str, Any]:
    """Streams an uploaded image, video, PDF, or readable document to a temporary isolated directory."""
    TMP_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    orig_name = file.filename or "upload"
    media_type, mime = _classify_upload(orig_name, file.content_type or "")

    fallback_ext = {
        "image": ".jpg",
        "video": ".mp4",
        "pdf": ".pdf",
        "document": ".txt",
    }.get(media_type, ".txt")

    safe_name = _safe_filename(orig_name, fallback_ext)
    ext_lower = Path(safe_name).suffix.lower()
    if not ext_lower or ext_lower in BLOCKED_EXTS:
        safe_name = f"{safe_name}{fallback_ext}"

    upload_id = uuid.uuid4().hex[:16]
    slot_dir = (TMP_UPLOAD_DIR / upload_id).resolve()
    slot_dir.mkdir(parents=True, exist_ok=True)
    target_path = slot_dir / safe_name

    max_bytes = MAX_UPLOAD_MB * 1024 * 1024
    total_bytes = 0
    try:
        with target_path.open("wb") as out:
            while True:
                chunk = await file.read(CHUNK_SIZE)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail=f"Dosya boyutu çok büyük (en fazla {MAX_UPLOAD_MB} MB).",
                    )
                out.write(chunk)
        if total_bytes == 0:
            raise HTTPException(status_code=400, detail="Boş dosya yüklenemez.")

        meta = {
            "id": upload_id,
            "name": safe_name,
            "original_name": orig_name[:140],
            "media_type": media_type,
            "mime": mime,
            "size_bytes": total_bytes,
            "path": str(target_path),
            "created_at": _now_iso(),
            "cleaned": False,
        }
        (slot_dir / ".meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        logger.info("Saved temp upload id=%s type=%s size=%dB path=%s", upload_id, media_type, total_bytes, target_path)
        return _public_meta(meta)
    except Exception:
        shutil.rmtree(slot_dir, ignore_errors=True)
        raise
    finally:
        await file.close()


def _public_meta(meta: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": meta["id"],
        "name": meta["name"],
        "media_type": meta["media_type"],
        "mime": meta["mime"],
        "size_bytes": meta["size_bytes"],
        "created_at": meta["created_at"],
        "cleaned": bool(meta.get("cleaned", False)),
    }


def resolve_uploads(upload_ids: List[str]) -> List[Dict[str, Any]]:
    """Loads full metadata (including server path) for validated pending uploads."""
    resolved: List[Dict[str, Any]] = []
    seen: set[str] = set()
    base = TMP_UPLOAD_DIR.resolve()
    for uid in upload_ids:
        uid = (uid or "").strip()
        if not uid or uid in seen:
            continue
        if not UPLOAD_ID_RE.fullmatch(uid):
            raise HTTPException(status_code=400, detail=f"Geçersiz dosya kimliği: {uid}")
        seen.add(uid)
        slot_dir = (base / uid).resolve()
        try:
            slot_dir.relative_to(base)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Geçersiz dosya yolu.") from exc
        meta_file = slot_dir / ".meta.json"
        if not meta_file.exists():
            raise HTTPException(status_code=404, detail=f"Geçici dosya bulunamadı veya süresi doldu ({uid}).")
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        fpath = Path(meta["path"]).resolve()
        try:
            fpath.relative_to(slot_dir)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Geçersiz dosya yolu.") from exc
        if not fpath.exists():
            raise HTTPException(status_code=404, detail=f"Geçici dosya eksik ({uid}).")
        resolved.append(meta)
    return resolved


def delete_upload(upload_id: str) -> bool:
    if not UPLOAD_ID_RE.fullmatch(upload_id or ""):
        return False
    base = TMP_UPLOAD_DIR.resolve()
    slot_dir = (base / upload_id).resolve()
    try:
        slot_dir.relative_to(base)
    except ValueError:
        return False
    if not slot_dir.exists():
        return False
    shutil.rmtree(slot_dir, ignore_errors=True)
    logger.info("Deleted temp upload id=%s", upload_id)
    return True


def delete_uploads(upload_ids: List[str]) -> int:
    count = 0
    for uid in upload_ids:
        if delete_upload(uid):
            count += 1
    return count


def sweep_expired_uploads(ttl_minutes: int = TMP_UPLOAD_TTL_MINUTES) -> int:
    """Removes abandoned temporary upload folders older than ttl_minutes."""
    if not TMP_UPLOAD_DIR.exists():
        return 0
    cutoff = time.time() - max(5, ttl_minutes) * 60
    removed = 0
    for entry in TMP_UPLOAD_DIR.iterdir():
        if not entry.is_dir():
            continue
        try:
            if entry.stat().st_mtime < cutoff:
                shutil.rmtree(entry, ignore_errors=True)
                removed += 1
        except OSError:
            continue
    if removed:
        logger.info("Swept %d expired temp upload folders", removed)
    return removed


def get_temp_stats() -> Dict[str, Any]:
    if not TMP_UPLOAD_DIR.exists():
        return {"count": 0, "total_bytes": 0, "dir": str(TMP_UPLOAD_DIR)}
    count = 0
    total_bytes = 0
    for entry in TMP_UPLOAD_DIR.iterdir():
        if not entry.is_dir():
            continue
        count += 1
        for f in entry.rglob("*"):
            if f.is_file():
                try:
                    total_bytes += f.stat().st_size
                except OSError:
                    pass
    return {"count": count, "total_bytes": total_bytes, "dir": str(TMP_UPLOAD_DIR)}
