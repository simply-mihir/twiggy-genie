import { useEffect, useRef, useState } from "react";

export const still = () => typeof matchMedia !== "function" || matchMedia("(prefers-reduced-motion: reduce)").matches;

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
