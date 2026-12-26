import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createRef } from "react";
import { beforeEach, expect, it, vi } from "vitest";
import { Chat, pictured, type ChatHandle } from "./Chat";
import { feastFor } from "./Feast";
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

const PREVIEW = {
  restaurant_name: "Dosa Hub 3", total: 440, eta_minutes: 31, delivery_address: "12 Beach Road",
  items: [{ dish_id: "D1", name: "Masala Dosa (Large)", quantity: 2, line_total: 400, added_by: null }, { dish_id: "D2", name: "Medu Vada", quantity: 1, line_total: 40, added_by: "Ravi" }],
};
const LISTED = "Done, 2 × Masala Dosa.\n\nDosa Hub 3\n• 2 × Masala Dosa (Large): ₹400\n• 1 × Medu Vada (Ravi): ₹40\nTotal ₹440, about 31 min, to 12 Beach Road.\nThis is over the ₹300 budget you set.\nShall I place this order? (yes / no)";

it("shows the order as a card instead of its lines, and keeps every other word", async () => {
  open({ "POST /chat": reply({ type: "preview", preview: PREVIEW }, { type: "delta", text: LISTED }, { type: "ask" }) });
  await type("2 masala dosa");
  const card = await screen.findByRole("group", { name: "Order from Dosa Hub 3" });
  for (const words of ["2 × Masala Dosa (Large)", "₹400", "₹440", "Ravi", "To 12 Beach Road", "about 31 min"]) expect(card.textContent).toContain(words);
  const all = card.parentElement!.textContent!;
  expect(all.match(/₹440/g)).toHaveLength(1);
  expect(all.indexOf("Done, 2 × Masala Dosa.")).toBeLessThan(all.indexOf("Dosa Hub 3"));
  expect(all.indexOf("This is over the ₹300 budget you set.")).toBeGreaterThan(all.indexOf("₹440"));
  expect(screen.getByRole("button", { name: "Yes, place it" })).toBeTruthy();
});

it("leaves the text whole when the order is not listed in it", async () => {
  open({ "POST /chat": reply({ type: "preview", preview: PREVIEW }, { type: "delta", text: "Dosa Hub 3 is slow today.\n• but good" }) });
  await type("dosa");
  expect(await screen.findByText(/Dosa Hub 3 is slow today\.\s+• but good/)).toBeTruthy();
});

it("does not say that a refused step was done", async () => {
  open({ "POST /chat": reply({ type: "tool", name: "place_order", args: {}, ok: false, summary: "Over your budget" }, { type: "delta", text: "Place it anyway?" }) });
  await type("yes");
  expect(await screen.findByText("1 step: placed the order: not yet")).toBeTruthy();
});

it("names the steps while they happen", async () => {
  let more = (_: string) => {}, end = () => {};
  open({ "POST /chat": () => new Response(new ReadableStream({
    start(c) { more = (t) => c.enqueue(new TextEncoder().encode(t)); end = () => c.close(); } })) });
  await type("dosa");
  await act(async () => more(sse({ type: "tool", name: "search_restaurants", args: {}, ok: true, summary: "3 dishes" })));
  expect((await screen.findByText("Searched restaurants")).closest("ol")!.className).toBe("live");
  await act(async () => { more(sse({ type: "delta", text: "Found one." }, { type: "done" })); end(); });
  expect(await screen.findByText("1 step: searched restaurants")).toBeTruthy();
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

it("shows a photo only for an idea that names one dish", () => {
  expect(pictured("vada pav for two")).toMatch(/vada-pav/);
  expect(pictured("Masala Dosa (Large) from Dosa Hub 3")).toMatch(/masala-dosa/);
  for (const idea of ["biryani for one under 350", "something spicy", "a dessert under 200"]) expect(pictured(idea)).toBeUndefined();
});

it("shows a dish for the hour, and never one that somebody avoids", () => {
  const at = (hour: number, diet: string, ...allergens: string[]) => feastFor({ diet, allergens }, hour)?.photo;
  expect([6, 13, 19, 23, 2].map((h) => at(h, "nonveg"))).toEqual(["masala-dosa", "hyderabadi-chicken-biryani", "kadai-paneer", "gulab-jamun", "gulab-jamun"]);
  for (let h = 0; h < 24; h++) {
    for (const diet of ["veg", "eggetarian"]) expect(at(h, diet)).not.toBe("hyderabadi-chicken-biryani");
    expect(at(h, "veg", "dairy")).toBe("masala-dosa");
    expect(at(h, "jain")).toBeUndefined(); // the menu has none of the four as Jain
  }
});

it("clears the dish away for the conversation, and brings it back for a new one", async () => {
  const { ref } = open({ "POST /chat": reply({ type: "delta", text: "Here." }) });
  const chat = screen.getByLabelText("Chat with Genie");
  await screen.findByText(/Dinner time/);
  expect(chat.className).toBe("chat new");
  expect(chat.querySelector(".feast")).toBeTruthy();
  await type("dosa");
  await screen.findByText("Here.");
  expect(chat.className).toBe("chat");
  act(() => ref.current!.restart());
  expect(chat.className).toBe("chat new");
});

it("does not greet for a moment when an old chat is about to come back", async () => {
  sessionStorage.setItem("twiggy-conversation", "c9");
  let answer = (_: Response) => {};
  open({ "GET /conversations/c9": () => new Promise<Response>((r) => { answer = r; }) });
  await act(() => new Promise((r) => setTimeout(r, 30)));
  expect(screen.queryByText(/Dinner time/)).toBeNull();
  expect(document.querySelector(".feast")).toBeNull();
  await act(async () => answer(Response.json({ messages: [{ role: "user", content: "dosa" }, { role: "assistant", content: "Shall I?" }], awaiting_yes: false })));
  expect(await screen.findByText("Shall I?")).toBeTruthy();
  expect(screen.queryByText(/Dinner time/)).toBeNull();
});

it("greets after all when the old chat is gone", async () => {
  sessionStorage.setItem("twiggy-conversation", "c9");
  open();
  expect(await screen.findByText(/Dinner time/)).toBeTruthy();
});
