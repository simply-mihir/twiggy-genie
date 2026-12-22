import { useState } from "react";
import { pretty, type Options, type Profile } from "./api";

export const DIETS: Record<string, string> = {
  veg: "Vegetarian", eggetarian: "Vegetarian + egg", jain: "Jain", nonveg: "Non-vegetarian",
};
const BLANK: Profile = { name: "", diet: "veg", allergens: [], city: "Bengaluru", area: "", address: "", budget: 500 };

export function DietFields({ allergens, diet, avoid }: { allergens: string[]; diet: string; avoid: string[] }) {
  return (
    <>
      <label>Diet <select name="diet" defaultValue={diet}>
        {Object.entries(DIETS).map(([v, t]) => <option key={v} value={v}>{t}</option>)}
      </select></label>
      <fieldset><legend>Allergies</legend>
        {allergens.map((a) => (
          <label key={a}><input type="checkbox" name="allergens" value={a} defaultChecked={avoid.includes(a)} /> {pretty(a)}</label>
        ))}
      </fieldset>
    </>
  );
}

export function ProfileFields({ options, profile = BLANK }: { options: Options; profile?: Profile }) {
  const [city, setCity] = useState(profile.city);
  const [area, setArea] = useState(profile.area);
  const [spot, setSpot] = useState<{ lat: number; lng: number }>();
  const [located, setLocated] = useState("");

  function locate() {
    setLocated("Finding you…");
    navigator.geolocation.getCurrentPosition(
      (p) => { setSpot({ lat: p.coords.latitude, lng: p.coords.longitude }); setArea(""); setLocated("Using your current location."); },
      () => setLocated("Could not get your location. Pick an area instead."),
    );
  }
  function move(next: () => void) { next(); setSpot(undefined); setLocated(""); }

  return (
    <>
      <label>Name <input name="name" defaultValue={profile.name} maxLength={80} autoComplete="name" /></label>
      <div className="pair">
        <label>City <select name="city" value={city} onChange={(e) => move(() => { setCity(e.target.value); setArea(""); })}>
          {options.cities.map((c) => <option key={c}>{c}</option>)}
        </select></label>
        <label>Area <select name="area" value={area} onChange={(e) => move(() => setArea(e.target.value))}>
          <option value="">City centre</option>
          {options.areas[city].map((a) => <option key={a}>{a}</option>)}
        </select></label>
      </div>
      {"geolocation" in navigator && (
        <p className="muted"><button className="link" type="button" onClick={locate}>Use my current location</button> {located || "Sets how long delivery takes."}</p>
      )}
      {spot && <><input type="hidden" name="lat" value={spot.lat} /><input type="hidden" name="lng" value={spot.lng} /></>}
      <label>Delivery address <input name="address" defaultValue={profile.address} maxLength={300} autoComplete="street-address" /></label>
      <DietFields allergens={options.allergens} diet={profile.diet} avoid={profile.allergens} />
      <label>Usual budget per order (₹) <input name="budget" type="number" min={1} max={100000} defaultValue={profile.budget ?? 500} /></label>
    </>
  );
}

export function readProfile(f: FormData) {
  const text = (k: string) => String(f.get(k) ?? "");
  return {
    name: text("name"), diet: text("diet"), allergens: f.getAll("allergens"), city: text("city"), area: text("area"),
    address: text("address"), budget: Number(text("budget")) || null,
    ...(f.has("lat") ? { lat: Number(text("lat")), lng: Number(text("lng")) } : {}),
  };
}
