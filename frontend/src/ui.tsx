import { type ReactNode, useCallback, useEffect, useState } from "react";
import { ApiError } from "./api";

export type Notice = { kind: "good" | "bad"; text: string } | null;

/** Runs one action at a time and keeps its result message. */
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<Notice>(null);
  const run = useCallback(async (action: () => Promise<string | void>) => {
    setBusy(true);
    setNotice(null);
    try {
      const text = await action();
      if (text) setNotice({ kind: "good", text });
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) window.dispatchEvent(new Event("signed-out"));
      setNotice({ kind: "bad", text: e instanceof Error ? e.message : "Something went wrong" });
    } finally {
      setBusy(false);
    }
  }, []);
  return { busy, notice, run };
}

export function useLoad(load: () => Promise<void>) {
  const { notice, run } = useAction();
  // Pages load once, when they open. They refresh themselves after each change.
  useEffect(() => void run(load), []);
  return notice;
}

export function Message({ notice }: { notice: Notice }) {
  return (
    <p role="status" className={notice ? `notice ${notice.kind}` : "notice-empty"}>
      {notice?.text}
    </p>
  );
}

export function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label className="field">
      <span>{label}</span>
      {children}
      {hint && <small>{hint}</small>}
    </label>
  );
}

export function FileButton({
  label,
  disabled,
  onText,
}: {
  label: string;
  disabled: boolean;
  onText: (text: string) => void;
}) {
  return (
    <label className="file">
      <span>{label}</span>
      <input
        type="file"
        accept=".csv,text/csv"
        disabled={disabled}
        onChange={async (e) => {
          const input = e.currentTarget;
          const file = input.files?.[0];
          if (file) onText(await file.text());
          input.value = "";
        }}
      />
    </label>
  );
}

const dollars = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
export const money = (value: string | null) => (value === null ? "–" : dollars.format(Number(value)));
export const tone = (value: string | null) =>
  Number(value) > 0 ? "gain" : Number(value) < 0 ? "loss" : "";
