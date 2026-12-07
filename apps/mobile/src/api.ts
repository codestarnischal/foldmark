// Typed client for the Foldmark Practice API v1 (src/axiom/api/app.py).
// Amounts arrive as decimal strings with an explicit currency; the client never does money
// arithmetic, it only formats what the service computed.

import { Platform } from "react-native";

// Where the API lives. An explicit EXPO_PUBLIC_API_URL wins (the Expo dev server sets it, see
// package.json). Otherwise a web build talks to the origin that served it: `axiom serve` serves
// the built app and the API together on http://127.0.0.1:8787. Native builds default to that
// address too.
function apiUrl(): string {
  const env = process.env.EXPO_PUBLIC_API_URL as string | undefined;
  if (env) return env.replace(/\/$/, "");
  if (Platform.OS === "web" && typeof window !== "undefined" && /^https?:$/.test(window.location.protocol)) {
    return window.location.origin;
  }
  return "http://127.0.0.1:8787";
}

export const API_URL: string = apiUrl();

export class ApiError extends Error {
  constructor(
    public code: string,
    message: string,
    public status: number,
    public recovery: string = "",
  ) {
    super(message);
  }
}

export type Source = { source: string; evidence: string; as_of: string; note: string };

export type Position = {
  instrument_id: string;
  quantity: string;
  price: string;
  currency: string;
  value_local: string;
  value_cad: string;
  price_date: string;
  age_sessions: number | null;
  weight: string;
};

export type CashBucket = { available: string; reserved: string; unsettled: string; value_cad: string };

export type Valuation = {
  as_of: string;
  total_cad: string;
  positions: Position[];
  cash: Record<string, CashBucket>;
  fx_usdcad: string | null;
  fx_age_sessions: number | null;
  data_evidence: string;
};

export type Rule = {
  rule_id: string;
  version: number;
  status: string;
  approval: string | null;
  target_weight: string | null;
  upper_band: string | null;
};

export type InstrumentInfo = { symbol: string; name: string; currency: string; asset_class: string; synthetic: string };

export type Order = {
  order_id: string;
  instrument_id: string;
  side: "BUY" | "SELL";
  status: string;
  quantity: string | null;
  notional: string | null;
  filled_qty: string;
  filled_value: string;
  reserve_remaining: string;
  currency: string;
  submitted_at: string;
  expires_at: string;
  plan_id: string | null;
  decision_id: string | null;
  mode: string;
  broker: string;
  fills?: Fill[];
  events?: { kind: string; at: string; payload: Record<string, unknown> }[];
};

export type Fill = {
  order_id: string;
  fill_id: string;
  quantity: string;
  price: string;
  value: string;
  commission: string;
  reference_close: string;
  slippage_cost: string;
  event_session: number;
  event_observed_at: string;
  settle_date: string;
  status_after: string;
  source: string;
};

export type Clock = { session: number; at: string; date: string; last_session: number };

export type Portfolio = {
  mode: string;
  evidence: string;
  clock: Clock;
  account_version: number;
  paused: boolean;
  valuation: Valuation;
  open_orders: Order[];
  rules: Rule[];
  plans: { plan_id: string; status: string; decision_id: string }[];
  fees: Record<string, string>;
  instruments: Record<string, InstrumentInfo>;
  sources: Source[];
  limitations: string[];
};

export type Reason = [string, string];

export type DecisionRecord = {
  decision_id: string;
  rule_id: string;
  rule_version: number;
  model_id: string;
  as_of: string;
  action: string;
  reasons: Reason[];
  observed_weight?: string;
  proposal_expires_at?: string;
  data_evidence: string;
  plan?: {
    sell: { instrument_id: string; quantity: string; currency: string; ref_price: string; est_value_cad: string };
    buy: { instrument_id: string; currency: string };
    est_costs_cad: string;
    est_costs_detail: Record<string, string>;
  };
  inputs?: { target_weight?: string; upper_band?: string; valuation?: Valuation };
};

