export type Rules = Record<string, string | number>;
export type DayList = { day: string; symbols: string[] };
export type Status = { needs_setup: boolean; email: string | null };
export type PriceStatus = {
  alpaca_ready: boolean;
  feed: string;
  rows: { day: string; symbol: string; problems: string[] }[];
};
export type Summary = {
  days: number;
  trades: number;
  winners: number;
  losers: number;
  not_triggered: number;
  rejected: number;
  no_data: number;
  win_rate_pct: string | null;
  average_gain: string | null;
  average_loss: string | null;
  average_result: string | null;
  net_profit: string;
  final_equity: string;
  max_drawdown_pct: string;
  exits: Record<string, number>;
  sources: string[];
};
export type Run = { id: number; created_at: string; start: string; end: string; summary: Summary };
export type Outcome = {
  day: string;
  symbol: string;
  status: "traded" | "not_triggered" | "rejected" | "no_data";
  detail: string;
  shares: number;
  entry_price: string | null;
  exit_price: string | null;
  minutes_held: number | null;
  profit: string;
};
export type RunDetail = Run & { rules: Rules; outcomes: Outcome[] };

export type PaperStatus = {
  alpaca_ready: boolean;
  enabled: boolean;
  running: boolean;
  problem: string | null;
  trades: {
    day: string;
    symbol: string;
    status: "pending" | "holding" | "closed" | "not_triggered" | "rejected";
    detail: string;
    planned_shares: string;
    shares: string;
    trigger_price: string | null;
    entry_price: string | null;
    exit_price: string | null;
    profit: string | null;
  }[];
  events: { id: number; at: string; symbol: string | null; text: string }[];
};

type Group = {
  trades: number;
  winners: number;
  net_profit: string;
  average_return_pct: string | null;
};
export type RankingStatus = {
  claude_ready: boolean;
  comparison: { days: number; picked: Group; others: Group; all: Group };
  rankings: {
    id: number;
    day: string;
    created_at: string;
    status: "ok" | "invalid" | "failed";
    problem: string | null;
    model: string | null;
    scores: { symbol: string; score: number; reason: string; picked: boolean }[];
  }[];
};

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

function explain(detail: unknown, status: number): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((d) => {
        const field = d.loc?.length > 1 ? `${String(d.loc.at(-1)).replaceAll("_", " ")}: ` : "";
        return field + String(d.msg).replace(/^Value error, /, "");
      })
      .join(". ");
  }
  return `The server answered with an error (${status}).`;
}

export async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers: body === undefined ? {} : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError("The app cannot be reached. Check that it is running.", 0);
  }
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    throw new ApiError(explain(data?.detail, response.status), response.status);
  }
  return (response.status === 204 ? undefined : await response.json()) as T;
}
