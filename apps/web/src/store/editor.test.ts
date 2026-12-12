import { describe, expect, it } from "vitest";
import { components, templates } from "../test/fixtures";
import { createEditorStore, HISTORY_LIMIT } from "./editor";

function setup() {
  const store = createEditorStore();
  store.getState().setCatalog(components, templates);
  return store;
}

describe("editor store", () => {
  it("adds, connects, undoes and redoes", () => {
    const s = setup();
    const st = () => s.getState();
    const model = st().addComponent("model.gemini@0.1.0", { x: 0, y: 0 })!;
    const agent = st().addComponent("agent.bounded@0.1.0", { x: 300, y: 0 })!;
    expect(st().connect({ node: model, port: "inference" }, { node: agent, port: "model" })).toBe("e1");
    expect(st().doc.edges).toHaveLength(1);
    st().undo();
    expect(st().doc.edges).toHaveLength(0);
    st().redo();
    expect(st().doc.edges).toHaveLength(1);
    expect(st().dirty).toBe(true);
  });

  it("declares the first entrypoint component as the architecture's entrypoint", () => {
    const s = setup();
    const st = () => s.getState();
    const entry = st().addComponent("runtime.http@0.1.0", { x: 0, y: 0 })!;
    expect(st().doc.entrypoints).toEqual([{ id: entry, node: entry, port: "request" }]);
    // A second entry component does not replace the declared one.
    st().addComponent("runtime.http@0.1.0", { x: 0, y: 200 });
    expect(st().doc.entrypoints).toHaveLength(1);
    // Other components declare nothing.
    st().addComponent("agent.bounded@0.1.0", { x: 300, y: 0 });
    expect(st().doc.entrypoints).toHaveLength(1);
    st().removeItems([entry]);
    expect(st().doc.entrypoints).toEqual([]);
    st().undo();
    expect(st().doc.entrypoints).toEqual([{ id: entry, node: entry, port: "request" }]);
  });

  it("rejects invalid connections without touching history", () => {
    const s = setup();
    const model = s.getState().addComponent("model.gemini@0.1.0", { x: 0, y: 0 })!;
    const mem = s.getState().addComponent("memory.session@0.1.0", { x: 0, y: 0 })!;
    const before = s.getState().past.length;
    expect(s.getState().connect({ node: model, port: "inference" }, { node: mem, port: "store" })).toBeNull();
    expect(s.getState().past.length).toBe(before);
  });

  it("records a drag as a single history entry", () => {
    const s = setup();
    const id = s.getState().addComponent("chunker.recursive@0.1.0", { x: 0, y: 0 })!;
    const before = s.getState().past.length;
    s.getState().beginDrag();
    for (let i = 1; i <= 5; i++) s.getState().moveItem(id, { x: i * 10, y: 0 });
    s.getState().endDrag();
    expect(s.getState().past.length).toBe(before + 1);
    expect(s.getState().doc.layout[id]).toMatchObject({ x: 50, y: 0 });
    s.getState().undo();
    expect(s.getState().doc.layout[id]).toMatchObject({ x: 0, y: 0 });
  });

  it("caps history", () => {
    const s = setup();
    for (let i = 0; i < HISTORY_LIMIT + 20; i++) s.getState().edit((d) => void (d.metadata.name = `n${i}`));
    expect(s.getState().past.length).toBe(HISTORY_LIMIT);
  });

  it("edits inside a subgraph via path", () => {
    const s = setup();
    const tpl = templates.find((t) => t.id === "template.enterprise-rag")!;
    const sg = s.getState().addTemplate(tpl, { x: 0, y: 0 });
    s.getState().setPath([sg]);
    s.getState().updateNode("retrieve", (n) => void (n.config.topK = 9));
    const inner = s.getState().doc.subgraphs[0]!.nodes.find((n) => n.id === "retrieve")!;
    expect(inner.config.topK).toBe(9);
    s.getState().setPath(["missing"]);
    expect(s.getState().path).toEqual([sg]);
  });

  it("no-op edits do not create history", () => {
    const s = setup();
    s.getState().edit(() => undefined);
    expect(s.getState().past).toHaveLength(0);
  });
});
