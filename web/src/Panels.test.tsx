import { act, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { Cart, Order } from "./api";
import { CartPanel, OrderPanel } from "./Panels";

const line = (dish_id: string, name: string, quantity = 1) => ({ dish_id, name, quantity, line_total: quantity * 100, added_by: null });
const cart = (...items: Cart["items"]): Cart => ({ restaurant_name: "Dosa Hub 3", items, total: items.reduce((n, i) => n + i.line_total, 0), eta_minutes: 30 });
const none = () => {};
const panel = (c: Cart) => <CartPanel cart={c} group={null} onQuantity={none} onReview={none} onShare={none} onUnshare={none} />;
const moving = () => vi.stubGlobal("matchMedia", () => ({ matches: false }));

afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

it("tells a screen reader the new total at once, and the eye soon after", async () => {
  moving();
  const { rerender, container } = render(panel(cart(line("a", "Masala Dosa"))));
  rerender(panel(cart(line("a", "Masala Dosa", 3))));
  expect(container.querySelector(".total .sr")!.textContent).toBe("₹300");
  await vi.waitFor(() => expect(container.querySelector(".total [aria-hidden]")!.textContent).toBe("₹300"));
});

it("lets a dish that was taken out leave, out of reach, and then be gone", () => {
  moving();
  vi.useFakeTimers();
  const { rerender } = render(panel(cart(line("a", "Masala Dosa"), line("b", "Idli Sambar"))));
  rerender(panel(cart(line("b", "Idli Sambar"))));
  expect(screen.getByText("Masala Dosa").closest(".line")!.hasAttribute("inert")).toBe(true);
  expect(screen.getByText("Idli Sambar").closest(".line")!.hasAttribute("inert")).toBe(false);
  act(() => void vi.advanceTimersByTime(300));
  expect(screen.queryByText("Masala Dosa")).toBeNull();
});

it("moves nothing for someone who asked for that", () => {
  vi.stubGlobal("matchMedia", () => ({ matches: true }));
  const { rerender, container } = render(panel(cart(line("a", "Masala Dosa"), line("b", "Idli Sambar"))));
  rerender(panel(cart(line("b", "Idli Sambar"))));
  expect(screen.queryByText("Masala Dosa")).toBeNull();
  expect(container.querySelector(".total [aria-hidden]")!.textContent).toBe("₹100");
});

it("puts the scooter as far as the order has come, and nowhere when it is cancelled", () => {
  const order = (status: string): Order => ({ order_id: "o", status, restaurant_name: "Dosa Hub 3", total: 100, items: [], history: [{ status: "PLACED" }], can_cancel: true });
  const { rerender, container } = render(<OrderPanel order={order("PREPARING")} onCancel={none} />);
  const at = () => container.querySelector<HTMLElement>(".route")?.style.getPropertyValue("--at");
  expect(at()).toBe("0.5");
  rerender(<OrderPanel order={order("DELIVERED")} onCancel={none} />);
  expect(at()).toBe("1");
  rerender(<OrderPanel order={order("CANCELLED")} onCancel={none} />);
  expect(at()).toBeUndefined();
});
