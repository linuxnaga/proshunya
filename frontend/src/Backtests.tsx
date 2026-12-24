import { useState } from "react";
import { type Outcome, type Run, type RunDetail, call } from "./api";
import type { Dates } from "./App";
import { DateRange } from "./DateRange";
import { Message, money, tone, useAction, useLoad } from "./ui";

const REASONS: Record<string, string> = {
  take_profit: "Take profit",
  break_even: "Break-even",
  max_loss: "Maximum loss",
  time_limit: "Longest hold",
  data_ended: "Prices ended",
};
const STATUS: Record<Outcome["status"], string> = {
  traded: "Traded",
  not_triggered: "Cancelled",
  rejected: "Rejected",
  no_data: "No price",
};

function Result({ run }: { run: RunDetail }) {
  const [onlyTrades, setOnlyTrades] = useState(true);
  const s = run.summary;
  const rows = run.outcomes.filter((o) => !onlyTrades || o.status === "traded");
  const figures: [string, string, string?][] = [
    ["Net result", money(s.net_profit), tone(s.net_profit)],
    ["Win rate", s.win_rate_pct === null ? "–" : `${s.win_rate_pct}%`],
    ["Average gain", money(s.average_gain)],
    ["Average loss", money(s.average_loss)],
    ["Average trade", money(s.average_result), tone(s.average_result)],
    ["Largest fall", `${s.max_drawdown_pct}%`],
  ];
  return (
    <section aria-label="Backtest result">
      <h2>
        {run.start} to {run.end}
      </h2>
      {s.sources.includes("sample") && (
        <p className="notice bad">
          This run uses made-up prices. It shows how the app works and says nothing about real
          trading.
        </p>
      )}
      <dl className="figures">
        {figures.map(([label, value, style]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd className={style}>{value}</dd>
          </div>
        ))}
      </dl>
      <p>
        {s.trades} trades over {s.days} days, {s.not_triggered} cancelled after the first minute,{" "}
        {s.rejected} rejected by a limit, {s.no_data} without an opening price.
        {s.trades > 0 &&
          ` Exits: ${Object.entries(s.exits)
            .map(([k, n]) => `${REASONS[k] ?? k} ${n}`)
            .join(", ")}.`}
      </p>
      <label className="check">
        <input
          type="checkbox"
          checked={onlyTrades}
          onChange={(e) => setOnlyTrades(e.target.checked)}
        />
        Show only completed trades
      </label>
      <div className="scroll tall">
        <table>
          <thead>
            <tr>
              <th>Day</th>
              <th>Symbol</th>
              <th>Status</th>
              <th>Reason</th>
              <th className="num">Shares</th>
              <th className="num">Entry</th>
              <th className="num">Exit</th>
              <th className="num">Minutes</th>
              <th className="num">Result</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((o) => (
              <tr key={o.day + o.symbol}>
                <td>{o.day}</td>
                <td>{o.symbol}</td>
                <td>{STATUS[o.status]}</td>
                <td>{REASONS[o.detail] ?? o.detail}</td>
                <td className="num">{o.shares || "–"}</td>
                <td className="num">{money(o.entry_price)}</td>
                <td className="num">{money(o.exit_price)}</td>
                <td className="num">{o.minutes_held ?? "–"}</td>
                <td className={`num ${tone(o.profit)}`}>
                  {o.status === "traded" ? money(o.profit) : "–"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

export function Backtests({ dates, setDates }: { dates: Dates; setDates: (d: Dates) => void }) {
  const [runs, setRuns] = useState<Run[]>([]);
  const [open, setOpen] = useState<RunDetail | null>(null);
  const { busy, notice, run } = useAction();
  const show = async (id: number) => setOpen(await call<RunDetail>("GET", `/backtests/${id}`));
  const refresh = async () => {
    const all = await call<Run[]>("GET", "/backtests");
    setRuns(all);
    return all;
  };
  const loadError = useLoad(async () => {
    const [latest] = await refresh();
    if (latest) await show(latest.id);
  });

  return (
    <>
      <h1>Backtests</h1>
      <p className="lead">
        Replays the saved rules on past prices, using each day's pre-market list. No orders are sent.
      </p>
      <form
        className="row"
        onSubmit={(e) => {
          e.preventDefault();
          void run(async () => {
            const created = await call<Run>("POST", "/backtests", dates);
            await refresh();
            await show(created.id);
          });
        }}
      >
        <DateRange dates={dates} setDates={setDates} />
        <button disabled={busy}>Run backtest</button>
      </form>
      <Message notice={notice ?? loadError} />
      {open ? (
        <Result key={open.id} run={open} />
      ) : (
        <p className="empty">No backtests yet. To try one, load made-up prices on the Prices page.</p>
      )}
      {runs.length > 1 && (
        <section>
          <h2>Earlier runs</h2>
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  <th>Run on</th>
                  <th>Dates</th>
                  <th className="num">Trades</th>
                  <th className="num">Win rate</th>
                  <th className="num">Net result</th>
                  <th aria-label="Actions" />
                </tr>
              </thead>
              <tbody>
                {runs
                  .filter((r) => r.id !== open?.id)
                  .map((r) => (
                    <tr key={r.id}>
                      <td>{new Date(r.created_at).toLocaleString()}</td>
                      <td>
                        {r.start} to {r.end}
                      </td>
                      <td className="num">{r.summary.trades}</td>
                      <td className="num">
                        {r.summary.win_rate_pct === null ? "–" : `${r.summary.win_rate_pct}%`}
                      </td>
                      <td className={`num ${tone(r.summary.net_profit)}`}>
                        {money(r.summary.net_profit)}
                      </td>
                      <td className="actions">
                        <button
                          className="quiet"
                          disabled={busy}
                          onClick={() => void run(() => show(r.id))}
                        >
                          Open
                        </button>
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </>
  );
}
