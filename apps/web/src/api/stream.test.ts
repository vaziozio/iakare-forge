import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, invokeStream } from "./client";

/** A fetch whose response body is fed by `feed` and errors when the request is aborted, as a browser's does. */
function stubFetch(feed: (push: (text: string) => void, close: () => void) => void) {
  vi.stubGlobal("fetch", (_url: string, init: RequestInit) => {
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        const enc = new TextEncoder();
        init.signal?.addEventListener("abort", () => controller.error(new DOMException("aborted", "AbortError")));
        feed(
          (text) => controller.enqueue(enc.encode(text)),
          () => controller.close(),
        );
      },
    });
    return Promise.resolve(new Response(body, { status: 200, headers: { "Content-Type": "text/event-stream" } }));
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("invokeStream", () => {
  it("gives up with a clear error when the stream goes silent (dead connection)", async () => {
    stubFetch(() => undefined); // headers arrive, then nothing, and the connection never closes
    const err = await invokeStream("s", "q", "p", () => undefined, {}, undefined, 60).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).problem.title).toBe("The API stopped responding during the run");
  });

  it("keeps waiting while heartbeats arrive, then returns the result", async () => {
    stubFetch((push, close) => {
      let n = 0;
      const beat = setInterval(() => {
        push(": ping\n\n");
        if (++n === 5) {
          clearInterval(beat);
          push('event: done\ndata: {"answer":"ok"}\n\n');
          close();
        }
      }, 30);
    });
    const out = await invokeStream("s", "q", "p", () => undefined, {}, undefined, 60);
    expect(out.answer).toBe("ok"); // 150 ms in total, longer than the 60 ms idle limit
  });

  it("reports a stream that closes without a result", async () => {
    stubFetch((_push, close) => close());
    const err = await invokeStream("s", "q", "p", () => undefined, {}, undefined, 1000).catch((e: unknown) => e);
    expect((err as ApiError).problem.title).toBe("The answer stream ended unexpectedly");
  });
});

describe("invokeStream when the API is down", () => {
  it("explains a non-JSON 502 from the dev proxy instead of showing its status text", async () => {
    vi.stubGlobal("fetch", () => Promise.resolve(new Response("", { status: 502, statusText: "OK" })));
    const err = await invokeStream("s", "q", "p", () => undefined).catch((e: unknown) => e);
    expect((err as ApiError).problem.title).toBe("Iakare Forge API is not reachable");
  });
});
