import { useState } from "react";
import { type RankingStatus, call } from "./api";
import { Message, money, tone, useLoad } from "./ui";

export function Ranking() {
  const [data, setData] = useState<RankingStatus | null>(null);
  const [chosen, setChosen] = useState<number | null>(null);
  const error = useLoad(async () =>
    setData(await call<RankingStatus>("GET", "/paper/rankings")),
  );
  if (!data) return <Message notice={error} />;

  const { comparison: c, rankings } = data;
  const shown = rankings.find((r) => r.id === chosen) ?? rankings[0];
  const groups = [
    ["AI picks", c.picked],
    ["Not picked", c.others],
    ["Full list", c.all],
  ] as const;

  return (
    <>
      <h1>AI ranking</h1>
      <p className="lead">
        Before the open, Claude scores each symbol on the day's list. Every symbol is still traded
        by the same rules, so you can see whether the AI's picks do better than the rest.
      </p>
      {!data.claude_ready && (
        <p className="notice bad">
          To turn this on, add ANTHROPIC_API_KEY to the .env file, then restart the app.
        </p>
      )}

      <h2>Results so far</h2>
      {c.days === 0 ? (
        <p className="empty">Results appear after the first ranked day with closed paper trades.</p>
      ) : (
        <>
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  <th>Group</th>
                  <th className="num">Trades</th>
                  <th className="num">Winners</th>
                  <th className="num">Average return</th>
                  <th className="num">Net result</th>
                </tr>
              </thead>
              <tbody>
                {groups.map(([label, g]) => (
                  <tr key={label}>
                    <td>{label}</td>
                    <td className="num">{g.trades}</td>
                    <td className="num">{g.winners}</td>
                    <td className={`num ${tone(g.average_return_pct)}`}>
                      {g.average_return_pct === null ? "–" : `${g.average_return_pct}%`}
                    </td>
                    <td className={`num ${tone(g.net_profit)}`}>{money(g.net_profit)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p>
            {c.days} trading {c.days === 1 ? "day" : "days"} so far, before fees. The plan is at
            least 8 weeks (about 40 days). Differences over a few days are mostly luck.
          </p>
        </>
      )}

      <h2>Scores</h2>
      {!shown ? (
        <p className="empty">No rankings yet.</p>
      ) : (
        <>
          <label className="field narrow">
            <span>Ranking</span>
            <select value={shown.id} onChange={(e) => setChosen(Number(e.target.value))}>
              {rankings.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.day}, {new Date(r.created_at).toLocaleTimeString()}
                  {r.status !== "ok" && " (not used)"}
                </option>
              ))}
            </select>
          </label>
          {shown.status !== "ok" ? (
            <p className="notice bad">This ranking was not used. {shown.problem}.</p>
          ) : (
            <div className="scroll">
              <table>
                <thead>
                  <tr>
                    <th className="num">Score</th>
                    <th>Symbol</th>
                    <th>AI pick</th>
                    <th>Reason</th>
                  </tr>
                </thead>
                <tbody>
                  {shown.scores.map((s) => (
                    <tr key={s.symbol}>
                      <td className="num">{s.score}</td>
                      <td>{s.symbol}</td>
                      <td>{s.picked ? "Yes" : "No"}</td>
                      <td className="wrap">{s.reason}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {shown.model && <p className="small">Scored by {shown.model}.</p>}
        </>
      )}
    </>
  );
}
