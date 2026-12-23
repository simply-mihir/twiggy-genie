import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import { serve, sse, streamed } from "./test-utils";

// The browser's speech engines, replaced: these tests cover our side of them, not the microphone.
class Ear {
  static last: Ear;
  lang = ""; interimResults = false;
  onresult: any; onerror: any; onend: any;
  start = vi.fn(); stop = vi.fn(); abort = vi.fn();
  constructor() { Ear.last = this; }
  hear(text: string, isFinal: boolean) { this.onresult({ results: [Object.assign([{ transcript: text }], { isFinal })] }); }
}
const said: { text: string; lang: string }[] = [];
const ME = { name: "", diet: "veg", allergens: [], city: "Pune", area: "", address: "", budget: 500 };

beforeEach(() => {
  said.length = 0;
  sessionStorage.clear();
  vi.resetModules();
  vi.stubGlobal("webkitSpeechRecognition", Ear);
  vi.stubGlobal("SpeechSynthesisUtterance", class { lang = ""; constructor(readonly text: string) {} });
  vi.stubGlobal("speechSynthesis", { cancel: vi.fn(), speak: (u: { text: string; lang: string }) => said.push(u) });
});

async function open() {
  const calls = serve({
    "GET /suggestions": { greeting: "Hi", reason: "", ideas: [], usual: null },
    "POST /chat": () => streamed(sse({ type: "meta", conversation_id: "c" }, { type: "delta", text: "• 1 × Dosa: ₹200\nOrder kar doon? (haan / nahi)" }, { type: "done" })),
  });
  const { Chat } = await import("./Chat");
  const none = () => {};
  render(<Chat me={ME} ref={null} onCart={none} onOrder={none} onGroup={none} />);
  return calls;
}

it("shows words as they are heard, sends the finished sentence and reads the answer aloud", async () => {
  const calls = await open();
  await userEvent.click(screen.getByRole("button", { name: "Speak your order" }));
  expect(Ear.last.start).toHaveBeenCalled();
  expect(Ear.last.lang).toBe("en-IN");
  act(() => Ear.last.hear("ek masala", false));
  expect((screen.getByLabelText("Message") as HTMLInputElement).value).toBe("ek masala");
  expect(calls.some((c) => c.route === "POST /chat")).toBe(false);
  await act(async () => Ear.last.hear("ek masala dosa", true));
  await screen.findByText(/Order kar doon/);
  expect(calls.at(-1)!.body.message).toBe("ek masala dosa");
  await vi.waitFor(() => expect(said.map((u) => u.text.trim())).toEqual(["1 × Dosa: rupees 200\nOrder kar doon?"]));
});

it.each([["not-allowed", /Allow the microphone/], ["no-speech", /didn't hear anything/], ["network", /You can type instead/]])(
  "explains a %s problem", async (error, text) => {
    await open();
    await userEvent.click(screen.getByRole("button", { name: "Speak your order" }));
    act(() => Ear.last.onerror({ error }));
    expect(await screen.findByText(text)).toBeTruthy();
  });

it("hides the microphone where the browser cannot listen", async () => {
  vi.stubGlobal("webkitSpeechRecognition", undefined);
  await open();
  expect(screen.queryByRole("button", { name: "Speak your order" })).toBeNull();
});
