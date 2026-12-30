# User Guide — ETHUSD Trading Assistant

## Daily Workflow (Nigerian Time — WAT)
1. **Open the Dashboard**: Navigate to `http://127.0.0.1:8000` and sign in.
2. **Check Today's Session (Section A)**: Verify whether New York is in EDT (summer: OR is **14:30–15:00 WAT**, cutoff **16:00 WAT**, close **21:00 WAT**) or EST (winter: OR is **15:30–16:00 WAT**, cutoff **17:00 WAT**, close **22:00 WAT**).
3. **Verify Economic Exclusions**: Click **Manage Economic Exclusions** to review or update CPI, FOMC, and US holiday dates. Mark dates **Verified** once confirmed against official calendars.
4. **Monitor the Daily Checklist (Section B)**: Watch the 17 items update automatically as MT5 data arrives. Any `FAILED` item explains exactly why trading is blocked.
5. **Review Any Trade Signal (Section D)**: When a valid setup appears, inspect Entry, Stop Loss, Take Profit, R:R, and expiry. Click **APPROVE SIGNAL** or **REJECT SIGNAL** — or reply `CONFIRM <SIGNAL_ID>` / `REJECT <SIGNAL_ID>` via Telegram/WhatsApp.
6. **Execute Manually in MT5**: Open MetaTrader 5 yourself and place the trade if you approved it. **The app never places orders.**
7. **Sync Your Journal (Section E)**: After closing trades, click **Sync MT5 History** to import results, review P/L and win rate, and add personal notes.
8. **Manage Reminders (Section F)**: Toggle your daily WAT calendar reminders on or off.
