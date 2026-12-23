import { vi } from "vitest";

const encode = new TextEncoder();
export const sse = (...events: object[]) => events.map((e) => `data: ${JSON.stringify(e)}\n\n`).join("");

/** A chat response, cut into pieces of any size: the network does not respect event or letter boundaries. */
export function streamed(text: string, size = 7) {
  const bytes = encode.encode(text);
  return new Response(new ReadableStream({
    start(c) {
      for (let i = 0; i < bytes.length; i += size) c.enqueue(bytes.slice(i, i + size));
      c.close();
    },
  }));
}

type Answer = unknown | ((body: any) => Response | Promise<Response>);

/** Answers /api calls by "METHOD path". Returns the calls that were made. */
export function serve(routes: Record<string, Answer>) {
  const calls: { route: string; body: any }[] = [];
  vi.stubGlobal("fetch", async (url: string, init: RequestInit = {}) => {
    const route = `${init.method ?? "GET"} ${url.replace("/api", "")}`, body = init.body ? JSON.parse(String(init.body)) : null;
    calls.push({ route, body });
    if (!(route in routes)) return Response.json({ error: { message: `No ${route}`, code: "NOT_FOUND" } }, { status: 404 });
    const answer = routes[route];
    return typeof answer === "function" ? answer(body) : Response.json(answer);
  });
  return calls;
}
