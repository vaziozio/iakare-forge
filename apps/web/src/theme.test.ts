import { afterEach, describe, expect, it, vi } from "vitest";
import { applyTheme, readTheme } from "./theme";

function stubStorage(initial: Record<string, string> = {}) {
  const store = new Map(Object.entries(initial));
  vi.stubGlobal("localStorage", {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => void store.set(k, v),
  });
  return store;
}

describe("theme", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("is dark without storage, with nothing stored, or with an unknown value", () => {
    expect(readTheme()).toBe("dark");
    stubStorage();
    expect(readTheme()).toBe("dark");
    stubStorage({ "iakare.theme": "solarized" });
    expect(readTheme()).toBe("dark");
  });

  it("applies the theme to <html> and remembers it", () => {
    const store = stubStorage();
    const html = { dataset: {} as Record<string, string> };
    vi.stubGlobal("document", { documentElement: html });
    applyTheme("light");
    expect(html.dataset.theme).toBe("light");
    expect(readTheme()).toBe("light");
    expect(store.get("iakare.theme")).toBe("light");
  });
});
