import { describe, expect, it } from "vitest";
import { components, templates } from "../test/fixtures";
import {
  autoLayout,
  checkConnection,
  compatibleComponents,
  emptyStack,
  instantiateTemplate,
  itemIds,
  itemPorts,
  looksLikeSecret,
  newNode,
  removeItem,
  uniqueId,
  unqualify,
  type Registry,
} from "./graph";

const registry: Registry = new Map(components.map((c) => [`${c.id}@${c.version}`, c]));
const m = (ref: string) => {
  const x = registry.get(ref);
  if (!x) throw new Error(ref);
  return x;
};

function stackWith(...refs: string[]) {
  const doc = emptyStack();
  for (const r of refs) doc.nodes.push(newNode(m(r), itemIds(doc)));
  return doc;
}

describe("checkConnection", () => {
  it("accepts matching type and kind", () => {
    const doc = stackWith("model.gemini@0.1.0", "agent.bounded@0.1.0");
    const r = checkConnection(doc, registry, { node: "gemini", port: "inference" }, { node: "bounded", port: "model" });
    expect(r).toEqual({ ok: true, kind: "dependency" });
  });

  it("rejects type mismatch, direction, self-loop and unknown ports", () => {
    const doc = stackWith("model.gemini@0.1.0", "agent.bounded@0.1.0");
    expect(checkConnection(doc, registry, { node: "gemini", port: "inference" }, { node: "bounded", port: "toolkit" }).ok).toBe(false);
    expect(checkConnection(doc, registry, { node: "bounded", port: "model" }, { node: "gemini", port: "inference" }).ok).toBe(false);
    expect(checkConnection(doc, registry, { node: "bounded", port: "answer" }, { node: "bounded", port: "request" }).ok).toBe(false);
    expect(checkConnection(doc, registry, { node: "gemini", port: "nope" }, { node: "bounded", port: "model" }).ok).toBe(false);
  });

  it("enforces single-cardinality inputs and duplicates", () => {
    const doc = stackWith("model.gemini@0.1.0", "model.openai@0.1.0", "agent.bounded@0.1.0");
    doc.edges.push({
      id: "e1",
      source: { node: "gemini", port: "inference" },
      target: { node: "bounded", port: "model" },
      kind: "dependency",
    });
    expect(checkConnection(doc, registry, { node: "openai", port: "inference" }, { node: "bounded", port: "model" }).reason).toMatch(
      /single/,
    );
    expect(checkConnection(doc, registry, { node: "gemini", port: "inference" }, { node: "bounded", port: "model" }).reason).toMatch(
      /Already/,
    );
  });

  it("resolves subgraph public ports through the template", () => {
    const doc = stackWith("runtime.http@0.1.0");
    const tpl = templates.find((t) => t.id === "template.agent-toolkit")!;
    doc.subgraphs.push(instantiateTemplate(tpl, itemIds(doc)));
    const ports = itemPorts(doc, "agent-toolkit", registry);
    expect(ports.find((p) => p.id === "request")).toMatchObject({ type: "app.request.v1", direction: "input", resolved: true });
    expect(checkConnection(doc, registry, { node: "http", port: "request" }, { node: "agent-toolkit", port: "request" }).ok).toBe(true);
  });
});

describe("helpers", () => {
  it("creates unique ids and node defaults", () => {
    expect(uniqueId("chunker", new Set(["chunker", "chunker-2"]))).toBe("chunker-3");
    expect(uniqueId("9bad id", new Set())).toBe("bad-id");
    const n = newNode(m("chunker.recursive@0.1.0"), new Set());
    expect(n.config).toEqual({ chunkSize: 512, overlap: 64 });
    expect(newNode(m("model.gemini@0.1.0"), new Set()).config.modelId).toBeNull();
  });

  it("removes items with their edges", () => {
    const doc = stackWith("model.gemini@0.1.0", "agent.bounded@0.1.0");
    doc.edges.push({
      id: "e1",
      source: { node: "gemini", port: "inference" },
      target: { node: "bounded", port: "model" },
      kind: "dependency",
    });
    removeItem(doc, "gemini");
    expect(doc.edges).toHaveLength(0);
    expect(doc.nodes.map((n) => n.id)).toEqual(["bounded"]);
  });

  it("lays out deterministically by dependency rank", () => {
    const doc = stackWith("model.gemini@0.1.0", "agent.bounded@0.1.0");
    doc.edges.push({
      id: "e1",
      source: { node: "gemini", port: "inference" },
      target: { node: "bounded", port: "model" },
      kind: "dependency",
    });
    const a = autoLayout(doc);
    expect(a).toEqual(autoLayout(doc));
    expect(a.bounded!.x).toBeGreaterThan(a.gemini!.x);
  });

  it("suggests compatible components", () => {
    const port = m("agent.bounded@0.1.0").ports.find((p) => p.id === "model")!;
    const names = compatibleComponents(port, registry).map((c) => c.manifest.id);
    expect(names).toContain("model.anthropic");
    expect(names).not.toContain("memory.session");
  });

  it("detects obvious secrets but allows references", () => {
    expect(looksLikeSecret("apiKey", "abc")).toBe(true);
    expect(looksLikeSecret("note", "sk-abcdefghijklmnopqrstuvwxyz")).toBe(true);
    expect(looksLikeSecret("apiKey", "secret://x/y")).toBe(false);
    expect(looksLikeSecret("maxTokens", "100")).toBe(false);
  });

  it("splits qualified ids", () => {
    expect(unqualify("a/b/c")).toEqual({ path: ["a", "b"], id: "c" });
  });
});
