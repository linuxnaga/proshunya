import { useState } from "react";
import { type DayList, call } from "./api";
import { Field, FileButton, Message, useAction, useLoad } from "./ui";

export function Lists() {
  const [lists, setLists] = useState<DayList[]>([]);
  const [day, setDay] = useState("");
  const [text, setText] = useState("");
  const { busy, notice, run } = useAction();
  const refresh = async () => setLists(await call<DayList[]>("GET", "/lists"));
  const loadError = useLoad(refresh);

  const save = (target: string, symbols: string[]) =>
    run(async () => {
      const saved = await call<DayList>("PUT", `/lists/${target}`, { symbols });
      await refresh();
      return saved.symbols.length ? `Saved ${saved.symbols.length} symbols for ${target}.` : `Removed the list for ${target}.`;
    });

  return (
    <>
      <h1>Pre-market lists</h1>
      <p className="lead">
        Each trading day has its own list, in order of priority. Enter the list as it was before that
        day's open. Choosing symbols afterwards makes test results look better than they are.
      </p>
      <form
        className="row"
        onSubmit={(e) => {
          e.preventDefault();
          void save(day, text.split(/[\s,]+/).filter(Boolean));
        }}
      >
        <Field label="Trading day">
          <input type="date" required value={day} onChange={(e) => setDay(e.target.value)} />
        </Field>
        <Field label="Symbols">
          <input
            required
            placeholder="AAPL, MSFT, NVDA"
            value={text}
            onChange={(e) => setText(e.target.value)}
          />
        </Field>
        <button disabled={busy}>Save list</button>
        <FileButton
          label="Import CSV (date, symbol)"
          disabled={busy}
          onText={(csv) =>
            void run(async () => {
              const { days } = await call<{ days: number }>("POST", "/lists/import", { csv });
              await refresh();
              return `Imported lists for ${days} days.`;
            })
          }
        />
      </form>
      <Message notice={notice ?? loadError} />
      {lists.length === 0 ? (
        <p className="empty">No lists yet.</p>
      ) : (
        <div className="scroll">
          <table>
            <thead>
              <tr>
                <th>Day</th>
                <th>Symbols</th>
                <th aria-label="Actions" />
              </tr>
            </thead>
            <tbody>
              {lists.map((l) => (
                <tr key={l.day}>
                  <td>{l.day}</td>
                  <td className="wrap">{l.symbols.join(", ")}</td>
                  <td className="actions">
                    <button
                      className="quiet"
                      onClick={() => {
                        setDay(l.day);
                        setText(l.symbols.join(", "));
                        window.scrollTo({ top: 0 });
                      }}
                    >
                      Edit
                    </button>
                    <button
                      className="quiet"
                      disabled={busy}
                      onClick={() => confirm(`Remove the list for ${l.day}?`) && void save(l.day, [])}
                    >
                      Remove
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
