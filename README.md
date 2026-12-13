<p align="center">
  <img src="frontend/public/favicon.svg" alt="AGYBot Logo" width="84" height="84" />
</p>

<h1 align="center">AGYBot</h1>

<p align="center">
  <strong>Unofficial Self-Hosted Web Bot &amp; Remote Control Panel for Google Antigravity CLI (<code>agy</code>)</strong>
</p>

<p align="center">
  Run persistent AI coding sessions directly on your Linux VPS or home server from any phone or desktop browser — powered by your existing unmodified <code>agy</code> CLI, <strong>Vue 3 + Vite</strong>, <strong>FastAPI</strong>, and <strong>Granian (Rust ASGI)</strong>.
</p>

<p align="center">
  <a href="#features">Features</a> ·
  <a href="#quick-start">Quick Start</a> ·
  <a href="#environment-variables-env">Configuration (.env)</a> ·
  <a href="#self-hosting-on-your-own-domain-cloudflare--nginx--systemd">Cloudflare &amp; Nginx</a> ·
  <a href="#license">GPL-3.0 License</a>
</p>

---

> **Disclaimer:** AGYBot is an **unofficial, independent, community open-source project** licensed under **GNU GPL v3.0** (100% free & open source). It is not affiliated with or endorsed by Google. AGYBot strictly wraps the official, unmodified `agy` CLI (`--output-format stream-json` & `--conversation`), never extracts OAuth tokens, never calls private endpoints directly, and never pools accounts.

---

## Why AGYBot?

Want a **GrokBot / OpenBot-style remote AI coding workspace** on your own domain without heavy Electron/Xvfb containers or commercial licensing restrictions?

- **Uses your already-authenticated `agy` CLI directly** — zero second OAuth setup, works seamlessly with your Google AI Pro / Google AI Ultra plan (`Gemini 4 Neon`, `Gemini 4 Carbon`, `Gemini 4 Hydrogen`, Claude/GPT pools).
- **Ultra-lightweight (~35 MB RAM idle)** — Rust-powered **Granian ASGI** + SQLite WAL + Vue 3 SPA (~74 KB gzip). Zero Electron/Chromium overhead when idle.
- **Multi-Chat & Restart-Proof Persistence (Redis + Detached Runners):** Run multiple chats in parallel across projects. Each `agy` turn executes in its own detached OS process synced via **Redis Hash + Pub/Sub** and saved to SQLite WAL — closing your phone, locking your screen, switching chats, or even **restarting the backend service** (`KillMode=process`) never interrupts running tasks!
- **Auto-Discovered `AGENTS.md` Workspaces:** Automatically lists project folders inside your home directory that contain an `AGENTS.md` file (clean, focused project picker without clutter).
- **Real-Time Thinking Topic Headings & Interactive `+`/`-` Execution Tree (`Ctrl+O`)** — Watch live thinking topics as they happen and expand any step (`thinking`, `tool`, `parameters`, `output`, `duration`) right inside the chat stream.
- **100% Self-Hosted on Your Own Domain** — Includes ready-to-use **Cloudflare DNS**, **Nginx SSE reverse proxy**, **Let's Encrypt SSL**, and **systemd** templates.

---

## Features

