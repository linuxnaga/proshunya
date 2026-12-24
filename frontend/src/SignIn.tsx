import { useState } from "react";
import { call } from "./api";
import { Field, Message, useAction } from "./ui";

export function SignIn({ setup, onDone }: { setup: boolean; onDone: () => Promise<void> }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const { busy, notice, run } = useAction();
  return (
    <main className="signin">
      <h1>ProShunya</h1>
      <p>{setup ? "Create the account for this installation." : "Sign in to continue."}</p>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void run(async () => {
            await call("POST", setup ? "/auth/setup" : "/auth/login", { email, password });
            await onDone();
          });
        }}
      >
        <Field label="Email">
          <input
            type="email"
            autoComplete="username"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
          />
        </Field>
        <Field label="Password" hint={setup ? "At least 12 characters" : undefined}>
          <input
            type="password"
            autoComplete={setup ? "new-password" : "current-password"}
            required
            minLength={setup ? 12 : 1}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </Field>
        <button disabled={busy}>{setup ? "Create account" : "Sign in"}</button>
        <Message notice={notice} />
      </form>
    </main>
  );
}