export type ProposalSummary = {
  decision_id: string;
  rule_id: string;
  action: string;
  as_of: string;
  observed_weight: string | null;
  reasons: Reason[];
  plan: DecisionRecord["plan"] | null;
  proposal_expires_at: string | null;
  status: string;
};

export type Execution = {
  orders: Order[];
  fx: {
    from_currency: string;
    from_amount: string;
    to_currency: string;
    to_amount: string;
    rate: string;
    fee: string;
    fee_currency: string;
    source: string;
  }[];
  policy_blocks: Reason[][];
  plan_id: string | null;
  plan_status: string | null;
  simulated: boolean;
  broker: string;
  real_orders_sent: number;
};

export type Explained = {
  decision_id: string;
  text: string;
  record: DecisionRecord;
  status: string;
  execution: Execution;
};

export type DraftFacts = {
  draft_id: string;
  draft: {
    rule_id: string;
    version: number;
    params: Record<string, unknown>;
    mode: string;
    expires_after_days: number;
    base_version: number | null;
  };
  diff: { field: string; from: string | null; to: string }[];
  requires_confirmation: boolean;
};

// One number in an Ask answer, with the exact record behind it (src/axiom/api/grounding.py).
export type Claim = {
  id: string;
  label: string;
  value: string;
  unit: string;
  display: string;
  source: string;
  evidence: string;
  as_of: string;
  ref_kind: string;
  ref_id: string;
};

// A control the answer offers. Nothing runs until the user presses it; the server re-validates.
export type AskAction = {
  kind: "CONFIRM_RULE" | "START_PRACTICE_RUN" | "APPROVE_PRACTICE_PROPOSAL" | "PAUSE" | "RESUME" | "OPEN_DECISION" | "OPEN_RECEIPT";
  label: string;
  method: "GET" | "POST";
  path: string;
  body: Record<string, unknown>;
  note: string;
  primary: boolean;
  requires_user_action: true;
};

export type AskReply = {
  intent: string;
  flow: string | null;
  answer: string;
  answer_deterministic: string | null;
  claims: Claim[];
  facts: Record<string, unknown>;
  actions: AskAction[];
  receipts: string[];
  tools: { tool: string; kind: string; args: Record<string, unknown>; result_sha256: string }[];
  engine: { intent_by: string; phrased_by: string; model: string | null; grounding: string; unsupported_tokens: string[] };
  sources: Source[];
  limitations: string[];
  changes_state: boolean;
  records_written: string[];
};

export type ReceiptRecord = {
  receipt_id: string;
  kind: string;
  body: Record<string, unknown>;
  body_sha256: string;
  created_at: string;
  integrity: "VERIFIED" | "MISMATCH";
};

export type PracticeRunResult = {
  run_id: string;
  rule_id: string;
  rule_version: number;
  mode: string;
  sessions: number;
  from: { session: number; date: string };
  to: { session: number; date: string };
  activity: { seq: number; kind: string; at: string; summary: string; decision_id: string | null; order_id: string | null }[];
  value_cad: string;
  paused: boolean;
  open_orders: string[];
  evidence: string;
  real_orders_sent: number;
  receipt_id: string;
  status: string;
  idempotent_replay?: boolean;
};

// What pressing an Ask control returned (kept with the chat turn that offered it).
export type AskOutcome =
  | { kind: "run"; res: PracticeRunResult }
  | { kind: "approve"; res: ApproveResult }
  | { kind: "pause"; receipt: string }
  | { kind: "resume" }
  | { kind: "receipt"; rec: ReceiptRecord };

export type ApproveResult = {
  decision_id: string;
  sell_order_id?: string | null;
  policy: Reason[];
  status: string;
  orders?: Order[];
  authoritative?: string;
};

export type ScanRow = {
  instrument_id: string;
  status: string;
  reasons?: Reason[];
  age_sessions?: number;
  last_date?: string;
  expected_gross_20?: string;
  est_round_trip_cost?: string;
  expected_net_20?: string;
  horizon_sessions?: number;
};

