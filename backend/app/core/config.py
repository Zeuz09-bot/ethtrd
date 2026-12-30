"""Server-side configuration management using environment variables."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(Path(__file__).resolve().parents[3] / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Application
    app_name: str = "ETHUSD Trading Assistant"
    app_env: str = "development"
    app_secret_key: str = Field(default="dev-only-change-in-production-secret-key-0123456789")
    admin_username: str = "trader"
    admin_password: str = "change-me-strong-password"
    allowed_origins: str = "http://127.0.0.1:8000,http://localhost:8000,https://ethtrd-one.vercel.app,https://ethusd-trading-assistant.vercel.app"
    session_expire_minutes: int = 480
    credential_encryption_key: str = ""

    # Database
    database_url: str = "sqlite:///./data/ethusd_assistant.db"
    backup_dir: str = "./data/backups"

    # Strategy parameters (ETH_NY_RangeBreakout specification)
    strategy_symbol: str = "ETHUSD"
    strategy_default_lot_size: float = 0.01
    strategy_max_trades_per_day: int = 2
    strategy_stop_after_one_win: bool = True
    strategy_max_sl_distance_pct: float = 2.5
    strategy_max_spread_usd: float = 3.00
    strategy_slippage_allowance_usd: float = 0.50
    strategy_min_or_adr_ratio: float = 0.25
    strategy_adr_days: int = 14
    strategy_target_rr: float = 2.0
    strategy_commission_per_lot_usd: float = 0.00
    strategy_cost_allowance_usd: float = 0.50
    strategy_magic_number: int = 20260930

    # Timezones (IANA identifiers — never hardcoded UTC offsets)
    ny_timezone: str = "America/New_York"
    display_timezone: str = "Africa/Lagos"
    mt5_broker_timezone_override: str = ""

    # MetaTrader 5 Read-Only Bridge
    mt5_mode: str = "disabled"  # "live" | "disabled"
    market_feed_mode: str = "spot"  # "mt5" | "spot" | "disabled"
    mt5_login: str = ""
    mt5_password: str = ""
    mt5_server: str = ""
    mt5_terminal_path: str = ""
    mt5_poll_interval_seconds: int = 5
    mt5_stale_data_seconds: int = 30

    # Telegram Bot API
    telegram_enabled: bool = False
    telegram_bot_token: str = ""
    telegram_allowed_chat_ids: str = ""
    telegram_webhook_secret: str = ""

    # WhatsApp Business Cloud API
    whatsapp_enabled: bool = False
    whatsapp_access_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_allowed_sender_numbers: str = ""
    whatsapp_verify_token: str = ""
    whatsapp_app_secret: str = ""

    # Google Calendar OAuth 2.0
    google_calendar_enabled: bool = False
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://127.0.0.1:8000/api/calendar/oauth/callback"
    google_calendar_id: str = "primary"

    # Rate Limiting
    rate_limit_requests_per_minute: int = 60
    auth_rate_limit_per_minute: int = 10

    @property
    def cors_origins(self) -> List[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]

    @property
    def telegram_chat_id_set(self) -> set[str]:
        return {c.strip() for c in self.telegram_allowed_chat_ids.split(",") if c.strip()}

    @property
    def whatsapp_sender_set(self) -> set[str]:
        return {n.strip().lstrip("+") for n in self.whatsapp_allowed_sender_numbers.split(",") if n.strip()}

    @property
    def is_vercel(self) -> bool:
        return bool(os.environ.get("VERCEL"))

    @property
    def sqlite_path(self) -> Path:
        if self.is_vercel and self.database_url.startswith("sqlite:///./"):
            p = Path("/tmp/ethusd_assistant.db")
            p.parent.mkdir(parents=True, exist_ok=True)
            return p
        prefix = "sqlite:///"
        raw = self.database_url[len(prefix):] if self.database_url.startswith(prefix) else self.database_url
        p = Path(raw)
        if not p.is_absolute():
            p = Path(__file__).resolve().parents[2] / p
        p.parent.mkdir(parents=True, exist_ok=True)
        return p


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
