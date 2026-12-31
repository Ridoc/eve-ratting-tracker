# Installation manual

The tracker is a small web app (FastAPI + a React front end). It stores everything in one SQLite file, or in PostgreSQL if you set `DATABASE_URL`. Pick one of the three ways below.

| Way | Best for | Needs |
| --- | --- | --- |
| [Docker Compose](#1-docker-compose-recommended) | A server or any machine with Docker | Docker with the Compose plugin |
| [Windows one-click](#2-windows) | A single Windows PC | Python 3 |
| [From source](#3-from-source-linux-macos-windows) | Development, no Docker | Python 3.11+, Node 20+ |

## 0. Register an EVE application (all methods)

Logging in uses EVE SSO, so you need your own application.

1. Open <https://developers.eveonline.com/applications> and create a new application, type **Authentication & API Access**.
2. Add these scopes:
   - `esi-skills.read_skills.v1`
   - `esi-skills.read_skillqueue.v1`
   - `esi-wallet.read_character_wallet.v1`
   - `esi-location.read_location.v1`
   - `esi-location.read_ship_type.v1`
3. Set the **Callback URL**. For a local install this is `http://localhost:8000/callback`. For a server behind HTTPS use `https://your.domain/callback`.
4. Note the **Client ID**. The secret is optional: the tracker also works as a public (PKCE) application.

The callback URL in the EVE application and `EVE_CALLBACK_URL` in `.env` must match exactly.

## 1. Docker Compose (recommended)

```bash
git clone https://github.com/Ridoc/eve-ratting-tracker.git
cd eve-ratting-tracker
cp .env.example .env
```

Edit `.env`: set `EVE_CLIENT_ID` (and `EVE_CLIENT_SECRET` if your application has one) and `EVE_CALLBACK_URL`. Then:

```bash
docker compose up -d --build
```

Open <http://localhost:8000> (or the `TRACKER_PORT` you set) and choose **Log in with EVE Online**. The first character that logs in creates your tracker account.

- **Data** lives in the named volume `tracker-data` (`/data/ratting_tracker.db` inside the container) and survives rebuilds.
- **Port** is published on `127.0.0.1` only. To reach it from other machines, put a reverse proxy with HTTPS in front (Caddy, nginx, Traefik) and proxy to `127.0.0.1:8000`. Use the public `https://.../callback` as `EVE_CALLBACK_URL`. Session cookies become `Secure` automatically when the callback URL is `https`.
- **Health check**: `curl http://localhost:8000/health` returns `{"ok":true,...}`.
- **Update**: `git pull && docker compose up -d --build`.
- **Logs**: `docker compose logs -f tracker`.
- **Backup**: `docker run --rm -v eve-ratting-tracker_tracker-data:/data -v "$PWD":/backup alpine cp /data/ratting_tracker.db /backup/` (volume name is `<folder>_tracker-data`; check with `docker volume ls`).
- **PostgreSQL** instead of SQLite: add `DATABASE_URL=postgresql://user:pass@host:5432/dbname` to `.env`.

## 2. Windows

Install Python 3 from python.org with **Add Python to PATH**, copy `.env.example` to `.env`, fill in `EVE_CLIENT_ID`, then double-click `RUN_TRACKER.bat`. It creates a virtual environment, installs the dependencies, starts the tracker and opens your browser. The repository ships the built front end, so Node is not needed.

## 3. From source (Linux, macOS, Windows)

```bash
git clone https://github.com/Ridoc/eve-ratting-tracker.git
cd eve-ratting-tracker
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env     # then edit it
.venv/bin/python launcher.py
```

`launcher.py` starts the server on `127.0.0.1:8000` and opens the browser. To run the server directly: `.venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8000`.

Only if you change `static/react/main.tsx` do you need to rebuild the bundle: `npm install && npm run build:frontend`.

## Configuration reference

| Variable | Default | Meaning |
| --- | --- | --- |
| `EVE_CLIENT_ID` | empty | EVE application client ID (required to log in) |
| `EVE_CLIENT_SECRET` | empty | Optional; leave empty for a public PKCE app |
| `EVE_CALLBACK_URL` | `http://localhost:8000/callback` | Must match the EVE application |
| `TRACKER_DB_PATH` | `ratting_tracker.db` next to `app.py` (`/data/...` in Docker) | SQLite file |
| `DATABASE_URL` | empty | PostgreSQL URL; if set, SQLite is not used |
| `TRACKER_HOST` / `TRACKER_PORT` | `127.0.0.1` / `8000` | Bind address when started with `python app.py` |
| `ESI_AUTO_SYNC_SECONDS` | `1800` | Background ESI sync interval (min 60) |
| `ESI_AUTO_SYNC_INITIAL_DELAY_SECONDS` | `10` | Delay before the first sync |
| `ESI_SHIP_DETECT` | `1` | Enables the manual Detect Ship action |
| `CORP_SHARING_ENABLED` | `1` | `0` disables corp comparison server-wide |
| `CORP_OPTIN_AFFILIATION` | `1` | Refresh the corporation immediately when a pilot opts into sharing |

## Troubleshooting

- **Login does not work / settings page says ESI is not configured**: `EVE_CLIENT_ID` is empty or `.env` was not read. With Compose, re-run `docker compose up -d` after editing `.env`.
- **Redirect or `invalid_redirect_uri` after login**: the callback URL differs between the EVE application and `EVE_CALLBACK_URL`.
- **Login loops on HTTPS behind a proxy**: the callback URL must start with `https://` so the session cookie is `Secure`.
- **No data after login**: press **Sync ESI**. Bounty and ESS entries are matched to tracked sites once ESI has them (this can lag by up to about 20 minutes).
