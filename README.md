# ETHUSD Trading Assistant

A lightweight, secure, single-page monitoring, signal-confirmation, and trading-journal web application for the **ETHUSD New York 30-Minute Opening Range Breakout** strategy.

> **Trading Safety Guarantee:** This application is strictly **READ-ONLY** with respect to trade execution. It **never** sends orders, modifies positions, or closes trades in MetaTrader 5. Every trade requires your own manual approval and manual execution.

## Key Features

- **IANA Timezone Engine (`America/New_York` ↔ `UTC` ↔ `Africa/Lagos`)**: Automatically tracks US DST/EST transitions while keeping Nigerian time fixed at WAT (`UTC+1`). All database timestamps are stored in UTC and rendered in WAT.
- **Exact Strategy Engine**: 09:30–10:00 NY opening range (6 completed M5 candles), 14-day ADR filter (`width >= 25% ADR`), max 2.5% SL distance, `$3.00` max spread, `$0.50` slippage allowance, ~2R TP with transaction-cost allowance, 1-win / 2-trades-per-day cap, duplicate breakout prevention, and maintainable economic-news/holiday exclusions.
- **17-Item Evidence-Based Daily Checklist**: Every automated check reports `Pending`, `Confirmed`, or `Failed` based on verifiable live evidence—never fabricated.
- **Human-in-the-Loop Signals**: Generates signals only when every mandatory check passes. Supports **APPROVE** / **REJECT** via the dashboard, Telegram Bot API, or WhatsApp Business Cloud API with sender verification, signal ID binding, and expiry enforcement.
- **Read-Only MT5 Integration**: Connects via a local Python bridge (`MetaTrader5` package) to read account balance, equity, open positions, candles, ticks, and trade history. Displays `DISCONNECTED` when unavailable.
- **Automatic Trading Journal**: Imports closed MT5 trades, matches them to approved signals, calculates verified daily/weekly/monthly performance, and supports manual notes.
- **Google Calendar Reminders**: OAuth 2.0 integration for idempotent WAT reminders (prep, OR start/end, entry window/cutoff, EOD close, weekly review).

## Quick Start

1. Copy `.env.example` to `.env` and configure your secrets.
2. Install Python 3.11+ dependencies:
   ```powershell
   cd backend
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```
3. Run the backend (which also serves the single-page dashboard):
   ```powershell
   uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
   ```
4. Open `http://127.0.0.1:8000` in your browser.
5. Run automated tests:
   ```powershell
   pytest -v
   ```

## Note on `ETH_NY_RangeBreakout.mq5`

The uploaded MQL5 file was not present in the workspace directory when this repository was generated. The strategy engine implements every rule specified in the project brief and exposes clean configuration knobs in `.env` and `backend/app/core/config.py`. Place `ETH_NY_RangeBreakout.mq5` in `reference/` to perform an exact line-by-line parity check and historical backtest comparison.

## Documentation Deliverables

| Deliverable | Path |
|---|---|
| Product Requirements Document (PRD) | [docs/PRD.md](docs/PRD.md) |
| Software Architecture Document | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| Database Schema | [docs/DATABASE_SCHEMA.md](docs/DATABASE_SCHEMA.md) |
| API Specification | [docs/API_SPEC.md](docs/API_SPEC.md) |
| UI/UX Design | [docs/UI_UX_DESIGN.md](docs/UI_UX_DESIGN.md) |
| Security Design | [docs/SECURITY.md](docs/SECURITY.md) |
| Testing Documentation | [docs/TESTING.md](docs/TESTING.md) |
| Installation, Config & Deployment Guide | [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) |
| User Guide | [docs/USER_GUIDE.md](docs/USER_GUIDE.md) |
