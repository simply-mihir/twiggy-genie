import { describe, expect, it } from "vitest";
import { api, ApiError, chat, pretty, rupees } from "./api";
import { serve, sse, streamed } from "./test-utils";

describe("chat stream", () => {
  it.each([1, 3, 1000])("puts events back together from %i-byte pieces", async (size) => {
    const events = [{ type: "meta", conversation_id: "c1" }, { type: "delta", text: "₹300 का खाना 🍛" }, { type: "done" }];
    serve({ "POST /chat": () => streamed(sse(...events), size) });
    const seen: object[] = [];
    await chat("hi", null, (e) => seen.push(e));
    expect(seen).toEqual(events);
  });

  it("reports a refused message with its reason", async () => {
    serve({ "POST /chat": () => Response.json({ error: { code: "RATE_LIMITED", message: "Too many requests." } }, { status: 429 }) });
    await expect(chat("hi", null, () => {})).rejects.toMatchObject({ message: "Too many requests.", status: 429, code: "RATE_LIMITED" });
  });
});

it("copes with an error page that is not JSON, as a sleeping host sends", async () => {
  serve({ "GET /cart": () => new Response("<h1>502</h1>", { status: 502 }) });
  await expect(api("/cart")).rejects.toBeInstanceOf(ApiError);
});

it("writes money and statuses the Indian and human way", () => {
  expect(rupees(123456)).toBe("₹1,23,456");
  expect(pretty("OUT_FOR_DELIVERY")).toBe("Out for delivery");
});
