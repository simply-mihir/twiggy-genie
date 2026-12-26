import { useLayoutEffect, useSyncExternalStore } from "react";

export type Theme = "light" | "dark";
const KEY = "theme", root = document.documentElement, told = new Set<() => void>();
const device = typeof matchMedia === "function" ? matchMedia("(prefers-color-scheme: dark)") : undefined;
let picked = read(), staged = false;

function read(): Theme | undefined {
  try { const t = localStorage.getItem(KEY); return t === "light" || t === "dark" ? t : undefined; } catch { return undefined; } // storage may be off
}
/** What someone picked. Until then the opening page is a dark theatre, and everything else follows the device. */
const theme = (): Theme => picked ?? (staged || device?.matches ? "dark" : "light");
function show() { root.dataset.theme = theme(); told.forEach((f) => f()); }

export function pick(t: Theme) {
  picked = t;
  try { localStorage.setItem(KEY, t); } catch { /* then it lasts until the page is closed */ }
  show();
}
show();
device?.addEventListener?.("change", show);
addEventListener("storage", (e) => { if (e.key === KEY || e.key === null) { picked = read(); show(); } }); // picked in another tab

/** For as long as the opening page is there. */
export function useStage() {
  useLayoutEffect(() => { staged = true; show(); return () => { staged = false; show(); }; }, []);
}

const listen = (f: () => void) => { told.add(f); return () => { told.delete(f); }; };

/** Dark or light, for every page and the next visit. */
export function ThemeToggle() {
  const dark = useSyncExternalStore(listen, theme) === "dark";
  return (
    <button type="button" className="icon theme" role="switch" aria-checked={dark} aria-label="Dark mode" title={dark ? "Switch to light mode" : "Switch to dark mode"} onClick={() => pick(dark ? "light" : "dark")}>
      <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        {dark ? <path d="M20 14.2A8.3 8.3 0 1 1 9.8 4a6.6 6.6 0 0 0 10.2 10.2Z" />
          : <><circle cx="12" cy="12" r="4.2" /><path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4" /></>}</svg>
    </button>
  );
}
