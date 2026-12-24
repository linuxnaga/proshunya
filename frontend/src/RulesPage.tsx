import { useState } from "react";
import { type Rules, call } from "./api";
import { Field, Message, useAction, useLoad } from "./ui";

const GROUPS: { title: string; fields: [key: string, label: string, hint: string][] }[] = [
  {
    title: "Buy",
    fields: [
      [
        "trigger_offset",
        "Trigger above the opening price ($)",
        "Must be reached in the first minute, or the order is cancelled",
      ],
    ],
  },
  {
    title: "Sell",
    fields: [
      ["take_profit", "Take profit per share ($)", "0.51 comes from the example site"],
      ["breakeven_after_minutes", "Wait before break-even exit (minutes)", "Then sells once the entry price is available"],
      ["max_loss", "Maximum loss per share ($)", "A falling price can still pass this level"],
      ["max_hold_minutes", "Longest hold (minutes)", "Then sells at any price"],
    ],
  },
  {
    title: "Limits and costs",
    fields: [
      ["starting_cash", "Starting cash ($)", "Simulated money"],
      ["max_position_pct", "Largest position (% of portfolio)", ""],
      ["max_daily_loss_pct", "Daily loss limit (% of portfolio)", "Adds up the planned loss of every order"],
      ["ai_picks", "AI picks per day", "Only used to compare results"],
      ["slippage", "Estimated cost per share ($)", "Applied to each fill that is not a limit order"],
    ],
  },
];

export function RulesPage() {
  const [rules, setRules] = useState<Rules | null>(null);
  const { busy, notice, run } = useAction();
  const loadError = useLoad(async () => setRules(await call<Rules>("GET", "/rules")));
  return (
    <>
      <h1>Trading rules</h1>
      <p className="lead">
        The one-minute trigger and the $0.51 target come from the example site. The other values are
        starting assumptions. New backtests use the saved values.
      </p>
      <Message notice={notice ?? loadError} />
      {rules && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void run(async () => {
              setRules(await call<Rules>("PUT", "/rules", rules));
              return "Rules saved.";
            });
          }}
        >
          {GROUPS.map((g) => (
            <fieldset key={g.title}>
              <legend>{g.title}</legend>
              {g.fields.map(([key, label, hint]) => (
                <Field key={key} label={label} hint={hint}>
                  <input
                    type="number"
                    step={key.endsWith("minutes") || key === "ai_picks" ? 1 : "any"}
                    min={0}
                    required
                    value={rules[key]}
                    onChange={(e) => setRules({ ...rules, [key]: e.target.value })}
                  />
                </Field>
              ))}
            </fieldset>
          ))}
          <button disabled={busy}>Save rules</button>
        </form>
      )}
    </>
  );
}
