const PHOTOS = import.meta.glob<string>("./dishes/*.webp", { eager: true, query: "?url", import: "default" });

/** "Masala Dosa (Large)" is still a masala dosa. */
export const slug = (name: string) => name.split(" (")[0].trim().toLowerCase().replaceAll(" ", "-");
export const photoOf = (name: string): string | undefined => PHOTOS[`./dishes/${slug(name)}.webp`];

/** What a dish of this name looks like. The name always stands beside it, so it needs no words of its own. */
export function DishPhoto({ name }: { name: string }) {
  const src = photoOf(name);
  return src ? <img className="dish" src={src} alt="" width={160} height={160} loading="lazy" />
    : <span className="dish none" aria-hidden="true">{name[0]}</span>;
}
