import { useState } from "react";
import { nearest } from "./place";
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

const named = (city: string, area: string) => `${area || "City centre"}, ${city}`; // what the server writes when no address is given

export function ProfileFields({ options, profile = BLANK }: { options: Options; profile?: Profile }) {
  const [city, setCity] = useState(profile.city);
  const [area, setArea] = useState(profile.area);
  const [address, setAddress] = useState(profile.address);
  const [spot, setSpot] = useState<{ lat: number; lng: number }>();
  const [located, setLocated] = useState("");

  /** Goes to an area. An address that only named the old one follows; one that was typed stays. */
  function go(city: string, area: string, fill = false) {
    setCity(city); setArea(area);
    const ours = (a: string) => Object.entries(options.places).some(([c, areas]) => Object.keys(areas).some((x) => a === named(c, x)));
    setAddress((a) => (ours(a) || (fill && !a.trim()) ? named(city, area) : a));
  }
  function move(city: string, area = "") { go(city, area); setSpot(undefined); setLocated(""); }
  function locate() {
    setLocated("Finding you…");
    navigator.geolocation.getCurrentPosition(({ coords }) => {
      const here = { lat: coords.latitude, lng: coords.longitude }, near = nearest(here, options);
      if (!near) { setSpot(undefined); setLocated("Coming soon to your location."); return; }
      go(near.city, near.area, true); setSpot(here);
      setLocated(`Found you ${near.area ? `near ${near.area}` : "near the centre"}, ${near.city}. Add your flat and street below.`);
    }, (e) => setLocated(e.code === e.PERMISSION_DENIED ? "Your browser is blocking your location. Allow it, or pick an area." : "Could not get your location. Pick an area instead."),
    { timeout: 15_000 });
  }

  return (
    <>
      <label>Name <input name="name" defaultValue={profile.name} maxLength={80} autoComplete="name" /></label>
      <div className="pair">
        <label>City <select name="city" value={city} onChange={(e) => move(e.target.value)}>
          {options.cities.map((c) => <option key={c}>{c}</option>)}
        </select></label>
        <label>Area <select name="area" value={area} onChange={(e) => move(city, e.target.value)}>
          <option value="">City centre</option>
          {options.areas[city].map((a) => <option key={a}>{a}</option>)}
        </select></label>
      </div>
      {"geolocation" in navigator && (
        <p className="muted"><button className="link" type="button" onClick={locate}>Use my current location</button> <span role="status">{located || "Sets how long delivery takes."}</span></p>
      )}
      {spot && <><input type="hidden" name="lat" value={spot.lat} /><input type="hidden" name="lng" value={spot.lng} /></>}
      <label>Delivery address <input name="address" value={address} onChange={(e) => setAddress(e.target.value)} maxLength={300} autoComplete="street-address" /></label>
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
