import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { api, messageOf, type Options, type Profile } from "./api";
import { Credits } from "./Credits";
import { ProfileFields, readProfile } from "./ProfileFields";

type Token = { id: string; label: string; expires_at: number };
type Props = { me: Profile; options: Options; onClose: () => void; onSaved: (p: Profile) => void };

export function ProfileDialog({ me, options, onClose, onSaved }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [error, setError] = useState("");
  const [fresh, setFresh] = useState("");
  const [tokens, setTokens] = useState<Token[]>([]);
  const load = useCallback(() => api<Token[]>("/tokens").then(setTokens).catch((e) => setError(messageOf(e))), []);

  useEffect(() => { if (!dialog.current?.open) dialog.current?.showModal(); load(); }, [load]);

  async function save(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const body: Record<string, unknown> = readProfile(new FormData(e.currentTarget));
    // Nothing about the place changed: leave it out, and the server keeps an exact location it already has.
    if (!("lat" in body) && body.area === me.area && body.city === me.city) delete body.area;
    try { onSaved(await api<Profile>("/me", "PUT", body)); } catch (x) { setError(messageOf(x)); }
  }
  const act = (work: () => Promise<unknown>) => work().then(load).catch((e) => setError(messageOf(e)));

  return (
    <dialog ref={dialog} onClose={onClose}>
      <form onSubmit={save} noValidate>
        <h2>Your profile</h2>
        {!me.email && <p className="muted">This is a demo account. It ends when you log out, or after a day.</p>}
        <ProfileFields options={options} profile={me} />
        <p className="error" role="alert">{error}</p>
        <div className="row"><button className="primary">Save</button><button type="button" onClick={onClose}>Close</button></div>
      </form>
      <hr />
      <h2>Use Twiggy in another assistant</h2>
      <p>Add this MCP server to Claude, Cursor or MCP Inspector with a token as the bearer header.</p>
      <code>{options.mcp_url}</code>
      <button type="button" onClick={() => act(async () =>
        setFresh((await api<{ token: string }>("/tokens", "POST", { label: "MCP client" })).token))}>Create token</button>
      {fresh && <div><p>Copy it now. It is shown once and lasts {me.email ? "30 days" : "a day"}.</p><code>{fresh}</code></div>}
      <ul className="tokens">
        {tokens.map((t) => (
          <li key={t.id}>{t.label}, expires {new Date(t.expires_at * 1000).toLocaleDateString("en-IN")}
            <button type="button" onClick={() => act(() => api(`/tokens/${t.id}`, "DELETE"))}>Revoke</button></li>
        ))}
      </ul>
      <hr />
      <button type="button" onClick={async () => {
        await api("/auth/logout", "POST").catch(() => {});
        sessionStorage.clear();
        location.reload();
      }}>Log out</button>
      <Credits />
    </dialog>
  );
}
