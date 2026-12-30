# Database Schema

Default engine: **SQLite** (WAL mode, foreign keys enabled). Easily migrated to PostgreSQL by replacing the connection layer. All timestamps are stored as ISO-8601 **UTC** (`YYYY-MM-DDTHH:MM:SSZ`).

## Tables
1. `users`: Local authentication accounts with PBKDF2-HMAC-SHA256 salted password hashes.
2. `session_states`: Daily NY session summary (`overall_status`, `or_high`, `or_low`, `or_width`, `adr_14`, `or_adr_ratio`).
3. `checklist_items`: 17 items per `ny_date` (`PENDING` | `CONFIRMED` | `FAILED`, `evidence`, `verification_mode`).
4. `signals`: Immutable signal snapshots with `signal_id`, `direction`, `entry_price`, `stop_loss`, `take_profit`, `risk_reward`, `status`, `expires_at_utc`, `decision_at_utc`.
5. `signal_responses`: Audit trail of every `CONFIRM` / `REJECT` attempt (accepted or rejected + reason).
6. `journal_trades`: Imported MT5 trades keyed uniquely by `mt5_ticket`, linked via `AUTO_MATCHED` | `MANUAL_LINKED` | `UNMATCHED`, plus `verified` flag and `notes`.
7. `economic_events`: Maintainable CPI/FOMC/Holiday exclusion table with `is_verified` flag.
8. `calendar_reminders`: Deduplicated Google Calendar reminder records keyed by `event_key`.
9. `audit_logs`: Structured security and operational log.
10. `integration_settings`: Optional Fernet-encrypted key/value storage for integration tokens.

The authoritative executable DDL lives in `SCHEMA_SQL` inside [backend/app/core/database.py](../backend/app/core/database.py).
