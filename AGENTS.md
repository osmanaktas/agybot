# AGENTS.md — AGYBot

## Project Overview
AGYBot is an unofficial, self-hosted web bot & control panel for Google Antigravity CLI (`agy`).

## Architecture
- `backend/app/main.py` — FastAPI ASGI application served by Granian (Rust ASGI) on `127.0.0.1:8190`.
- `backend/app/agy_runner.py` — Detached restart-proof runner process (`start_new_session=True`) publishing live `stream-json` events and state snapshots to Redis and saving completed messages to SQLite WAL (`data/agybot.db`).
- `backend/app/agy_worker.py` — Redis Hash + Pub/Sub coordinator and SSE stream subscribers (`/api/chats/{id}/stream` and `/api/events`).
- `backend/app/redis_bus.py` — Redis connection helpers, PID liveness checks, and Pub/Sub channel helpers.
- `backend/app/agy_inspector.py` — Read-only inspector for `~/.gemini` skills, rules, MCP servers, plugins, permissions, and `AGENTS.md` project workspaces.
- `backend/app/uploads.py` — Chunked temporary image/video uploader with immediate post-evaluation deletion and TTL orphan sweeper.
- `backend/app/sudo_vault.py` — AES-256-GCM encrypted sudo password vault (`data/sudo_vault.enc`, `0600`) with transparent root-verified `SUDO_ASKPASS` wrapper (`data/sudo_bin/`) for automatic `sudo` inside AGY sessions.
- `frontend/` — Vue 3 + Vite SPA (`npm run build` outputs `frontend/dist`).

## Operational Rules
- Never commit `.env`, `data/`, `backend/.venv/`, `frontend/node_modules/`, or `frontend/dist/`.
- Keep `KillMode=process` in `agybot-backend.service` so backend restarts never terminate active detached `agy` sessions.
- After code changes, run `./restart.sh` to rebuild `frontend/dist` and restart `agybot-backend.service`.
