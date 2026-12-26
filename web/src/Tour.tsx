import { useCallback, useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { Credits } from "./Credits";
import credits from "./dishes/credits.json";
import { DishPhoto } from "./Dish";
import examples from "./examples.json";
import { kitchen, type Dish, type Kitchen } from "./kitchen";
import { glide, still } from "./motion";
import { ThemeToggle, useStage } from "./theme";

const FILES = import.meta.glob<string>("./stage/*", { eager: true, query: "?url", import: "default" });
const photos = (name: string) => ({ whole: FILES[`./stage/${name}.webp`], empty: FILES[`./stage/${name}-empty.webp`], pieces: FILES[`./stage/${name}-pieces.png`], under: FILES[`./stage/${name}-under.webp`] });
const DISHES: Dish[] = [
  { ...photos("hyderabadi-chicken-biryani"), wide: { x: .7, y: .58, w: .6, h: .8 }, tall: { x: .52, y: .79, w: 1.06, h: .4 }, mouth: [.36, .3, .27], fire: 1, steam: .5 },
  { ...photos("masala-dosa"), wide: { x: .71, y: .56, w: .56, h: .84 }, tall: { x: .5, y: .79, w: .94, h: .44 }, mouth: [.52, .42, .3], fire: 0, steam: .55 },
  { ...photos("kadai-paneer"), corner: true, wide: { x: 0, y: 0, w: .66, h: .84 }, tall: { x: 0, y: 0, w: 1.12, h: .42 }, mouth: [.36, .4, .27], fire: 1, steam: .4 },
  { ...photos("gulab-jamun"), wide: { x: .72, y: .58, w: .54, h: .9 }, tall: { x: .5, y: .84, w: .98, h: .5 }, mouth: [.5, .45, .3], fire: 0, steam: .3 },
];
const TABS = ["Biryani", "Dosa", "Paneer", "Gulab jamun", "Menu"];
const rupees = (n: number) => `₹${n.toLocaleString("en-IN")}`;
const plain = (name: string) => name.split(" (")[0];
const { biryani, dosa, jamun } = examples;
const HEAT = { Mild: examples.mild, Medium: examples.medium, Hot: examples.hot };

/** Nothing will move, or nothing can: then everything is there from the start. */
const plainly = () => still() || typeof ResizeObserver === "undefined";

/** Words that are typed as you watch. A screen reader gets them whole. */
function Typed({ text }: { text: string }) {
  const [n, setN] = useState(still() ? text.length : 0);
  useEffect(() => {
    if (still()) return setN(text.length);
    let i = 0;
    const timer = setInterval(() => { setN(++i); if (i >= text.length) clearInterval(timer); }, 900 / text.length);
    return () => clearInterval(timer);
  }, [text]);
  return <><span className="sr">{text}</span><span aria-hidden="true">{text.slice(0, n)}<span className="unsaid">{text.slice(n)}</span></span></>;
}

function Sample({ ask, steps, children }: { ask: string; steps: string[]; children: ReactNode }) {
  return (
    <figure className="sample">
      <figcaption>For example</figcaption>
      <p className="said"><span>You ask:</span> <Typed text={`“${ask}”`} /></p>
      <ul className="did">{steps.map((s) => <li key={s}>{s}</li>)}</ul>
      <div className="answer">{children}</div>
    </figure>
  );
}

function Spice({ onStoke }: { onStoke: (amount: number) => void }) {
  const [level, setLevel] = useState<keyof typeof HEAT>("Medium");
  const pick = HEAT[level];
  return (
    <>
      <p>{plain(pick.dish)} from {pick.from}, {rupees(pick.price)}, <b key={level} className="count">spice {pick.spice}/5</b>. Shall I place this order?</p>
      <div className="segments" role="group" aria-label="Spice">
        {(Object.keys(HEAT) as (keyof typeof HEAT)[]).map((l) => (
          <button key={l} type="button" aria-pressed={l === level} onClick={() => { setLevel(l); onStoke({ Mild: .25, Medium: .55, Hot: 1 }[l]); }}>{l}</button>
        ))}
      </div>
    </>
  );
}

function Consent() {
  const [said, setSaid] = useState<"yes" | "no">();
  return (
    <>
      <p>4 × {jamun.dish} from {jamun.from}, {rupees(4 * jamun.price)}. Shall I place this order?</p>
      {said ? <p className="outcome" role="status">{said === "yes" ? "That yes is what places an order. This one was only an example." : "Then nothing is ordered."}</p>
        : <div className="row"><button type="button" onClick={() => setSaid("yes")}>Yes, place it</button><button type="button" onClick={() => setSaid("no")}>No</button></div>}
    </>
  );
}

const Title = ({ as: Tag, lines }: { as: "h1" | "h2"; lines: [string, string] }) => (
  <Tag>{lines.map((l, i) => <span key={l}><i style={{ "--i": i } as CSSProperties}>{l}{i === 0 && " "}</i></span>)}</Tag>
);

type Props = { onEnter: (signUp: boolean) => void; onDemo: () => void; opening: boolean; paused: boolean };

/** The first page: one dish on each screen, built from its own pieces, with what Genie does told beside it. */
export function Tour({ onEnter, onDemo, opening, paused }: Props) {
  const main = useRef<HTMLElement>(null), table = useRef<HTMLCanvasElement>(null), air = useRef<HTMLCanvasElement>(null);
  const cook = useRef<Kitchen>(null), at = useRef(0), held = useRef(paused);
  held.current = paused;
  useStage();
  const [active, setActive] = useState(0);
  const [runs, setRuns] = useState<number[]>(() => DISHES.map(() => (plainly() ? 1 : 0)));

  const goTo = useCallback((k: number) => {
    const s = main.current?.children[k] as HTMLElement | undefined;
    if (s) { at.current = k; glide(s.offsetTop); }
  }, []);

  useEffect(() => {
    if (typeof ResizeObserver === "undefined") return; // nothing to draw on
    const sections = [...main.current!.children] as HTMLElement[], root = document.documentElement;
    const run = (k: number) => setRuns((r) => r.map((n, i) => (i === k ? n + 1 : n)));
    root.classList.add("touring");
    cook.current = kitchen(table.current!, air.current!, sections, DISHES, run);
    const seen = new IntersectionObserver((all) => all.forEach((e) => {
      const k = sections.indexOf(e.target as HTMLElement);
      if (e.isIntersecting) { at.current = k; setActive(k); e.target.classList.add("on"); }
    }), { threshold: 0.5, rootMargin: "0px" });
    sections.forEach((s) => seen.observe(s));
    // The words must not wait for the pictures for ever.
    const patience = setTimeout(() => setRuns((r) => r.map((n) => n || 1)), 5000);

    // One turn of the wheel is one dish. The slowing tail of a trackpad's swipe is not a second turn.
    let last = 0, before = 0, until = 0;
    const step = (dir: number, e: Event) => {
      const k = at.current, s = sections[k];
      if (held.current || !sections[k + dir]) return false;
      if (dir > 0 ? s.offsetTop + s.offsetHeight > scrollY + innerHeight + 2 : scrollY > s.offsetTop + 2) return false; // more of this one to read
      e.preventDefault();
      return true;
    };
    const wheel = (e: WheelEvent) => {
      const dir = Math.sign(e.deltaY), size = Math.abs(e.deltaY) * (e.deltaMode ? 33 : 1), now = performance.now();
      if (!dir || e.ctrlKey || Math.abs(e.deltaX) > size || !step(dir, e)) return;
      const push = now - last > 180 || size > before * 1.35 + 2 || (now > until + 300 && size >= 8 && size >= before * .98);
      last = now; before = size;
      if (now < until || !push) return;
      until = now + 950;
      goTo(at.current + dir);
    };
    const key = (e: KeyboardEvent) => {
      const dir = { ArrowDown: 1, PageDown: 1, ArrowUp: -1, PageUp: -1 }[e.key] ?? (e.key === " " && e.target === document.body ? (e.shiftKey ? -1 : 1) : 0);
      if (dir && !e.repeat && !e.metaKey && !e.altKey && step(dir, e)) goTo(at.current + dir);
    };
    addEventListener("wheel", wheel, { passive: false });
    addEventListener("keydown", key);
    return () => {
      root.classList.remove("touring");
      cook.current?.close(); seen.disconnect(); clearTimeout(patience);
      removeEventListener("wheel", wheel); removeEventListener("keydown", key);
      scrollTo(0, 0);
    };
  }, [goTo]);

  const start = (
    <div className="row start">
      <button type="button" className="primary go" onClick={() => onEnter(true)}>Start ordering</button>
      <button type="button" className="look" disabled={opening} onClick={onDemo}>{opening ? "Opening…" : "Try the demo"}</button>
    </div>
  );
  const scene = (k: number, name: string, lines: [string, string], text: string, sample: ReactNode) => (
    <section aria-label={TABS[k]} className={plainly() ? "on" : undefined}>
      <div className="copy">
        <Title as={k ? "h2" : "h1"} lines={lines} />
        <p className="desc">{text}</p>
        <div className="talk">{runs[k] > 0 && <div key={runs[k]}>{sample}</div>}</div>
        {start}
      </div>
      <p className="sr">{name}</p>
      <button type="button" className="chev" aria-label="Next" onClick={() => goTo(k + 1)}><svg viewBox="0 0 34 20" aria-hidden="true"><path d="M2 2l15 15L32 2" /></svg></button>
    </section>
  );
  const names = credits.map((c) => c.dish).filter((d) => !d.includes("("));
  const rows = [0, 1, 2].map((r) => names.filter((_, i) => i % 3 === r));

  return (
    <div className="tour">
      <canvas ref={table} aria-hidden="true" />
      <canvas ref={air} aria-hidden="true" />
      <nav aria-label="Dishes">
        <div className="bar">
          <strong className="brand">Twiggy</strong>
          <ThemeToggle />
          <button type="button" className="quiet" onClick={() => onEnter(false)}>Log in</button>
        </div>
        <div className="tabs" style={{ "--n": TABS.length, "--on": active } as CSSProperties}>
          {TABS.map((t, i) => (
            <button key={t} type="button" aria-current={i === active || undefined} onClick={() => (i === active && i < DISHES.length ? cook.current?.build(i) : goTo(i))}>{t}</button>
          ))}
        </div>
      </nav>
      <main ref={main}>
        {scene(0, "Hyderabadi chicken biryani in a copper handi", ["Say what", "you crave"], "Genie finds it, checks it against your diet and allergies, and orders it.",
          <Sample ask="Chicken biryani under ₹300, no peanuts" steps={["Searched biryani under ₹300", "Left out anything with peanuts"]}>
            <p>{plain(biryani.dish)} from {biryani.from}, {rupees(biryani.price)}. Shall I place this order?</p>
          </Sample>)}
        {scene(1, "A masala dosa with chutney and sambar on a steel plate", ["In your", "own words"], "English, Hindi or a mix of the two. Typed or spoken.",
          <Sample ask="Ek masala dosa, kam teekha" steps={["Understood: one masala dosa, mild"]}>
            <p>{dosa.dish}, {dosa.from} se, {rupees(dosa.price)}, spice {dosa.spice}/5. Order kar doon?</p>
          </Sample>)}
        {scene(2, "Kadai paneer with naan", ["As hot as", "you like"], "Set the spice, the budget or the time, and Genie keeps to it.",
          <Sample ask="Kadai paneer, medium spicy" steps={["Matched the spice level"]}><Spice onStoke={(n) => cook.current?.stoke(n)} /></Sample>)}
        {scene(3, "A steel bowl of gulab jamuns in syrup", ["Nothing", "without a yes"], "You see the dishes and the total first. Over your budget, Genie asks twice.",
          <Sample ask="Gulab jamun for four" steps={["Added up the total"]}><Consent /></Sample>)}
        <section aria-label="Menu" className={"menu" + (plainly() ? " on" : "")}>
          <Title as="h2" lines={["3,000 dishes,", "one conversation"]} />
          <p className="desc">From 120 restaurants in six cities.</p>
          {start}
          {/* Each opens the sign-up, as the button above does. The keyboard has that one: these drift out of sight. */}
          <div className="river">
            {rows.map((row, r) => (
              <div key={r} className="stream">
                {[0, 1].map((copy) => (
                  <ul key={copy} aria-hidden={copy === 1 || undefined}>{row.map((d) => <li key={d}><button type="button" tabIndex={-1} onClick={() => onEnter(true)}><DishPhoto name={d} />{d}</button></li>)}</ul>
                ))}
              </div>
            ))}
          </div>
          <Credits />
        </section>
      </main>
    </div>
  );
}
