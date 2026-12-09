import { useMemo, useState } from "react";
import type { ComponentStatus } from "../ir/types";
import { editorStore, useEditor } from "../store";
import { DND_COMPONENT, DND_TEMPLATE } from "./Canvas";
import { latestPerId } from "./strategyFormat";

export function Palette() {
  const registry = useEditor((s) => s.registry);
  const templates = useEditor((s) => s.templates);
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState<ComponentStatus | "all">("all");

  const groups = useMemo(() => {
    const q = query.trim().toLowerCase();
    const out = new Map<string, typeof list>();
    // One entry per component, its latest version; older versions only resolve saved designs.
    const list = latestPerId(registry.values()).filter((m) => {
      if (status !== "all" && m.status !== status) return false;
      if (!q) return true;
      return [m.displayName, m.id, m.category, m.description, ...m.capabilities].some((t) => t.toLowerCase().includes(q));
    });
    for (const m of list.sort((a, b) => a.displayName.localeCompare(b.displayName))) {
      out.set(m.category, [...(out.get(m.category) ?? []), m]);
    }
    return [...out.entries()].sort(([a], [b]) => a.localeCompare(b));
  }, [registry, query, status]);

  const filteredTemplates = templates.filter((t) => {
    const q = query.trim().toLowerCase();
    return !q || [t.displayName, t.id, t.description, ...t.capabilities].some((s) => s.toLowerCase().includes(q));
  });

  const addAtOrigin = (ref: string) => editorStore.getState().addComponent(ref, { x: 40, y: 40 });

  return (
    <aside className="palette" aria-label="Component catalog">
      <div className="palette-search">
        <input
          type="search"
          placeholder="Search name or capability…"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          aria-label="Search components"
        />
        <select value={status} onChange={(e) => setStatus(e.target.value as ComponentStatus | "all")} aria-label="Filter by status">
          <option value="all">All statuses</option>
          <option value="implemented">Implemented</option>
          <option value="experimental">Experimental</option>
          <option value="planned">Planned</option>
        </select>
      </div>
      <p className="palette-note">
        Components marked <span className="badge planned">planned</span> are design-time only: no runtime adapter exists yet.
      </p>
      {filteredTemplates.length > 0 && (
        <section>
          <h4>Templates</h4>
          {filteredTemplates.map((t) => {
            const ref = `${t.id}@${t.version}`;
            return (
              <button
                key={ref}
                className="palette-item template"
                draggable
                onDragStart={(e) => e.dataTransfer.setData(DND_TEMPLATE, ref)}
                onClick={() => editorStore.getState().addTemplate(t, { x: 40, y: 40 })}
                title={t.description}
              >
                <span className="name">▣ {t.displayName}</span>
                <span className="meta">{t.capabilities.slice(0, 3).join(", ")}</span>
              </button>
            );
          })}
        </section>
      )}
      {groups.map(([category, items]) => (
        <section key={category}>
          <h4>{category.replace("_", " ")}</h4>
          {items.map((m) => {
            const ref = `${m.id}@${m.version}`;
            return (
              <button
                key={ref}
                className="palette-item"
                draggable
                onDragStart={(e) => e.dataTransfer.setData(DND_COMPONENT, ref)}
                onClick={() => addAtOrigin(ref)}
                title={`${m.description}\nDrag onto the canvas or click to add.`}
              >
                <span className="name">{m.displayName}</span>
                <span className="meta">
                  <span className={`badge ${m.status}`}>{m.status}</span> {m.capabilities.slice(0, 2).join(", ")}
                </span>
              </button>
            );
          })}
        </section>
      ))}
      {groups.length === 0 && filteredTemplates.length === 0 && <p className="empty">No components match.</p>}
    </aside>
  );
}