export type Scan = {
  as_of: string;
  model_id: string;
  model_note: string;
  horizon_sessions: number;
  universe_counts: Record<string, number>;
  instruments: ScanRow[];
  names: Record<string, InstrumentInfo>;
  forecast_ids: Record<string, Record<string, string>>;
  forecasts_endpoint: string;
  sources: Source[];
  limitations: string[];
};

export type JournalEntry = {
  seq: number;
  kind: string;
  at: string;
  summary: string;
  decision_id: string | null;
  order_id: string | null;
};

export type Journal = {
  entries: JournalEntry[];
  summary: {
    start_value_cad: string;
    value_cad: string;
    change_cad: string;
    costs_cad: string;
    market_cad: string;
    as_of: string;
    note: string;
  };
};

export type Evaluation = { decision: DecisionRecord; text: string; status: string };

export type AdvanceResult = {
  portfolio: Portfolio;
  evaluations: ({ rule_id: string; decision_id: string; action: string; status: string } | { rule_id: string; skipped: string })[];
};

export type ForecastRow = {
  forecast_id: string;
  instrument_id: string;
  name: string | null;
  currency: string;
  held: boolean;
  horizon_sessions: number;
  as_of: string;
  maturity_date: string | null;
  mean: string;
  sd: string;
  quantiles: Record<string, string>; // "0.05" .. "0.95" -> simple return
  expected_net: string;
  est_round_trip_cost: string;
  sd_floor_applied: boolean;
};

export type Calibration = {
  horizon_sessions: number;
  scored: number;
  no_outcome: number;
  in_80: number;
  in_90: number;
  mean_pinball: string | null;
  nominal: { in_80: string; in_90: string };
  note: string;
};

export type Forecasts = {
  model_id: string;
  model_version: number;
  model_note: string;
  as_of: string;
  session: number;
  horizons: number[];
  quantity: string;
  forecasts: ForecastRow[];
  coverage: { instrument_id: string; status: string; reason: string }[];
  calibration: Calibration[];
  recent_outcomes: {
    forecast_id: string;
    instrument_id: string;
    horizon_sessions: number;
    made_at: string;
    q10: string;
    q90: string;
    realized_return: string;
    realized_date: string;
    in_80: boolean;
  }[];
  evidence: string;
  sources: Source[];
  limitations: string[];
};

export type Autoplay = {
  enabled: boolean;
  interval_seconds: number | null;
  next_step_at: string | null;
  updated_at: string | null;
  stopped_reason: string | null;
  note: string;
};

export type SystemStatus = {
  worker: {
    enabled: boolean;
    running: boolean;
    started_at: string | null;
    last_tick_at: string | null;
    tick_age_seconds: number | null;
    ticks: number;
    tick_seconds: number | null;
  };
  halted: boolean;
  halt_reason: string | null;
  integrity: { ok: boolean | null; checked_at: string | null; detail: string };
  jobs: { counts: Record<string, number>; failed: number; last_finished_at: string | null };
  forecast_store: { forecasts: number; scores: number };
  live_trading: false;
  real_orders_sent: number;
  worker_last_error: string | null;
  you?: {
    session: number;
    last_session: number;
    date: string;
    rules_job: string;
    forecast_job: string;
    autoplay: Autoplay;
  };
};

async function call<T>(path: string, init: RequestInit & { token?: string } = {}): Promise<T> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (init.token) headers.Authorization = `Bearer ${init.token}`;
  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}`, { ...init, headers });
  } catch {
    throw new ApiError(
      "OFFLINE",
      `Can't reach the Foldmark service at ${API_URL}.`,
      0,
      "Start it with `scripts/foldmark.sh start` (or `uv run axiom serve`), then try again.",
    );
  }
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const e = body?.error;
    if (e) throw new ApiError(e.code, e.message, res.status, e.recovery ?? "");
    throw new ApiError("HTTP_" + res.status, "The service rejected the request.", res.status);
  }
  return body as T;
}

