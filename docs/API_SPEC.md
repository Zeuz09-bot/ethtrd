# API Specification

Base URL: `http://127.0.0.1:8000`
Authentication: `Authorization: Bearer <token>` on all protected `/api/*` endpoints.

## Endpoints

| Method | Path | Auth | Description |
|---|---|---|---|
| `GET` | `/api/health` | Public | Health check & `execution_mode: READ_ONLY` |
| `POST` | `/api/auth/login` | Public (rate-limited) | Exchange username/password for signed session token |
| `GET` | `/api/dashboard` | Bearer | Full live snapshot (session, MT5, market, checklist, signal, channels) |
| `GET` | `/api/session` | Bearer | Current NY ↔ WAT schedule & countdowns |
| `POST` | `/api/monitor/refresh` | Bearer | Trigger immediate monitoring cycle and broadcast over WS |
| `GET` | `/api/checklist` | Bearer | Daily 17-item checklist (`?ny_date=YYYY-MM-DD`) |
| `POST` | `/api/checklist/manual` | Bearer | Toggle a `MANUAL` checklist item (`AUTO` items return `403`) |
| `GET` | `/api/signals` | Bearer | List recent signals |
| `POST` | `/api/signals/{signal_id}/decision` | Bearer | Record `APPROVE` / `CONFIRM` / `REJECT` (never executes MT5 trade) |
| `GET` | `/api/journal/trades` | Bearer | List imported MT5 trades |
| `GET` | `/api/journal/summary` | Bearer | Verified `daily` / `weekly` / `monthly` summary |
| `POST` | `/api/journal/sync` | Bearer | Pull completed trades from read-only MT5 bridge |
| `PATCH` | `/api/journal/trades/{trade_id}/notes` | Bearer | Save personal notes and strategy compliance flag |
| `POST` | `/api/journal/trades/{trade_id}/link` | Bearer | Manually link a trade to a `signal_id` |
| `GET/POST/PATCH/DELETE` | `/api/economic-calendar` | Bearer | CRUD for CPI/FOMC/Holiday exclusion dates |
| `GET` | `/api/calendar/reminders` | Bearer | List idempotent daily WAT reminders |
| `POST` | `/api/calendar/reminders/toggle` | Bearer | Enable/disable a reminder |
| `GET` | `/api/notifications/status` | Bearer | Telegram, WhatsApp, and Google Calendar status |
| `POST` | `/api/webhooks/telegram` | Secret header | Receive Telegram `CONFIRM`/`REJECT` replies |
| `GET/POST` | `/api/webhooks/whatsapp` | Verify token / HMAC | Meta WhatsApp Business verification & webhook |
| `GET` | `/api/audit-logs` | Bearer | Recent structured audit logs |
| `POST` | `/api/admin/backup` | Bearer | Create timestamped SQLite backup |

## WebSocket
- `ws://127.0.0.1:8000/ws/live` — broadcasts `{"type": "state_update", "data": <snapshot>}` on every monitor cycle and signal decision.
