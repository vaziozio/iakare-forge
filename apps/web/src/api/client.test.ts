import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, IDEMPOTENT_RETRY_WAITS_MS, api } from "./client";

/** A fetch that gives these outcomes in order (an error to throw, or a response), then 201 with a project. */
function stubFetch(...outcomes: (Error | Response)[]) {
  const keys: (string | null)[] = [];
  vi.stubGlobal("fetch", (_url: string, init: RequestInit) => {
    keys.push(new Headers(init.headers).get("Idempotency-Key"));
    const next =
      outcomes.shift() ??
      new Response(JSON.stringify({ id: "p1", name: "x" }), { status: 201, headers: { "Content-Type": "application/json" } });
    return next instanceof Error ? Promise.reject(next) : Promise.resolve(next);
  });
  return keys;
}

const settle = async <T>(promise: Promise<T>) => {
  const outcome = promise.then(
    (value) => ({ value }),
    (error: unknown) => ({ error }),
  );
  await vi.runAllTimersAsync();
  return outcome;
};

beforeEach(() => vi.useFakeTimers());
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("idempotent requests (ADR-0059)", () => {
  it("sends the request again with the same key when no answer came", async () => {
    const keys = stubFetch(new TypeError("Failed to fetch"), new Response("Bad Gateway", { status: 502 }));
    const outcome = await settle(api.createProject("x"));
    expect(outcome).toEqual({ value: { id: "p1", name: "x" } });
    expect(keys).toHaveLength(3);
    expect(new Set(keys).size).toBe(1);
    expect(keys[0]).toMatch(/^[0-9a-f]{32}$/);
  });

  it("gives up after the last wait and says the server is unreachable", async () => {
    const keys = stubFetch(...Array.from({ length: 5 }, () => new TypeError("Failed to fetch")));
    const outcome = await settle(api.reindex("s"));
    expect((outcome as { error: ApiError }).error.problem.status).toBe(0);
    expect(keys).toHaveLength(IDEMPOTENT_RETRY_WAITS_MS.length + 1);
  });

  it("never repeats a request the API answered", async () => {
    const problem = { type: "about:blank", title: "Request not finished", status: 409 };
    const keys = stubFetch(new Response(JSON.stringify(problem), { status: 409, headers: { "Content-Type": "application/problem+json" } }));
    const outcome = await settle(api.startEval("s", { datasetId: "d" } as never));
    expect((outcome as { error: ApiError }).error.problem.title).toBe("Request not finished");
    expect(keys).toHaveLength(1);
  });

  it("sends no key on endpoints without support, and never repeats them", async () => {
    const keys = stubFetch(new TypeError("Failed to fetch"));
    const outcome = await settle(api.createAppKey("s", { name: "k", assertPrincipal: false, expiresInDays: null, ratePerMinute: 60 }));
    expect(outcome).toHaveProperty("error");
    expect(keys).toEqual([null]);
  });
});
