# Installation, Configuration & Deployment Guide

## Prerequisites
- **Windows 10/11** (recommended when connecting locally to MetaTrader 5 desktop terminal).
- **Python 3.11+** (with `pip` and `venv`).
- **MetaTrader 5** terminal logged into your broker account (optional for UI/schedule use).

## Local Setup
```powershell
cd "c:\Users\CBT 273\ethtrd"
Copy-Item .env.example .env
# Edit .env: set strong APP_SECRET_KEY and ADMIN_PASSWORD

cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# On Windows with MT5 installed (optional):
pip install MetaTrader5

# Start server (serves REST API, WebSocket, background worker, and SPA):
uvicorn app.main:app --host 127.0.0.1 --port 8000
```
Open `http://127.0.0.1:8000`.

## Enabling Integrations
- **MT5 Read-Only**: Set `MT5_MODE=live`, `MT5_TERMINAL_PATH`, and optionally `MT5_LOGIN`, `MT5_PASSWORD`, `MT5_SERVER` in `.env`. Verify `MT5_BROKER_TIMEZONE_OVERRIDE` matches your broker server UTC offset (e.g., `2` or `3` for EET/EEST).
- **Telegram**: Create a bot with `@BotFather`, set `TELEGRAM_ENABLED=true`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALLOWED_CHAT_IDS`, and `TELEGRAM_WEBHOOK_SECRET`. Point Telegram webhook to `https://<your-https-domain>/api/webhooks/telegram`.
- **WhatsApp Business Cloud API**: Set `WHATSAPP_ENABLED=true`, `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_ALLOWED_SENDER_NUMBERS`, `WHATSAPP_VERIFY_TOKEN`, and `WHATSAPP_APP_SECRET`.
- **Google Calendar**: Create OAuth 2.0 credentials with scope `calendar.events` and set `GOOGLE_CALENDAR_ENABLED=true`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, and `GOOGLE_REDIRECT_URI`.

## Production Deployment Notes
- Always terminate HTTPS in front of FastAPI (e.g., Caddy, Nginx, or Cloudflare Tunnel) before exposing webhooks.
- Keep `APP_ENV=production` and restrict `ALLOWED_ORIGINS` to your exact domain.
- Schedule daily backups via `POST /api/admin/backup` or copy `backend/data/ethusd_assistant.db`.
- For multi-user or cloud hosting, switch `DATABASE_URL` to PostgreSQL.
