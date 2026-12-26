import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { Auth } from "./Auth";
import { photoOf } from "./Dish";
import { serve } from "./test-utils";

const OPTIONS = { cities: ["Bengaluru", "Pune"], areas: { Bengaluru: ["Indiranagar", "Koramangala"], Pune: ["Kothrud"] }, reach_km: 12,
  places: { Bengaluru: { "": [12.9716, 77.5946], Indiranagar: [12.9719, 77.6412], Koramangala: [12.9352, 77.6245] }, Pune: { "": [18.5204, 73.8567], Kothrud: [18.5074, 73.8077] } } as Record<string, Record<string, [number, number]>>,
  allergens: ["peanut"], mcp_url: "", llm: false };

const page = (onDone = vi.fn()) => { render(<Auth options={OPTIONS} onDone={onDone} />); return onDone; };

it("logs in, and says why when it cannot", async () => {
  let right = false;
  const calls = serve({ "POST /auth/login": () => (right ? Response.json({ name: "Asha" })
    : Response.json({ error: { message: "Wrong email or password.", code: "BAD_LOGIN" } }, { status: 401 })) });
  const onDone = page();
  expect(screen.queryByRole("dialog")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Log in" }));
  const door = within(screen.getByRole("dialog", { name: "Welcome back" }));
  await userEvent.type(door.getByLabelText(/Email/), "asha@example.com");
  await userEvent.type(door.getByLabelText(/Password/), "test-pass-1");
  await userEvent.click(door.getByRole("button", { name: "Log in" }));
  expect((await door.findByText("Wrong email or password."))).toBeTruthy();
  expect(onDone).not.toHaveBeenCalled();
  right = true;
  await userEvent.click(door.getByRole("button", { name: "Log in" }));
  await vi.waitFor(() => expect(onDone).toHaveBeenCalledWith({ name: "Asha" }));
  expect(calls[0].body).toEqual({ email: "asha@example.com", password: "test-pass-1" });
});

it("starts a new account from any dish, and closes again", async () => {
  page();
  await userEvent.click(screen.getAllByRole("button", { name: "Start ordering" })[2]);
  const door = within(screen.getByRole("dialog", { name: "Create your account" }));
  await userEvent.click(door.getByRole("button", { name: "Have an account? Log in" }));
  expect(screen.getByRole("dialog", { name: "Welcome back" })).toBeTruthy();
  await userEvent.click(door.getByRole("button", { name: "Close" }));
  await vi.waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

it("shows what Genie does with every dish, marked as an example, without waiting for the pictures", () => {
  page();
  expect(screen.getAllByText("For example")).toHaveLength(4);
  expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Say what you crave");
  expect(screen.getByText(/Hyderabadi Chicken Biryani from Urban Express 28, ₹272/)).toBeTruthy();
});

it("changes the dish with the spice", async () => {
  page();
  const spice = within(screen.getByRole("group", { name: "Spice" }));
  expect(screen.getByText(/Masala Kitchen 17/).textContent).toContain("spice 3/5");
  await userEvent.click(spice.getByRole("button", { name: "Hot" }));
  expect(screen.getByText(/Desi Darbar 65, ₹343/).textContent).toContain("spice 4/5");
  expect(spice.getByRole("button", { name: "Hot" }).getAttribute("aria-pressed")).toBe("true");
});

it("says that the example's yes ordered nothing", async () => {
  const calls = serve({});
  page();
  await userEvent.click(screen.getByRole("button", { name: "Yes, place it" }));
  expect(screen.getByRole("status").textContent).toContain("only an example");
  expect(calls).toEqual([]);
});

it("finds the photo by the dish, whatever the size, and never one of another dish", () => {
  expect(photoOf("Masala Dosa (Large)")).toBe(photoOf("Masala Dosa"));
  expect(photoOf("Masala Dosa")).toMatch(/masala-dosa/);
  expect(photoOf("Mysore Masala Dosa")).not.toBe(photoOf("Masala Dosa"));
  expect(photoOf("Dosa")).toBeUndefined();
});

/** Opens the sign-up form in a browser that stands at a place, or that will not say. */
async function signUpAt(at: [number, number] | number) {
  vi.stubGlobal("navigator", Object.assign(Object.create(navigator), { geolocation: {
    getCurrentPosition: (ok: (p: object) => void, no: (e: object) => void) =>
      (typeof at === "number" ? no({ code: at, PERMISSION_DENIED: 1 }) : ok({ coords: { latitude: at[0], longitude: at[1] } })) } }));
  page();
  await userEvent.click(screen.getAllByRole("button", { name: "Start ordering" })[0]);
  const door = within(screen.getByRole("dialog"));
  const value = (name: string) => (door.getByLabelText(name) as HTMLInputElement).value;
  return { door, value, locate: () => userEvent.click(door.getByRole("button", { name: "Use my current location" })) };
}

it("fills in the city, the area and the address from where someone is", async () => {
  const calls = serve({ "POST /auth/signup": { name: "" } });
  const { door, value, locate } = await signUpAt([18.509, 73.81]);
  await locate();
  expect([value("City"), value("Area"), value("Delivery address")]).toEqual(["Pune", "Kothrud", "Kothrud, Pune"]);
  expect(door.getByText(/Found you near Kothrud, Pune/)).toBeTruthy();
  await userEvent.click(door.getByRole("button", { name: "Create account" }));
  expect(calls[0].body).toMatchObject({ city: "Pune", area: "Kothrud", address: "Kothrud, Pune", lat: 18.509, lng: 73.81 });
});

it("keeps an address that was typed, and moves one that only named the area", async () => {
  const { door, value, locate } = await signUpAt([12.936, 77.625]);
  await locate();
  expect(value("Delivery address")).toBe("Koramangala, Bengaluru");
  await userEvent.selectOptions(door.getByLabelText("Area"), "Indiranagar");
  expect(value("Delivery address")).toBe("Indiranagar, Bengaluru");
  await userEvent.clear(door.getByLabelText("Delivery address"));
  await userEvent.type(door.getByLabelText("Delivery address"), "Flat 4, 5th Block");
  await locate();
  expect([value("Area"), value("Delivery address")]).toEqual(["Koramangala", "Flat 4, 5th Block"]);
});

it("says that we are coming soon where we do not deliver, and changes nothing", async () => {
  const calls = serve({ "POST /auth/signup": { name: "" } });
  const { door, value, locate } = await signUpAt([26.9124, 75.7873]); // Jaipur
  await locate();
  expect(door.getByText("Coming soon to your location.")).toBeTruthy();
  expect([value("City"), value("Area"), value("Delivery address")]).toEqual(["Bengaluru", "", ""]);
  await userEvent.click(door.getByRole("button", { name: "Create account" }));
  expect(calls[0].body).not.toHaveProperty("lat");
});

it.each([[1, /blocking your location/], [2, /Could not get your location/]])("says why there is no location (%i)", async (code, why) => {
  const { door, locate } = await signUpAt(code);
  await locate();
  expect(door.getByText(why)).toBeTruthy();
});

it("opens the demo without a form", async () => {
  const calls = serve({ "POST /auth/demo": { name: "", email: null } });
  const onDone = page();
  await userEvent.click(screen.getAllByRole("button", { name: "Try the demo" })[0]);
  await vi.waitFor(() => expect(onDone).toHaveBeenCalledWith({ name: "", email: null }));
  expect(calls.map((c) => c.route)).toEqual(["POST /auth/demo"]);
});

it("says why the demo did not open, and lets someone try again from the form", async () => {
  let up = false;
  serve({ "POST /auth/demo": () => (up ? Response.json({ name: "" }) : Response.json({ error: { message: "Too many requests.", code: "RATE_LIMITED" } }, { status: 429 })) });
  const onDone = page();
  await userEvent.click(screen.getAllByRole("button", { name: "Try the demo" })[0]);
  const door = within(await screen.findByRole("dialog"));
  expect(door.getByRole("alert").textContent).toBe("Too many requests.");
  expect(onDone).not.toHaveBeenCalled();
  up = true;
  await userEvent.click(door.getByRole("button", { name: "Try the demo" }));
  await vi.waitFor(() => expect(onDone).toHaveBeenCalled());
});

it("opens the sign-up from any dish on the menu", async () => {
  page();
  await userEvent.click(within(screen.getByRole("region", { name: "Menu" })).getByRole("button", { name: "Aloo paratha" }));
  expect(screen.getByRole("dialog", { name: "Create your account" })).toBeTruthy();
});
