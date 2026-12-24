import { useState } from "react";
import { type PriceStatus, call } from "./api";
import type { Dates } from "./App";
import { DateRange } from "./DateRange";
import { FileButton, Message, useAction } from "./ui";

export function Prices({ dates, setDates }: { dates: Dates; setDates: (d: Dates) => void }) {
  const [status, setStatus] = useState<PriceStatus | null>(null);
  const { busy, notice, run } = useAction();
  const check = async (d: Dates) =>
    setStatus(await call<PriceStatus>("GET", `/prices?start=${d.start}&end=${d.end}`));
  const bad = status?.rows.filter((r) => r.problems.length) ?? [];

  return (
    <>
      <h1>Prices</h1>
      <p className="lead">
        Backtests need one-minute prices from the market open for every symbol on your lists.
        Download them from Alpaca, import a CSV file, or try the app with made-up prices.
      </p>
      <form
        className="row"
        onSubmit={(e) => {
          e.preventDefault();
          void run(() => check(dates));
        }}
      >
        <DateRange dates={dates} setDates={setDates} />
        <button disabled={busy}>Check prices</button>
        <button
          type="button"
          className="secondary"
          disabled={busy || !dates.start || !dates.end}
          onClick={() =>
            void run(async () => {
              const { bars } = await call<{ bars: number }>("POST", "/prices/download", dates);
              await check(dates);
              return `Downloaded ${bars} minutes of prices.`;
            })
          }
        >
          Download from Alpaca
        </button>
      </form>
      <div className="row">
        <FileButton
          label="Import CSV (symbol, time, open, high, low, close, volume)"
          disabled={busy}
          onText={(csv) =>
            void run(async () => {
              const { bars } = await call<{ bars: number }>("POST", "/prices/import", { csv });
              setStatus(null);
              return `Imported ${bars} minutes of prices.`;
            })
          }
        />
        <button
          type="button"
          className="secondary"
          disabled={busy}
          onClick={() =>
            void run(async () => {
              const sample = await call<Dates & { days: number }>("POST", "/prices/sample");
              const next = { start: sample.start, end: sample.end };
              setDates(next);
              await check(next);
              return `Added made-up prices for ${sample.days} days. They are only for trying the app.`;
            })
          }
        >
          Load made-up prices
        </button>
      </div>
      <Message notice={notice} />
      {status && (
        <>
          <p>
            <strong>
              {status.rows.length - bad.length} of {status.rows.length}
            </strong>{" "}
            symbol days are complete.
            {status.feed === "iex" &&
              " Alpaca's IEX feed covers one exchange, so quiet symbols can have missing minutes."}
          </p>
          {bad.length > 0 && (
            <div className="scroll">
              <table>
                <thead>
                  <tr>
                    <th>Day</th>
                    <th>Symbol</th>
                    <th>Problem</th>
                  </tr>
                </thead>
                <tbody>
                  {bad.map((r) => (
                    <tr key={r.day + r.symbol}>
                      <td>{r.day}</td>
                      <td>{r.symbol}</td>
                      <td className="wrap">{r.problems.join("; ")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </>
  );
}
