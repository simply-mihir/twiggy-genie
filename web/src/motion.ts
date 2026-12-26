import { useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";

export const still = () => typeof matchMedia !== "function" || matchMedia("(prefers-reduced-motion: reduce)").matches;

let going = 0;
/** Moves the page to `top` in one eased slide. Snapping is off while it moves, or it would jump ahead. */
export function glide(top: number, ms = 800) {
  cancelAnimationFrame(going);
  const root = document.documentElement, from = scrollY;
  if (still() || Math.abs(top - from) < 2) return scrollTo({ top, behavior: "instant" });
  root.style.scrollSnapType = "none";
  let start = 0;
  const step = (t: number) => {
    start ||= t;
    const p = Math.min(1, (t - start) / ms);
    scrollTo({ top: from + (top - from) * (p < 0.5 ? 4 * p ** 3 : 1 - (2 - 2 * p) ** 3 / 2), behavior: "instant" });
    if (p < 1) going = requestAnimationFrame(step);
    else root.style.scrollSnapType = "";
  };
  going = requestAnimationFrame(step);
}

/** Changes the whole page, with a fade from the old one to the new where the browser can. */
export function turn(change: () => void) {
  if (still() || !document.startViewTransition) return change();
  document.startViewTransition(() => flushSync(change));
}

export type Spot = { src: string; box: DOMRect };
const seen = (e: Element) => { const b = e.getBoundingClientRect(); return b.width > 0 ? b : null; };

/** The photos that lie in the cart now, and where. */
export const plates = (): Spot[] => [...document.querySelectorAll<HTMLImageElement>("aside .line:not(.leaving) img.dish")].flatMap((i) => {
  const box = seen(i);
  return box ? [{ src: i.src, box }] : [];
});

/** Throws a photo in an arc from where it was to where it now belongs. `gone`: it is taken in there, and does not stay. */
export function fly({ src, box }: Spot, to: Element, wait = 0, gone = false) {
  if (still() || document.hidden || !to.animate) return;
  to.scrollIntoView({ block: "nearest" });
  const end = seen(to);
  if (!end) return;
  const ms = 620, size = gone ? 52 : end.width, photo = new Image();
  photo.src = src; photo.alt = ""; photo.className = "flying";
  Object.assign(photo.style, { left: `${end.x + end.width / 2 - size / 2}px`, top: `${end.y + end.height / 2 - size / 2}px`, width: `${size}px`, height: `${size}px` });
  document.body.append(photo);
  const dx = box.x + box.width / 2 - end.x - end.width / 2, dy = box.y + box.height / 2 - end.y - end.height / 2;
  const lift = 60 + Math.hypot(dx, dy) * 0.18, first = box.width / size, last = gone ? 0.25 : 1;
  const path = Array.from({ length: 13 }, (_, i) => {
    const p = i / 12, left = 1 - p * p * (3 - 2 * p);
    return { transform: `translate(${dx * left}px, ${dy * left - lift * 4 * p * (1 - p)}px) rotate(${-200 * left}deg) scale(${last + (first - last) * left + Math.sin(p * Math.PI) * 0.35})`, opacity: p === 1 && gone ? 0 : 1 };
  });
  if (!gone) to.animate([{ opacity: 0 }, { opacity: 0 }], { duration: wait + ms });
  photo.animate(path, { duration: ms, delay: wait, fill: "both" }).finished.catch(() => {}).then(() => {
    photo.remove();
    to.animate([{ transform: "scale(1.18, .86)" }, { transform: "scale(.95, 1.06)", offset: 0.45 }, { transform: "none" }], { duration: 340, easing: "ease-out" });
  });
}

/** What Genie put in the cart goes there from the chat. */
export function toCart(photos: string[]) {
  const from = document.querySelector(".chat .msg.genie:last-child"), box = from && seen(from);
  if (!box) return;
  photos.slice(0, 6).forEach((src, n) => {
    const to = [...document.querySelectorAll<HTMLImageElement>("aside .line:not(.leaving) img.dish")].find((i) => i.getAttribute("src") === src);
    if (to) fly({ src, box: new DOMRect(box.x + 16 + n * 30, Math.max(0, box.y), 84, 84) }, to, n * 110);
  });
}

/** What was in the cart goes onto the scooter. */
export function toScooter(cargo: Spot[]) {
  const to = document.querySelector("aside .route svg");
  if (to) cargo.slice(0, 6).forEach((spot, n) => fly(spot, to, n * 110, true));
}

/** A number that counts to its new value. Where nothing can move, it is simply the value. */
export function useCount(target: number, ms = 450) {
  const [shown, setShown] = useState(target);
  const now = useRef(target);
  now.current = shown;
  useEffect(() => {
    const from = now.current;
    if (from === target) return;
    if (still() || document.hidden) return setShown(target);
    let frame = 0, start = 0;
    const step = (t: number) => {
      start ||= t;
      const p = Math.min(1, (t - start) / ms);
      setShown(p === 1 ? target : Math.round(from + (target - from) * (1 - (1 - p) ** 3)));
      if (p < 1) frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frame);
  }, [target, ms]);
  return shown;
}

/** The items, and for a moment those that were just taken out, so that they can be seen leaving. */
export function useLeaving<T>(items: T[], key: (item: T) => string, ms = 260): { item: T; leaving: boolean }[] {
  const before = useRef(items);
  const [gone, setGone] = useState<{ item: T; at: number }[]>([]);
  useEffect(() => {
    const here = new Set(items.map(key));
    const left = before.current.map((item, at) => ({ item, at })).filter(({ item }) => !here.has(key(item)));
    before.current = items;
    setGone(still() ? [] : left);
    if (!left.length) return;
    const timer = setTimeout(() => setGone([]), ms);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `key` is a fixed way to name an item
  }, [items, ms]);
  const all = items.map((item) => ({ item, leaving: false }));
  const here = new Set(items.map(key));
  for (const { item, at } of gone) if (!here.has(key(item))) all.splice(at, 0, { item, leaving: true });
  return all;
}
