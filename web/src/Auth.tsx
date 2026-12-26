import { useState, type FormEvent } from "react";
import { api, messageOf, type Options, type Profile } from "./api";
import { Credits } from "./Credits";
import { Stage } from "./Stage";
import { ProfileFields, readProfile } from "./ProfileFields";

export function Auth({ options, onDone }: { options: Options; onDone: (p: Profile) => void }) {
  const [signingUp, setSigningUp] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    const login = { email: f.get("email"), password: f.get("password") };
    setError("");
    setBusy(true);
    try {
      onDone(await api<Profile>(signingUp ? "/auth/signup" : "/auth/login", "POST", signingUp ? { ...login, ...readProfile(f) } : login));
    } catch (x) {
      setError(messageOf(x));
      setBusy(false);
    }
  }

  return (
    <section className="auth">
      <strong className="brand">Twiggy</strong>
      <div className="copy">
        <h1>Say what <br />you crave</h1>
        <p className="muted">Tell Genie what you feel like eating. It knows your diet, your allergies and your budget, and never orders without a yes.</p>
        <form onSubmit={submit} noValidate>
          <label>Email <input name="email" type="email" autoComplete="email" required /></label>
          <label>Password <input name="password" type="password" minLength={8} required
            autoComplete={signingUp ? "new-password" : "current-password"} /></label>
          {signingUp && <ProfileFields options={options} />}
          <p className="error" role="alert">{error}</p>
          <button className="primary" disabled={busy}>{signingUp ? "Create account" : "Log in"}</button>
        </form>
        <button className="link" type="button" onClick={() => { setSigningUp(!signingUp); setError(""); }}>
          {signingUp ? "Have an account? Log in" : "New here? Create an account"}
        </button>
      </div>
      <Stage />
      <Credits />
    </section>
  );
}
