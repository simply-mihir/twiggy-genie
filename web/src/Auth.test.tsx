import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { Auth } from "./Auth";
import { photoOf } from "./Dish";
import { serve } from "./test-utils";

const OPTIONS = { cities: ["Bengaluru"], areas: { Bengaluru: [] }, allergens: ["peanut"], mcp_url: "", llm: false };

it("logs in, and says why when it cannot", async () => {
  const onDone = vi.fn();
  let right = false;
  const calls = serve({ "POST /auth/login": () => (right ? Response.json({ name: "Asha" })
    : Response.json({ error: { message: "Wrong email or password.", code: "BAD_LOGIN" } }, { status: 401 })) });
  render(<Auth options={OPTIONS} onDone={onDone} />);
  await userEvent.type(screen.getByLabelText(/Email/), "asha@example.com");
  await userEvent.type(screen.getByLabelText(/Password/), "test-pass-1");
  await userEvent.click(screen.getByRole("button", { name: "Log in" }));
  expect((await screen.findByText("Wrong email or password."))).toBeTruthy();
  expect(onDone).not.toHaveBeenCalled();
  right = true;
  await userEvent.click(screen.getByRole("button", { name: "Log in" }));
  await vi.waitFor(() => expect(onDone).toHaveBeenCalledWith({ name: "Asha" }));
  expect(calls[0].body).toEqual({ email: "asha@example.com", password: "test-pass-1" });
});

it("shows one example at a time, marked as an example", async () => {
  render(<Auth options={OPTIONS} onDone={() => {}} />);
  expect(screen.getByAltText("A bowl of Hyderabadi chicken biryani")).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: "Dosa" }));
  expect(screen.getByAltText("A masala dosa")).toBeTruthy();
  expect(screen.queryByAltText("A bowl of Hyderabadi chicken biryani")).toBeNull();
  expect(screen.getByRole("button", { name: "Dosa" }).getAttribute("aria-pressed")).toBe("true");
  expect(screen.getByText("For example")).toBeTruthy();
});

it("finds the photo by the dish, whatever the size, and never one of another dish", () => {
  expect(photoOf("Masala Dosa (Large)")).toBe(photoOf("Masala Dosa"));
  expect(photoOf("Masala Dosa")).toMatch(/masala-dosa/);
  expect(photoOf("Mysore Masala Dosa")).not.toBe(photoOf("Masala Dosa"));
  expect(photoOf("Dosa")).toBeUndefined();
});
