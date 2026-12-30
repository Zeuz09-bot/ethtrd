# Testing Documentation

## Automated Test Suites
1. **Python (`pytest`)**:
   - `backend/tests/test_timezone.py` — EST/EDT to WAT conversions, 2027 spring-forward & fall-back DST transitions, broker UTC offset restoration.
   - `backend/tests/test_strategy_engine.py` — 6-candle OR requirement, ADR-14, BUY/SELL breakouts, narrow OR `<25%` blocking, spread `$3.00` & SL `2.5%` filters, duplicate breakout guard, 1-win daily stop rule, news exclusions.
   - `backend/tests/test_services_and_security.py` — PBKDF2 hashing, session tokens, rate limiter, HMAC webhook signature verification, confirmation parsing, signal expiry/duplicate decision guard, economic calendar CRUD, journal summary invariants.
2. **Node.js Verification**:
   - `tests/verify_frontend_and_tz.js` — Frontend JavaScript syntax check and live IANA `Intl` DST conversion checks for 2027.

## Running Tests
```powershell
# Run Node.js frontend/timezone verification (works immediately):
node tests/verify_frontend_and_tz.js

# Run Python backend suite (after installing Python 3.11+ & dependencies):
cd backend
pytest -v
```

## MQL5 Historical Parity Check
Once `ETH_NY_RangeBreakout.mq5` is placed in `reference/`, export historical ETHUSD M5 & D1 CSV bars from MT5 Strategy Tester and run them through `evaluate_market()` to verify bar-for-bar parity with the original EA.
