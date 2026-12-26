import type { Profile } from "./api";

const FILES = import.meta.glob<string>("./stage/*.webp", { eager: true, query: "?url", import: "default" });
/** The big photos, by the hour they suit, with what is in them: labels on the menu, and what can be seen on the plate. */
const FEASTS = [
  { photo: "masala-dosa", from: 5, not: ["jain"] },
  { photo: "hyderabadi-chicken-biryani", wide: true, from: 11, not: ["veg", "eggetarian", "jain", "dairy"] },
  { photo: "kadai-paneer", wide: true, from: 17, not: ["jain", "dairy", "gluten"] },
  { photo: "gulab-jamun", from: 22, not: ["jain", "dairy", "gluten"] },
];

/** The dish for this hour that this person can eat. Nobody is shown what they said they avoid, so there may be none. */
export function feastFor({ diet, allergens }: Pick<Profile, "diet" | "allergens">, hour = new Date().getHours()) {
  const fit = FEASTS.filter((f) => !f.not.some((x) => x === diet || allergens.includes(x)));
  return (fit.filter((f) => f.from <= hour).at(-1) ?? fit.at(-1));
}

/** Fills the room before the first message. Only a picture: the greeting beside it says everything. */
export function Feast({ me }: { me: Profile }) {
  const dish = feastFor(me);
  return dish ? <img className={dish.wide ? "feast wide" : "feast"} src={FILES[`./stage/${dish.photo}.webp`]} alt="" /> : null;
}
