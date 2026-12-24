import { useEffect, useState } from "react";
import { type PaperStatus, call } from "./api";
import { Message, money, tone, useAction } from "./ui";

const STATUS = {
  pending: "Waiting to buy",
  holding: "Holding",
  closed: "Closed",
  not_triggered: "Cancelled",
  rejected: "Rejected",
};

export function Paper() {
  const [status, setStatus] = useState<PaperStatus | null>(null);
  const action = useAction();
  const refresh = useAction();
  const load = async () => setStatus(await call<PaperStatus>("GET", "/paper"));

  useEffect(() => {
    void refresh.run(load);
    const timer = setInterval(() => void refresh.run(load), 5000);
    return () => clearInterval(timer);
  }, [refresh.run]);

  const send = (path: string, done: string) =>
    void action.run(async () => {
      await call("POST", `/paper/${path}`);
      await load();
      return done;
    });

  if (!status) return <Message notice={refresh.notice} />;
  const open = status.trades.filter((t) => t.status === "pending" || t.status === "holding");
  const closed = status.trades.filter((t) => t.profit !== null);
  const total = String(closed.reduce((sum, t) => sum + Number(t.profit), 0));

  return (
    <>
      <h1>Paper trading</h1>
      <p className="lead">
        Runs the saved rules on your Alpaca paper account at 09:30 New York time, using that day's
        pre-market list. No real money is used.
      </p>
      <p className="state">
        {status.enabled ? "On" : "Off"}
        {open.length > 0 && `, ${open.length} open`}
      </p>
      {!status.alpaca_ready && (
        <p className="notice bad">
          Add your Alpaca paper keys to the .env file, then restart the app.
        </p>
      )}
      {!status.running && (
        <p className="notice bad">
          The trader is not running, so orders are not being placed or followed. Restart the app
          {open.length > 0 && ", and check your open positions on Alpaca's website"}.
        </p>
      )}
      {status.running && status.problem && <p className="notice bad">{status.problem}</p>}
      <div className="row">
        <button
          disabled={action.busy || status.enabled || !status.alpaca_ready}
          onClick={() => send("start", "Paper trading is on.")}
        >
          Start
        </button>
        <button
          className="danger"
          disabled={action.busy || !status.enabled}
          onClick={() =>
            send("stop", "New buys are blocked. Waiting ones are being cancelled, and sell orders stay in place.")
          }
        >
          Stop
        </button>
        <button
          className="secondary"
          disabled={action.busy || open.length === 0}
          onClick={() =>
            confirm("Stop, and sell every open paper position at the market price?") &&
            send("sell-all", "Stopped. Open positions are being sold.")
          }
        >
          Stop and sell everything
        </button>
      </div>
      <Message notice={action.notice ?? refresh.notice} />

      <h2>Trades</h2>
      {status.trades.length === 0 ? (
        <p className="empty">No paper trades yet.</p>
      ) : (
        <>
          {closed.length > 0 && (
            <p>
              Result of the {closed.length} closed trades shown:{" "}
              <strong className={tone(total)}>{money(total)}</strong>, before fees.
            </p>
          )}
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
                  <th className="num">Result</th>
                </tr>
              </thead>
              <tbody>
                {status.trades.map((t) => (
                  <tr key={t.day + t.symbol}>
                    <td>{t.day}</td>
                    <td>{t.symbol}</td>
                    <td>{STATUS[t.status]}</td>
                    <td className="wrap">{t.detail || "–"}</td>
                    <td className="num">{t.entry_price ? t.shares : t.planned_shares}</td>
                    <td className="num">{money(t.entry_price)}</td>
                    <td className="num">{money(t.exit_price)}</td>
                    <td className={`num ${tone(t.profit)}`}>{money(t.profit)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}

      <h2>Journal</h2>
      {status.events.length === 0 ? (
        <p className="empty">Nothing has happened yet.</p>
      ) : (
        <ul className="journal">
          {status.events.map((e) => (
            <li key={e.id}>
              <time dateTime={e.at}>{new Date(e.at).toLocaleString()}</time>
              {e.symbol && <strong>{e.symbol} </strong>}
              {e.text}
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