- **Real-Time Self-Healing `stream-json` SSE Worker:** Streams tokens, live tool calls (`ACTIVE` → `DONE` with parameters, outputs, and duration), and thinking topic headings with automatic SSE reconnection, 18s stale-stream watchdog, tab/screen resume sync (`visibilitychange`/`online`), REST fallback safety net, and Cloudflare `no-transform` headers.
- **Interactive Execution Tree (`Show Details` / `Ctrl+O`):** Toggle compact vs. full tree view globally with `Ctrl+O` or per-message with `+` / `−` buttons directly inside chat.
- **Multi-File Document, PDF, Image & Video Analysis (Auto-Cleaned Temp Storage):** Attach up to 20 files per message — images, videos, **PDFs**, Office documents (`DOCX`, `XLSX`, `PPTX`), text/Markdown, structured data (`CSV`, `JSON`, `YAML`, `XML`, `LOG`), and source code — with live `0–100%` upload progress bars. Files stream to a temporary folder, are passed to `agy` via `--add-dir`, and are **automatically deleted from disk the instant `agy` finishes evaluating them** (plus a 60-minute orphan TTL sweeper).
- **Full Session Management & Dedicated Recent Chats Page:** Clean navigation sidebar links directly to a dedicated, searchable, filterable **Recent Chats** page (`/?view=chats`) with project filters, live running status cards, new-tab deep links (`/?chat=<id>`), and a built-in **Terminal AGY Sessions** importer tab (`--conversation <uuid>`).
- **Clean Collapsible Settings Dropdown, Global Font Scaler (`A−` / `A+`) & Automatic Multi-Language UI (`EN` / `TR`):** Chat workspace, model, mode (`accept-edits`, `auto`, `plan`), detail-tree toggle (`Ctrl+O`), Sudo Vault shortcut, inspector shortcut, and chat actions sit neatly inside a topbar dropdown menu — paired with a persistent `rem`-based font scaler and automatic browser language detection (with an optional `Auto / TR / EN` override tucked under **Settings → Advanced**).
- **Encrypted Sudo Vault (Automatic Root-Verified `SUDO_ASKPASS`):** Store your Linux user's sudo password once inside a dedicated **Sudo Vault** modal (verified live via `sudo` before saving). Encrypted at rest with **AES-256-GCM** (`0600` permissions, HKDF-SHA256 key derivation), never exposed to browser responses, logs, or `agy` environment variables, and injected transparently when AGY runs `sudo` commands via a `data/sudo_bin/` wrapper whose `askpass` helper only releases credentials to a direct UID `0` `sudo` parent process.
- **`.gemini` Agent, Skills & Permissions Inspector:**
  - Browse & search **all installed `SKILL.md` skills** (`~/.gemini/config/skills`, `plugins/*/skills`, `builtin/skills`, `~/.agents/skills`, workspace skills) and read full skill markdown in-panel.
  - Inspect **MCP servers** & installed plugins (with sensitive env keys automatically masked).
  - Inspect **`settings.json` permissions**, trusted workspaces, `GEMINI.md`, `AGENTS.md`, and rules.
  - **Zero-Token Quota Monitor:** Live 5-hour and weekly quota progress bars via `agy -p /usage --output-format json` (`0` billed turns).
  - **Live Host Health:** Server RAM, load average, PSI memory pressure, and active `agy` processes.
- **Simple, Clean Security:** Password-protected login screen backed by `.env` (`ADMIN_PASSWORD`) issuing HS256 **JWT** tokens (`Authorization: Bearer` for both REST and SSE `fetch` streams).
- **Installable PWA:** Includes multi-resolution `favicon.ico`, `favicon.svg`, `apple-touch-icon.png`, `icon-192/512.png`, and `site.webmanifest` with the custom two-eyed bot icon.

---

## Architecture

```mermaid
flowchart LR
    Browser["Phone / Desktop Browser\n(Vue 3 + Vite PWA)"]
    CF["Cloudflare DNS + SSL\n(agybot.yourdomain.com)"]
    Nginx["Nginx Reverse Proxy\n(SPA Static + SSE proxy_buffering off)"]
    Granian["FastAPI + Granian\n(Rust ASGI · 127.0.0.1:8190)"]
    Redis[("Redis\nActive State + Pub/Sub")]
    DB[("SQLite WAL\ndata/agybot.db")]
    Runner["Detached AGY Runner(s)\n(Survives Backend Restart)"]
    AGY["Official agy CLI\n(--output-format stream-json)"]
    Gemini["~/.gemini\nSkills · MCP · Rules · OAuth"]

    Browser -->|HTTPS + JWT| CF
    CF -->|HTTPS| Nginx
    Nginx -->|/assets + SPA| Browser
    Nginx -->|/api/* SSE| Granian
    Granian <--> DB
    Granian <-->|Live Sync & /api/events| Redis
    Granian -.->|Spawn detached| Runner
    Runner <-->|State & Events| Redis
    Runner --> DB
    Runner <-->|Subprocess + Transcript| AGY
    Granian -->|Read-only Inspector| Gemini
```

---

## Prerequisites

- **Linux VPS or macOS** (Ubuntu 22.04 / 24.04 / 26.04 or Debian 12+)
- **Google Antigravity CLI (`agy`)** installed and signed in (`agy login` & `agy --version`)
- **Redis 6+** (`sudo apt install -y redis-server`) — powers live multi-chat state sync, global `/api/events` streaming across devices, and restart-proof runner reattachment
- **Python 3.11+** (`python3-venv`)
- **Node.js 20+** (`npm`)

---

## Quick Start

### 1. Clone the repository

```bash
git clone https://github.com/osmanaktas/agybot.git
cd agybot
```

### 2. Ensure Redis is Running

```bash
sudo apt install -y redis-server
sudo systemctl enable --now redis-server
redis-cli ping   # should return PONG
```

### 3. Configure `.env`

Copy `.env.example` to `.env` and fill in your password and a random JWT secret:

```bash
cp .env.example .env
chmod 600 .env
```

Generate a strong `JWT_SECRET`:

```bash
openssl rand -hex 32
```

Edit `.env` (see the full table below).

### 4. Install Backend (Python + Granian Rust ASGI)

```bash
python3 -m venv backend/.venv
backend/.venv/bin/pip install --upgrade pip
backend/.venv/bin/pip install -r backend/requirements.txt
```

### 5. Build Frontend (Vue 3 + Vite)

```bash
cd frontend
npm install
npm run build
cd ..
```

### 6. Run Locally

```bash
cd backend
.venv/bin/granian app.main:app --interface asgi --host 127.0.0.1 --port 8190 --workers 1 --http auto
```

For Vite development mode (hot reload on `:5173`):

```bash
cd frontend && npm run dev
```

---

## Environment Variables (`.env`)

Copy [`.env.example`](.env.example) to `.env` (never commit `.env` to Git):

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `ADMIN_PASSWORD` | **Yes** | *(empty)* | Password used to log in to the web panel. Can be updated anytime without restarting. |
| `JWT_SECRET` | **Yes** | *(empty)* | Secret key for signing HS256 JWT tokens (`openssl rand -hex 32`). |
| `JWT_EXPIRE_HOURS` | No | `168` | JWT session validity in hours (`168` = 7 days). |
| `APP_DOMAIN` | No | `agybot` | Public hostname / JWT issuer identifier (e.g. `agybot.yourdomain.com`). |
| `CORS_ORIGINS` | No | `http://localhost:5173,...` | Comma-separated allowed origins (e.g. `https://agybot.yourdomain.com`). |
| `AGY_BIN` | No | `/usr/local/bin/agy` | Path to your installed `agy` executable. |
| `AGY_USER` | No | Current OS user | Linux username owning `~/.gemini`. |
| `AGY_HOME` | No | Current `$HOME` | Home directory containing `.gemini/` and your project folders. |
| `DEFAULT_WORKSPACE` | No | Repo root | Default working directory for new chats. |
| `ALLOWED_WORKSPACES` | No | *(auto-discovered)* | Optional comma-separated extra project folders. By default, AGYBot automatically lists subdirectories under `AGY_HOME` that contain an `AGENTS.md` file. |
| `AGY_GODEBUG` | No | `netdns=cgo` | Forces libc DNS (IPv4 preference). Fixes Google `403 Forbidden` over IPv6 on cloud VPS hosts (OVH, Hetzner, etc.). |
| `PORT` | No | `8190` | Local TCP port for Granian ASGI server. |
| `REDIS_URL` | **Yes** | `redis://127.0.0.1:6379/11` | Redis connection URL for real-time multi-chat state synchronization, global SSE events (`/api/events`), and restart-proof stream reattachment. |
| `MAX_CONCURRENT_RUNS` | No | `3` | Maximum simultaneous parallel `agy` runs (excess runs queue automatically with live queue status). |
| `MIN_AVAILABLE_MB_FOR_PARALLEL` | No | `1100` | Minimum free host RAM (MB) required before launching an additional parallel `agy` slot. |
| `MAX_UPLOAD_MB` | No | `95` | Max size per uploaded image/video in MB (kept ≤ 95 MB for Cloudflare Free's 100 MB request limit). |
| `TMP_UPLOAD_TTL_MINUTES` | No | `60` | Safety TTL (minutes) to sweep abandoned temp uploads (normal runs delete files immediately after `agy` finishes). |

---

## Multi-File Document, PDF, Image & Video Inspection

AGYBot supports uploading **up to 20 files per message** — images (`JPG`, `PNG`, `WEBP`, `GIF`, `HEIC`, `SVG`), videos (`MP4`, `WEBM`, `MOV`, `MKV`), **PDFs**, Office documents (`DOCX`, `XLSX`, `PPTX`), plain text/Markdown, structured data (`CSV`, `JSON`, `YAML`, `XML`, `LOG`), and source code files — via file picker, drag-and-drop, or clipboard paste (`Ctrl+V`):

1. **Real-Time Upload Progress:** Uses `XMLHttpRequest` upload events to show per-file `0–100%` progress bars, uploaded MB / total MB, overall batch progress, and instant cancel (`✕`).
2. **Streaming Temp Storage:** FastAPI streams files in `1 MB` chunks to `data/tmp_uploads/<id>/` (near-zero RAM overhead even on large videos) and grants `agy` access via `--add-dir`.
3. **Guaranteed Post-Evaluation Cleanup:** The instant `agy` finishes evaluating (completed, stopped, or errored), AGYBot deletes the temporary files from disk, updates the chat badge to `cleaned ✓`, and runs a 60-minute orphan TTL sweeper on startup and periodically.

---

## Self-Hosting on Your Own Domain (Cloudflare + Nginx + Systemd)

Deploy AGYBot on `https://agybot.yourdomain.com` in 4 clean steps:

### Step 1: Cloudflare DNS & SSL/TLS Settings

1. In your **Cloudflare Dashboard**, select your domain (`yourdomain.com`) → **DNS → Records → Add record**:
   - **Type:** `A`
   - **Name:** `agybot` (creates `agybot.yourdomain.com`)
   - **IPv4 address:** `<YOUR_SERVER_PUBLIC_IP>`
   - **Proxy status:** `Proxied` (orange cloud) — or `DNS only` while issuing your initial HTTP-01 Let's Encrypt certificate, then switch to `Proxied`.
2. Under **SSL/TLS → Overview**:
   - Set encryption mode to **Full** or **Full (strict)** (never Flexible).
3. *(Optional)* Under **SSL/TLS → Edge Certificates**:
   - Enable **Always Use HTTPS** and **Minimum TLS Version: 1.2**.

### Step 2: SSL Certificate (Let's Encrypt)

If you don't already have a wildcard certificate (`*.yourdomain.com`), issue one with Certbot:

```bash
sudo apt install -y nginx certbot python3-certbot-nginx
sudo certbot certonly --nginx -d agybot.yourdomain.com
```

### Step 3: Systemd Service (Granian Rust ASGI)

Copy [`deploy/agybot-backend.service`](deploy/agybot-backend.service) to `/etc/systemd/system/agybot-backend.service`, replace `YOUR_USER` and `/path/to/agybot`, then start:

```bash
sudo cp deploy/agybot-backend.service /etc/systemd/system/agybot-backend.service
sudo nano /etc/systemd/system/agybot-backend.service
sudo systemctl daemon-reload
sudo systemctl enable --now agybot-backend.service
curl -fsS http://127.0.0.1:8190/health
```

> **Note:** Keep `KillMode=process` in `agybot-backend.service` so restarting the backend never interrupts active detached `agy` chats — they stay synchronized in Redis and seamlessly reattach when Granian comes back online.

### Step 4: Nginx Reverse Proxy (Vue SPA + Unbuffered SSE)

Copy [`deploy/nginx.agybot.conf`](deploy/nginx.agybot.conf), update `server_name`, SSL paths, and `root /path/to/agybot/frontend/dist`, then reload Nginx:

```bash
sudo cp deploy/nginx.agybot.conf /etc/nginx/sites-available/agybot.yourdomain.com
sudo nano /etc/nginx/sites-available/agybot.yourdomain.com
sudo ln -sfn /etc/nginx/sites-available/agybot.yourdomain.com /etc/nginx/sites-enabled/agybot.yourdomain.com
chmod -R a+rX frontend/dist
sudo nginx -t && sudo systemctl reload nginx
```

Verify live:

```bash
curl -fsS https://agybot.yourdomain.com/health
```

After code updates, simply run `./restart.sh` to rebuild the Vue bundle and restart Granian.

---

## Keyboard Shortcuts

| Shortcut | Action |
| --- | --- |
| `Ctrl + O` | Toggle **Show / Hide Details** (expand/collapse execution trees across chat) |
| `Enter` | Send prompt |
| `Shift + Enter` | Insert newline |

---

## Security & Terms of Service Notes

- **Single-User Interactive Use:** Your personal Google AI Pro/Ultra subscription via `agy` is intended for single-user interactive sessions. Do not share your panel password or pool personal accounts across multiple people.
- **Tool Permissions:** AGYBot runs `agy` with `--dangerously-skip-permissions` so you can code remotely without terminal prompts. Protect your panel with a strong `ADMIN_PASSWORD` (and optionally Cloudflare Access Zero Trust) and keep git backups of your projects.
- **No Secret Leakage:** The Agent Inspector automatically masks sensitive environment variables in MCP configs and never exposes raw OAuth token contents.
- **Encrypted Sudo Vault Isolation:** The optional Sudo Vault is write-only via JWT-authenticated API endpoints, encrypted on disk with AES-256-GCM (`0600`), never passed in subprocess environment variables (`env`/`printenv`), and guarded by a PID/UID-0 check so direct non-`sudo` calls to `askpass` are denied.

---

## License

This project is licensed under the **GNU General Public License v3.0 (GPL-3.0)** — see the [LICENSE](LICENSE) file for details. Free to use, modify, and self-host on your own domain forever.
