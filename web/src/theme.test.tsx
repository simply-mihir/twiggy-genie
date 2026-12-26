import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

const root = document.documentElement;
/** A fresh visit, on a device that is set to dark or light. */
async function visit(dark: boolean) {
  cleanup();
  vi.resetModules();
  let changed = () => {};
  const device = { matches: dark, addEventListener: (_: string, f: () => void) => { changed = f; } };
  vi.stubGlobal("matchMedia", () => device);
  const { ThemeToggle, useStage } = await import("./theme");
  const Stage = () => { useStage(); return null; };
  return { ThemeToggle, Stage, device: (now: boolean) => { device.matches = now; changed(); } };
}
const button = () => screen.getByRole("switch", { name: "Dark mode" });

beforeEach(() => localStorage.clear());

it("follows the device until someone picks", async () => {
  const { device } = await visit(true);
  expect(root.dataset.theme).toBe("dark");
  device(false);
  expect(root.dataset.theme).toBe("light");
});

it("switches, says so, and remembers it for the next visit, whatever the device says", async () => {
  const first = await visit(false);
  render(<first.ThemeToggle />);
  expect(button().getAttribute("aria-checked")).toBe("false");
  fireEvent.click(button());
  expect(root.dataset.theme).toBe("dark");
  expect(button().getAttribute("aria-checked")).toBe("true");
  first.device(false);
  expect(root.dataset.theme).toBe("dark");

  const second = await visit(false);
  render(<second.ThemeToggle />);
  expect(button().getAttribute("aria-checked")).toBe("true");
});

it("keeps the opening page dark until light is picked, and then hands over to the device", async () => {
  const { ThemeToggle, Stage } = await visit(false);
  const page = render(<><Stage /><ThemeToggle /></>);
  expect(root.dataset.theme).toBe("dark");
  page.rerender(<ThemeToggle />);
  expect(root.dataset.theme).toBe("light");
  page.rerender(<><Stage /><ThemeToggle /></>);
  fireEvent.click(button());
  expect(root.dataset.theme).toBe("light");
});

it("takes over what was picked in another tab", async () => {
  const { ThemeToggle } = await visit(false);
  render(<ThemeToggle />);
  localStorage.setItem("theme", "dark");
  fireEvent(window, new StorageEvent("storage", { key: "theme" }));
  expect(root.dataset.theme).toBe("dark");
  expect(button().getAttribute("aria-checked")).toBe("true");
});

it("still switches where nothing may be stored", async () => {
  const off = () => { throw new Error("blocked"); };
  vi.stubGlobal("localStorage", { getItem: off, setItem: off, clear: () => {} });
  const { ThemeToggle } = await visit(false);
  render(<ThemeToggle />);
  fireEvent.click(button());
  expect(root.dataset.theme).toBe("dark");
});
