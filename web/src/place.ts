import type { Options } from "./api";

type Spot = { lat: number; lng: number };
const rad = (d: number) => (d * Math.PI) / 180;

export function km(a: Spot, b: Spot) {
  const h = Math.sin(rad(b.lat - a.lat) / 2) ** 2 + Math.cos(rad(a.lat)) * Math.cos(rad(b.lat)) * Math.sin(rad(b.lng - a.lng) / 2) ** 2;
  return 2 * 6371 * Math.asin(Math.sqrt(h));
}

/** The area we serve that is nearest to someone, or null where we do not deliver yet. Worked out here, so no map service learns where they are. */
export function nearest(here: Spot, { places, reach_km }: Pick<Options, "places" | "reach_km">) {
  const all = Object.entries(places).flatMap(([city, areas]) => Object.entries(areas).map(([area, [lat, lng]]) => ({ city, area, away: km(here, { lat, lng }) })));
  const best = all.reduce<(typeof all)[number] | null>((a, b) => (a && a.away <= b.away ? a : b), null);
  return best && best.away <= reach_km ? best : null;
}
