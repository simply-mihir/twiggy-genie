import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createRef } from "react";
import { beforeEach, expect, it, vi } from "vitest";
import { Chat, type ChatHandle } from "./Chat";
import { serve, sse, streamed } from "./test-utils";

const ME = { name: "Asha", diet: "veg", allergens: [], city: "Pune", area: "", address: "", budget: 500 };
const START = { greeting: "Dinner time", reason: "It's rainy in Pune.", ideas: ["vada pav"], usual: "Masala Dosa from Dosa Hub 3" };
const reply = (...events: object[]) => () => streamed(sse({ type: "meta", conversation_id: "c1" }, ...events, { type: "done" }));

function open(routes: Record<string, unknown> = {}) {
  const calls = serve({ "GET /suggestions": START, ...routes });
  const on = { onCart: vi.fn(), onOrder: vi.fn(), onGroup: vi.fn() }, ref = createRef<ChatHandle>();
  render(<Chat me={ME} ref={ref} {...on} />);
  return { calls, ref, ...on };
}
const type = async (text: string) => { await userEvent.type(screen.getByLabelText("Message"), `${text}{Enter}`); };

beforeEach(() => sessionStorage.clear());

it("puts the name inside a greeting that asks", async () => {
  open({ "GET /suggestions": { ...START, greeting: "Up late?" } });
  expect(await screen.findByText(/^Up late, \w+\? It's rainy/)).toBeTruthy();
});

it("greets, and turns the usual and the ideas into buttons", async () => {
  const { calls } = open({ "POST /chat": reply({ type: "delta", text: "Your usual." }) });
  expect(await screen.findByText(/Dinner time, Asha! It's rainy/)).toBeTruthy();
  expect(screen.getByRole("button", { name: "vada pav" })).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: /My usual: Masala Dosa/ }));
  await screen.findByText("Your usual.");
  expect(calls.at(-1)!.body).toEqual({ message: "my usual", conversation_id: null });
});

it("offers yes and no only while an order waits for an answer", async () => {
  const { calls, onCart, onOrder } = open({
    "POST /chat": (b: { message: string }) => (b.message === "yes"
      ? reply({ type: "order", order: { order_id: "o1" } }, { type: "delta", text: "Order placed!" })
      : reply({ type: "tool", name: "add_to_cart", args: { dish_id: "D1" }, ok: true, summary: "1 items, ₹200" },
        { type: "cart", cart: { items: [] } }, { type: "delta", text: "Shall I place this order?" }, { type: "ask" }))(),
  });
  await type("dosa");
  const yes = await screen.findByRole("button", { name: "Yes, place it" });
  expect(onCart).toHaveBeenCalled();
  expect(onOrder).not.toHaveBeenCalled();
  expect(screen.getByText("1 step: added to cart")).toBeTruthy();
  await userEvent.click(yes);
  await screen.findByText("Order placed!");
  expect(calls.filter((c) => c.route === "POST /chat").map((c) => c.body)).toEqual([
    { message: "dosa", conversation_id: null }, { message: "yes", conversation_id: "c1" }]);
  expect(onOrder).toHaveBeenCalledWith({ order_id: "o1" });
  expect(screen.queryByRole("button", { name: "Yes, place it" })).toBeNull();
});

it("offers one-tap corrections under a guess, and only under the latest one", async () => {
  const { calls } = open({
    "POST /chat": (b: { message: string }) => (b.message === "veg"
      ? reply({ type: "delta", text: "Swapped." })
      : reply({ type: "delta", text: "I picked Rogan Josh." }, { type: "ask" }, { type: "fixes", replies: ["veg", "cheap"] }))(),
  });
  await type("something for the monks");
  expect(await screen.findByRole("button", { name: "cheap" })).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: "veg" }));
  await screen.findByText("Swapped.");
  expect(calls.at(-1)!.body).toEqual({ message: "veg", conversation_id: "c1" });
  expect(screen.queryByRole("button", { name: "cheap" })).toBeNull();
});

it("shows the corrected text when the server withdraws a claim", async () => {
  open({ "POST /chat": reply({ type: "delta", text: "I've added it." }, { type: "replace", text: "" }, { type: "delta", text: "Which dish?" }) });
  await type("dosa");
  await screen.findByText("Which dish?");
  expect(screen.queryByText(/I've added it/)).toBeNull();
});

it("says what went wrong and lets you try again", async () => {
  open({ "POST /chat": () => Promise.reject(new TypeError("network")) });
  await type("dosa");
  expect(await screen.findByText(/The connection dropped. Check the order panel/)).toBeTruthy();
  expect((screen.getByRole("button", { name: "Send" }) as HTMLButtonElement).disabled).toBe(false);
});

it("sends one message at a time", async () => {
  let finish = () => {};
  const { calls } = open({ "POST /chat": () => new Promise<Response>((r) => { finish = () => r(reply({ type: "delta", text: "Done." })()); }) });
  await type("dosa");
  await type("idli");
  expect(calls.filter((c) => c.route === "POST /chat")).toHaveLength(1);
  await act(async () => finish());
  await screen.findByText("Done.");
});

it("picks the chat up again after a refresh, still waiting for the yes", async () => {
  sessionStorage.setItem("twiggy-conversation", "c9");
  open({ "GET /conversations/c9": { messages: [{ role: "user", content: "dosa" }, { role: "assistant", content: "Shall I?" }], awaiting_yes: true } });
  expect(await screen.findByText("Shall I?")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Yes, place it" })).toBeTruthy();
});

it("adds live order updates to the chat", async () => {
  const { ref } = open();
  act(() => ref.current!.note("Dosa Hub 3 is cooking your food"));
  expect(screen.getByText("Dosa Hub 3 is cooking your food").parentElement!.className).toBe("msg update");
});
