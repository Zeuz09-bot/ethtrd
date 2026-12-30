# Product Requirements Document (PRD) — ETHUSD Trading Assistant

## 1. Purpose
**ETHUSD Trading Assistant** is a lightweight, single-page personal web application that monitors the ETHUSD New York 30-minute Opening Range Breakout strategy (M5), automatically verifies every mandatory strategy condition, sends human-in-the-loop signal alerts for explicit confirmation, reads actual trade history from MetaTrader 5 (MT5) in read-only mode, and maintains a verified trading journal.

## 2. Non-Negotiable Safety Boundary
- The application **never** sends orders, modifies positions, or closes trades in MT5.
- Approving a signal (`APPROVE` / `CONFIRM`) solely records trader acknowledgement for manual execution.
- Missing, stale, or unverified market data always yields `DISCONNECTED` / `PENDING` — never fabricated values or signals.

## 3. Target Workflow
1. Open the single-page dashboard and view today's schedule in **Africa/Lagos (WAT, UTC+1)**.
2. Review the 17-item daily preparation checklist.
3. Let the background monitor track ETHUSD M5/D1 candles via the read-only MT5 bridge.
4. Receive a signal on the dashboard (and optionally Telegram/WhatsApp) only when all mandatory conditions pass.
5. Reply `CONFIRM` or `REJECT` (bound to signal ID, sender-verified, expiry-checked).
6. Execute manually in MT5 if approved.
7. Synchronize completed MT5 trades automatically into the journal with verified daily/weekly/monthly summaries.

## 4. Functional Requirements Summary
| Area | Key Requirement |
|---|---|
| Timezone | IANA `America/New_York` → `UTC` (persisted) → `Africa/Lagos` (displayed); automatic US DST/EST handling |
| Strategy | 09:30–10:00 NY OR (6 closed M5), 14-day ADR, width ≥ 25% ADR, max SL 2.5%, max spread $3.00, slippage $0.50, ~2R TP w/ cost buffer, 1 win / 2 trades daily cap |
| Economic Calendar | Editable CPI/FOMC/Holiday exclusions with explicit `is_verified` status (seeded 2027 dates marked unverified) |
| Checklist | 17 items, states `PENDING` / `CONFIRMED` / `FAILED`, evidence required for automated checks |
| Signals | Generated once per boundary per day; expire at 11:00 NY entry cutoff; approve/reject audited |
| Notifications | Telegram Bot API (primary) + WhatsApp Business Cloud API (optional) |
| MT5 Bridge | Strictly read-only Python `MetaTrader5` adapter; balance, equity, open positions, closed history |
| Journal | Auto-import, signal auto-matching + manual linking, notes, verified daily/weekly/monthly summaries |
| Google Calendar | OAuth 2.0 minimal scope (`calendar.events`), idempotent WAT reminders |
