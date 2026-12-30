export type VerificationStatus = "PENDING" | "CONFIRMED" | "FAILED";

export type SignalStatus =
  | "PENDING_APPROVAL"
  | "APPROVED"
  | "REJECTED"
  | "EXPIRED"
  | "INVALIDATED";

export interface ChecklistItem {
  item_key: string;
  item_order: number;
  label: string;
  verification_mode: "AUTO" | "MANUAL";
  status: VerificationStatus;
  evidence: string;
}

export interface TradeSignal {
  signal_id: string;
  ny_date: string;
  symbol: string;
  direction: "BUY" | "SELL";
  entry_price: number;
  stop_loss: number;
  take_profit: number;
  risk_reward: number;
  or_high: number;
  or_low: number;
  adr_14: number;
  spread_usd: number;
  checklist_completion_pct: number;
  status: SignalStatus;
  created_at_wat: string;
  expires_at_wat: string;
}

export interface DashboardSnapshot {
  updated_at_utc: string;
  updated_at_wat: string;
  overall_status: string;
  mt5: {
    connected: boolean;
    mode: "READ_ONLY";
    status: "CONNECTED" | "DISCONNECTED";
    message: string;
    balance: number | null;
    equity: number | null;
    last_sync_wat: string | null;
  };
  market: {
    symbol: string;
    bid: number | null;
    ask: number | null;
    spread_usd: number | null;
    or_high: number | null;
    or_low: number | null;
    adr_14: number | null;
    or_adr_ratio_pct: number | null;
    breakout_status: string;
    last_tick_wat: string | null;
  };
  checklist: {
    total: number;
    confirmed: number;
    failed: number;
    pending: number;
    completion_pct: number;
    items: ChecklistItem[];
  };
  active_signal: TradeSignal | null;
}
