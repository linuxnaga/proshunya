import { useCallback, useEffect, useState } from "react";
import { type Status, call } from "./api";
import { Ranking } from "./Ranking";
import { Backtests } from "./Backtests";
import { Lists } from "./Lists";
import { Paper } from "./Paper";
import { Prices } from "./Prices";
import { RulesPage } from "./RulesPage";
import { SignIn } from "./SignIn";
import { Message, useAction } from "./ui";

export type Dates = { start: string; end: string };
const PAGES = {
  paper: "Paper trading",
  lists: "Pre-market lists",
  ranking: "AI ranking",
  backtests: "Backtests",
  prices: "Prices",
  rules: "Rules",
};
type Page = keyof typeof PAGES;

function pageFromAddress(): Page {
  const name = location.hash.slice(1);
  return name in PAGES ? (name as Page) : "paper";
}

export function App() {
  const [status, setStatus] = useState<Status | null>(null);
  const [page, setPage] = useState<Page>(pageFromAddress);
  const [dates, setDates] = useState<Dates>({ start: "", end: "" });
  const { notice, run } = useAction();
  const refresh = useCallback(
    async () => setStatus(await call<Status>("GET", "/auth/status")),
    [],
  );

  useEffect(() => {
    void run(refresh);
    const onHash = () => setPage(pageFromAddress());
    const onSignedOut = () => void run(refresh);
    window.addEventListener("hashchange", onHash);
    window.addEventListener("signed-out", onSignedOut);
    return () => {
      window.removeEventListener("hashchange", onHash);
      window.removeEventListener("signed-out", onSignedOut);
    };
  }, [run, refresh]);

  if (!status) return <Message notice={notice} />;
  if (!status.email) return <SignIn setup={status.needs_setup} onDone={refresh} />;
  return (
    <>
      <header>
        <strong>ProShunya</strong>
        <nav aria-label="Main">
          {Object.entries(PAGES).map(([key, label]) => (
            <a key={key} href={`#${key}`} aria-current={page === key ? "page" : undefined}>
              {label}
            </a>
          ))}
        </nav>
        <button
          className="quiet"
          onClick={() =>
            void run(async () => {
              await call("POST", "/auth/logout");
              await refresh();
            })
          }
        >
          Sign out
        </button>
      </header>
      <main>
        {page === "ranking" && <Ranking />}
        {page === "backtests" && <Backtests dates={dates} setDates={setDates} />}
        {page === "paper" && <Paper />}
        {page === "lists" && <Lists />}
        {page === "prices" && <Prices dates={dates} setDates={setDates} />}
        {page === "rules" && <RulesPage />}
      </main>
      <footer>Simulated trading for testing ideas. Not investment advice.</footer>
    </>
  );
}
