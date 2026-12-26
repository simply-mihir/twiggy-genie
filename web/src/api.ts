export type Profile = {
  id?: string; email?: string | null; name: string; diet: string; allergens: string[]; city: string; area: string; address: string;
  budget: number | null; lat?: number; lng?: number;
};
export type Options = { cities: string[]; areas: Record<string, string[]>; places: Record<string, Record<string, [number, number]>>; reach_km: number; allergens: string[]; mcp_url: string; llm: boolean };
export type Line = { dish_id: string; name: string; quantity: number; line_total: number; added_by: string | null };
export type Cart = { restaurant_name: string | null; items: Line[]; total: number; eta_minutes: number | null };
export type Preview = Cart & { restaurant_name: string; delivery_address: string };
export type Order = {
  order_id: string; status: string; restaurant_name: string; total: number; items: Line[];
  history: { status: string }[]; can_cancel: boolean;
};
export type Group = { url: string; code: string; restaurant_name: string; members: string[]; expires_in_seconds: number };
export type GroupView = {
  host: string; restaurant_name: string; open: boolean; order_status: string | null; total: number;
  me: { name: string; diet: string; allergens: string[] } | null; items: (Line & { mine: boolean })[];
};
export type Dish = { id: string; name: string; price: number; spice_level: number; rating: number };
export type Starters = { greeting: string; reason: string; ideas: string[]; usual: string | null };
export type ChatEvent =
  | { type: "meta"; conversation_id: string }
  | { type: "delta" | "replace"; text: string }
  | { type: "tool"; name: string; args: Record<string, unknown>; ok: boolean; summary: string }
  | { type: "cart"; cart: Cart }
  | { type: "order"; order: Order }
  | { type: "group"; group: Group }
  | { type: "error"; message: string }
  | { type: "fixes"; replies: string[] }
  | { type: "preview"; preview: Preview }
  | { type: "ask" | "done" };

export class ApiError extends Error {
  constructor(message: string, readonly status: number, readonly code = "") { super(message); }
}

async function failure(r: Response) {
  const body = await r.json().catch(() => null);
  return new ApiError(body?.error?.message ?? "Twiggy did not respond. Try again.", r.status, body?.error?.code);
}

export async function api<T = unknown>(path: string, method = "GET", body?: unknown): Promise<T> {
  const r = await fetch("/api" + path, {
    method, headers: body ? { "Content-Type": "application/json" } : {}, body: body ? JSON.stringify(body) : undefined,
  });
  if (!r.ok) throw await failure(r);
  return r.status === 204 ? (undefined as T) : r.json();
}

/** One Genie turn: posts the message and hands over each server event as it arrives. */
export async function chat(message: string, conversation: string | null, onEvent: (e: ChatEvent) => void) {
  const r = await fetch("/api/chat", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ message, conversation_id: conversation }),
  });
  if (!r.ok || !r.body) throw await failure(r);
  const reader = r.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    buffer += value;
    const parts = buffer.split("\n\n");
    buffer = parts.pop()!;
    for (const p of parts) if (p.startsWith("data: ")) onEvent(JSON.parse(p.slice(6)));
  }
}

export const rupees = (n: number) => "₹" + n.toLocaleString("en-IN");
export const pretty = (s: string) => s.replaceAll("_", " ").toLowerCase().replace(/^./, (c) => c.toUpperCase());
export const messageOf = (e: unknown) => (e instanceof Error ? e.message : "Something went wrong. Try again.");
export const finished = (status: string) => status === "DELIVERED" || status === "CANCELLED";
