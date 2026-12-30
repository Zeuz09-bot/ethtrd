# Security Design

## Controls Implemented
- **Read-Only Trading Boundary**: `ReadOnlyMT5Bridge` contains zero order-execution, modification, or closing calls.
- **Secrets Management**: All credentials (MT5, Telegram, WhatsApp, Google OAuth, app secret) reside exclusively in server-side `.env` variables. Nothing sensitive is ever sent to the frontend.
- **Password Storage**: PBKDF2-HMAC-SHA256 with 260,000 iterations and per-user random 16-byte salt; constant-time comparison via `hmac.compare_digest`.
- **Session Tokens**: HMAC-SHA256 signed tokens with expiration (`SESSION_EXPIRE_MINUTES`).
- **Encryption at Rest**: Optional `CredentialCipher` (Fernet) ready for persisted integration secrets.
- **Webhook Security**:
  - Telegram: `X-Telegram-Bot-Api-Secret-Token` validation + allowlisted `TELEGRAM_ALLOWED_CHAT_IDS`.
  - WhatsApp: `X-Hub-Signature-256` HMAC-SHA256 verification + allowlisted `WHATSAPP_ALLOWED_SENDER_NUMBERS`.
- **Replay & Expiry Protection**: Signal confirmations verify signal ID, check expiry against UTC, and reject duplicate decisions.
- **Rate Limiting**: Sliding-window per-IP limiter on `/api/*` (default 60/min) and stricter limiter on `/api/auth/login` (10/min).
- **HTTP Security Headers**: `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`, strict CORS allowlist.
- **Injection & XSS Safety**: Parameterized SQLite queries everywhere; Pydantic input validation on every request model.
- **Audit Logging & Backups**: Every login, signal decision, unauthorized webhook attempt, and journal sync is recorded in `audit_logs`. Database backup endpoint creates timestamped copies in `data/backups/`.
