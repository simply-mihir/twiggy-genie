import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { Auth } from "./Auth";
import { photoOf } from "./Dish";
import { serve } from "./test-utils";

const OPTIONS = { cities: ["Bengaluru"], areas: { Bengaluru: [] }, allergens: ["peanut"], mcp_url: "", llm: false };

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
