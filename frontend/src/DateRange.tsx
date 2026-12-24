import type { Dates } from "./App";
import { Field } from "./ui";

export function DateRange({ dates, setDates }: { dates: Dates; setDates: (d: Dates) => void }) {
  return (
    <>
      <Field label="From">
        <input
          type="date"
          required
          value={dates.start}
          onChange={(e) => setDates({ ...dates, start: e.target.value })}
        />
      </Field>
      <Field label="To">
        <input
          type="date"
          required
          min={dates.start}
          value={dates.end}
          onChange={(e) => setDates({ ...dates, end: e.target.value })}
        />
      </Field>
    </>
  );
}