const post = <T,>(path: string, token?: string, body: unknown = {}) =>
  call<T>(path, { method: "POST", token, body: JSON.stringify(body) });
const get = <T,>(path: string, token?: string) => call<T>(path, { token });

export const api = {
  health: () => get<{ status: string; live_trading: boolean; environment: string }>("/v1/health"),
  requestCode: (email: string) =>
    post<{ status: string; delivery: string; demo_ticket?: string }>("/v1/auth/request-code", undefined, { email }),
  // POST, so the inbox ticket stays out of URLs and therefore out of access and CDN logs.
  demoMailbox: (email: string, ticket: string) =>
    post<{ message: { subject: string; body: string; created_at: string } | null; warning: string }>(
      "/v1/dev/mailbox",
      undefined,
      { email, ticket },
    ),
  verify: (email: string, code: string) =>
    post<{ token: string; user_id: string; new_user: boolean; has_practice_account: boolean }>(
      "/v1/auth/verify",
      undefined,
      { email, code },
    ),
  logout: (t: string) => post<{ status: string }>("/v1/auth/logout", t),
  startSample: (t: string) => post<Portfolio>("/v1/practice/sample", t),
  portfolio: (t: string) => get<Portfolio>("/v1/portfolio", t),
  scan: (t: string) => get<Scan>("/v1/scan", t),
  ask: (t: string, message: string) => post<AskReply>("/v1/ask", t, { message }),
  consent: (t: string, draft_id: string, approval: "REVIEW_FIRST" | "AUTOMATIC") =>
    post<Portfolio>("/v1/rules/consent", t, { draft_id, approval, confirm: true }),
  revoke: (t: string, rule: string) => post<Portfolio>(`/v1/rules/${rule}/revoke`, t),
  evaluate: (t: string, rule: string) => post<Evaluation>(`/v1/rules/${rule}/evaluate`, t),
  proposals: (t: string) => get<{ proposals: ProposalSummary[] }>("/v1/proposals", t),
  // With sheet_digest (as Ask shows it), the approval is bound to that exact order sheet.
  approve: (t: string, id: string, sheet_digest?: string) =>
    post<ApproveResult>(`/v1/proposals/${encodeURIComponent(id)}/approve`, t, sheet_digest ? { confirm: true, sheet_digest } : { confirm: true }),
  practiceRun: (t: string, run_id: string) => post<PracticeRunResult>("/v1/practice/run", t, { run_id, confirm: true }),
  receipt: (t: string, id: string) => get<ReceiptRecord>(`/v1/receipts/${encodeURIComponent(id)}`, t),
  askTools: (t: string) =>
    get<{
      tools: { name: string; kind: string; description: string }[];
      kinds: Record<string, string>;
      commands_outside_chat: string[];
      deterministic_flows: string[];
      language_model: { enabled: boolean; provider: string | null; model: string | null; note: string };
    }>("/v1/ask/tools", t),
  advance: (t: string, sessions = 1) => post<AdvanceResult>("/v1/practice/advance", t, { sessions }),
  pause: (t: string) => post<Portfolio & { pause_receipt: string }>("/v1/account/pause", t),
  resume: (t: string) => post<Portfolio>("/v1/account/resume", t),
  orders: (t: string) => get<{ orders: Order[] }>("/v1/orders", t),
  cancel: (t: string, id: string) => post<{ orders: Order[] }>(`/v1/orders/${id}/cancel`, t),
  journal: (t: string) => get<Journal>("/v1/journal", t),
  decision: (t: string, id: string) => get<Explained>(`/v1/decisions/${id}`, t),
  forecasts: (t: string, horizon: number) => get<Forecasts>(`/v1/forecasts?horizon=${horizon}`, t),
  status: (t: string) => get<SystemStatus>("/v1/system/status", t),
  autoplay: (t: string, enabled: boolean, interval_seconds = 15) =>
    post<Autoplay>("/v1/practice/autoplay", t, { enabled, interval_seconds }),
};
