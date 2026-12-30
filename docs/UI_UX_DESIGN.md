# UI/UX Design Specification

## Design Principles
- **Single-page clarity**: No nested menus, sidebars, or cluttered chart walls.
- **Restrained color palette**: Neutral slate canvas (`#f4f6f9`), crisp white cards (`#ffffff`), calm blue for active session stage (`#1d4ed8`), teal for verified/approved (`#0f766e`), amber for unverified estimates (`#b45309`), muted red for failed/rejected/disconnected (`#b91c1c`).
- **Nigerian time first**: Every displayed timestamp, countdown, reminder, and journal row uses `Africa/Lagos (WAT, UTC+1)`.
- **Responsive layout**: 12-column desktop grid → 2-column tablet grid → single-column mobile stack.

## Page Sections
- **Header**: Brand mark, `READ-ONLY — Manual Execution Only` indicator, MT5 & backend connection pills, live WAT clock, Refresh action.
- **Section A — Today's Session**: NY DST badge, 4 milestone cards (OR start, OR end, entry cutoff, mandatory closing) with WAT times & live countdowns, Economic Exclusions modal trigger.
- **Section B — Daily Checklist**: Completion bar + 17 items showing `PENDING`, `CONFIRMED`, or `FAILED` with verifiable evidence text.
- **Section C — Market Monitoring**: Live Bid/Ask, Spread, ORH, ORL, ADR-14, OR/ADR ratio, breakout status note, and last tick WAT timestamp.
- **Section D — Trade Signal**: Prominent BUY/SELL card with Entry, SL, TP, R:R, expiry, and `APPROVE SIGNAL` / `REJECT SIGNAL` controls.
- **Section E — Trading Journal**: Daily/Weekly/Monthly verified summary strip, Sync MT5 button, and recent trades table with auto/manual match badge and notes.
- **Section F — Notifications & Reminders**: Connection badges for Telegram, WhatsApp, and Google Calendar, plus toggleable WAT reminders.
