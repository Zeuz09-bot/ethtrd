# Software Architecture Document

## High-Level Architecture

```mermaid
flowchart LR
    UI["Single-Page Dashboard (HTML/CSS/JS + TS Contract)"] <-->|REST + WebSocket| API["FastAPI Backend"]
    API --> W["MonitorWorker (Background Loop)"]
    W --> SE["Strategy Engine (Pure Logic)"]
    W --> MT5["Read-Only MT5 Bridge"]
    W --> CL["Checklist Service (17 Items)"]
    W --> SG["Signal Service"]
    W --> EC["Economic Calendar Service"]
    SG --> NF["Notification Service (Telegram / WhatsApp)"]
    API --> JN["Journal Service"]
    API --> GC["Google Calendar Service"]
    API --> DB[("SQLite (PostgreSQL-ready)")]
    NF <-->|Signed Webhooks| EXT["Telegram / WhatsApp APIs"]
```

## Module Separation
| Layer | File | Responsibility |
|---|---|---|
| Config | `backend/app/core/config.py` | Environment-driven settings & secrets |
| Timezone | `backend/app/core/timezone_utils.py` | IANA `America/New_York` ↔ `UTC` ↔ `Africa/Lagos` |
| Security | `backend/app/core/security.py` | PBKDF2 passwords, HS256 session tokens, HMAC verification, rate limiting, Fernet cipher |
| Database | `backend/app/core/database.py` | SQLite WAL schema, audit logs, backups |
| Strategy | `backend/app/services/strategy_engine.py` | Pure M5 NY ORB evaluation (zero execution code) |
| MT5 Bridge | `backend/app/services/mt5_bridge.py` | Strictly read-only MT5 market data & history |
| Checklist | `backend/app/services/checklist_service.py` | Evidence-based 17-item verification |
| Signals | `backend/app/services/signal_service.py` | Signal creation, expiry, duplicate guard, approval audit |
| Notifications | `backend/app/services/notification_service.py` | Telegram/WhatsApp alerts & `CONFIRM`/`REJECT` verification |
| Journal | `backend/app/services/journal_service.py` | MT5 history import, matching, verified summaries |
| Calendar | `backend/app/services/calendar_service.py` | Google Calendar OAuth 2.0 idempotent WAT reminders |
| Worker | `backend/app/services/monitor_worker.py` | Browser-independent background monitoring loop |
| Frontend | `frontend/public/` + `frontend/src/types.ts` | Responsive single-page dashboard |

No trading logic resides in frontend components.
