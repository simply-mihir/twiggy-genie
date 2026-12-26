import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { api, messageOf, type Options, type Profile } from "./api";
import { ProfileFields, readProfile } from "./ProfileFields";
import { Tour } from "./Tour";

export function Auth({ options, onDone }: { options: Options; onDone: (p: Profile) => void }) {
  const [door, setDoor] = useState<"login" | "signup">();
  const [error, setError] = useState("");
  const [opening, setOpening] = useState(false);
  const enter = useCallback((signUp: boolean) => { setError(""); setDoor(signUp ? "signup" : "login"); }, []);
  async function demo() {
    setError("");
    setOpening(true);
    try { onDone(await api<Profile>("/auth/demo", "POST")); } catch (x) {
      setError(messageOf(x));
      setOpening(false);
      setDoor((d) => d ?? "signup"); // where the reason can be read, and an account can be made instead
    }
  }
  return (
    <>
      <Tour onEnter={enter} onDemo={demo} opening={opening} paused={!!door} />
      {door && <Door options={options} signUp={door === "signup"} onDemo={demo} opening={opening} refused={error} onDone={onDone} onClose={() => setDoor(undefined)} />}
    </>
  );
}

type DoorProps = { options: Options; signUp: boolean; onDemo: () => void; opening: boolean; refused: string; onDone: (p: Profile) => void; onClose: () => void };

function Door({ options, signUp, onDemo, opening, refused, onDone, onClose }: DoorProps) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [signingUp, setSigningUp] = useState(signUp);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => { if (!dialog.current?.open) dialog.current?.showModal(); }, []);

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
    <dialog ref={dialog} className="door" aria-labelledby="door-title" onClose={onClose}
      onClick={(e) => { if (e.target === dialog.current) dialog.current?.close(); }}>
      <div>
        <button className="quiet shut" type="button" onClick={() => dialog.current?.close()}>Close</button>
        <h2 id="door-title">{signingUp ? "Create your account" : "Welcome back"}</h2>
        <p className="muted">{signingUp ? "Genie uses this to leave out what you don't eat." : "Your cart and orders are where you left them."}</p>
        <p className="muted">Just looking? <button className="link" type="button" disabled={opening || busy} onClick={onDemo}>{opening ? "Opening the demo…" : "Try the demo"}</button> with no sign-up.</p>
        <form onSubmit={submit} noValidate>
          <label>Email <input name="email" type="email" autoComplete="email" required /></label>
          <label>Password <input name="password" type="password" minLength={8} required
            autoComplete={signingUp ? "new-password" : "current-password"} /></label>
          {signingUp && <ProfileFields options={options} />}
          <p className="error" role="alert">{error || refused}</p>
          <button className="primary" disabled={busy || opening}>{signingUp ? "Create account" : "Log in"}</button>
        </form>
        <button className="link" type="button" onClick={() => { setSigningUp(!signingUp); setError(""); }}>
          {signingUp ? "Have an account? Log in" : "New here? Create an account"}
        </button>
      </div>
    </dialog>
  );
}
