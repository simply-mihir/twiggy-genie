import { useState } from "react";
import biryani from "./stage/hyderabadi-chicken-biryani.webp";
import curry from "./stage/butter-chicken.webp";
import dosa from "./stage/masala-dosa.webp";

const SHOWN = [
  { tab: "Biryani", src: biryani, alt: "A bowl of Hyderabadi chicken biryani", ask: "Chicken biryani under ₹300, no peanuts",
    answer: "1 × Hyderabadi Chicken Biryani, ₹265, no peanuts in it. Shall I place this order?" },
  { tab: "Dosa", src: dosa, alt: "A masala dosa", ask: "Ek masala dosa, kam teekha",
    answer: "1 × Masala Dosa chuna hai, spice 1/5. Order kar doon?" },
  { tab: "Curry", src: curry, alt: "A bowl of butter chicken", ask: "Butter chicken for two, within 40 minutes",
    answer: "2 × Butter Chicken, about 32 min. Shall I place this order?" },
];
// Where each ingredient falls from, when, and how it turns: left (%), delay (s), turn (deg), size (%).
const FALLING: [keyof typeof SHAPES, number, number, number, number][] = [
  ["leaf", 30, 0, 200, 13], ["chilli", 62, .12, -160, 20], ["lime", 45, .26, 140, 15], ["star", 72, .36, 220, 11],
  ["leaf", 55, .48, -240, 11], ["chilli", 26, .58, 190, 17], ["onion", 66, .68, -120, 15], ["leaf", 40, .8, 260, 12],
];
const SHAPES = {
  leaf: <><path d="M4 34C6 14 20 4 36 4c0 18-10 31-32 30Z" fill="#4f7a3a" /><path d="M5 33C14 24 22 16 33 7" stroke="#86a868" strokeWidth="1.4" fill="none" /></>,
  chilli: <><path d="M9 9c3 13 11 21 27 24C20 38 5 27 5 11Z" fill="#b5281c" /><path d="M9 14c3 9 9 15 18 18" stroke="#e0705c" strokeWidth="1.4" fill="none" /><path d="M7 11C6 7 4 5 1 4" stroke="#5d7f3c" strokeWidth="3" strokeLinecap="round" fill="none" /></>,
  lime: <><circle cx="20" cy="20" r="17" fill="#6f9a35" /><circle cx="20" cy="20" r="14" fill="#dbe6a4" /><path d="M20 7v26M8.7 13.5l22.6 13M8.7 26.5l22.6-13" stroke="#f3f6d8" strokeWidth="1.8" /></>,
  star: <g fill="#7a4522">{[0, 45, 90, 135, 180, 225, 270, 315].map((a) => <path key={a} d="M20 20c-4-6-3-12 0-17 3 5 4 11 0 17Z" transform={`rotate(${a} 20 20)`} />)}<circle cx="20" cy="20" r="3" fill="#b9803a" /></g>,
  onion: <g fill="none" stroke="#a24a74" strokeWidth="2.6"><circle cx="20" cy="20" r="16" /><circle cx="20" cy="20" r="10" stroke="#c98aa8" /></g>,
};

/** A bowl that fills itself, and what asking for it sounds like. */
export function Stage() {
  const [on, setOn] = useState(0);
  const { src, alt, ask, answer } = SHOWN[on];
  return (
    <div className="stage">
      <div className="tabs" role="group" aria-label="See an example">
        {SHOWN.map((s, i) => <button key={s.tab} type="button" aria-pressed={i === on} onClick={() => setOn(i)}>{s.tab}</button>)}
      </div>
      <div className="bowl" key={on}>
        <div className="steam" aria-hidden="true"><i /><i /><i /></div>
        <img src={src} alt={alt} width={900} height={900} />
        {FALLING.map(([shape, left, delay, turn, size], i) => (
          <svg key={i} viewBox="0 0 40 40" aria-hidden="true"
            style={{ left: `${left}%`, width: `${size}%`, animationDelay: `${delay}s`, "--turn": `${turn}deg` } as React.CSSProperties}>{SHAPES[shape]}</svg>
        ))}
      </div>
      <figure className="sample" key={`s${on}`}>
        <figcaption>For example</figcaption>
        <p className="said">{ask}</p>
        <p className="answer">{answer}</p>
      </figure>
    </div>
  );
}
