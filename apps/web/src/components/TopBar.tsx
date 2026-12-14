import { useEffect, useRef, useState } from "react";
import { useEditor, editorStore } from "../store";

interface Props {
  latestRevision: number;
  busy: boolean;
  paletteOpen: boolean;
  runOpen: boolean;
  onToggleRun: () => void;
  historyOpen: boolean;
  onToggleHistory: () => void;
  runsView: boolean;
  onToggleRunsView: () => void;
  onHome: () => void;
  onHitl: () => void;
  onQuality: () => void;
  onTogglePalette: () => void;
  onSettings: () => void;
  onSave: () => void;
  onCommit: () => void;
  onValidate: () => void;
  onImport: (file: File) => void;
  onExport: (format: "yaml" | "json") => void;
}

export function TopBar(p: Props) {
  const doc = useEditor((s) => s.doc);
  const dirty = useEditor((s) => s.dirty);
  const canUndo = useEditor((s) => s.past.length > 0);
  const canRedo = useEditor((s) => s.future.length > 0);
  const path = useEditor((s) => s.path);
  const st = editorStore.getState();
  const [menu, setMenu] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!menu) return;
    const close = (e: MouseEvent) => !menuRef.current?.contains(e.target as Node) && setMenu(false);
    window.addEventListener("mousedown", close);
    return () => window.removeEventListener("mousedown", close);
  }, [menu]);

  const close = () => setMenu(false);

  return (
    <header className="topbar">
      <button className="link brand" onClick={p.onHome} title="Back to start">
        ◆ Iakare Forge
      </button>
      <nav className="breadcrumb" aria-label="Subgraph path">
        <button className="link crumb" onClick={() => st.setPath([])}>
          {doc.metadata.name}
        </button>
        {path.map((id, i) => (
          <span key={id}>
            {" "}
            ›{" "}
            <button className="link crumb" onClick={() => st.setPath(path.slice(0, i + 1))}>
              {id}
            </button>
          </span>
        ))}
        <button
          className={p.historyOpen ? "link revision on" : "link revision"}
          title="Latest saved version (immutable revision). Click for the history and what changed."
          onClick={p.onToggleHistory}
        >
          {p.latestRevision ? `v${p.latestRevision}` : "draft"}
          {dirty ? " · unsaved" : " · saved"}
        </button>
      </nav>
      <div className="spacer" />
      <button className={p.paletteOpen ? "on" : ""} onClick={p.onTogglePalette} title="Show the component catalog">
        ＋ Add component
      </button>
      <button onClick={() => st.undo()} disabled={!canUndo} title="Undo (Ctrl+Z)" aria-label="Undo">
        ↶
      </button>
      <button onClick={() => st.redo()} disabled={!canRedo} title="Redo (Ctrl+Shift+Z)" aria-label="Redo">
        ↷
      </button>
      <button className="primary" onClick={p.onSave} disabled={p.busy || !dirty} title="Save draft (Ctrl+S)">
        Save
      </button>
      <button className={p.runOpen ? "on run-btn" : "run-btn"} onClick={p.onToggleRun} title="Run a saved version with real providers">
        ▶ Run
      </button>
      <button
        className={p.runsView ? "on" : ""}
        onClick={p.onToggleRunsView}
        title="Runs of this stack: volume, errors, latency, cost and quality per day and per version"
      >
        {p.runsView ? "◧ Design" : "▤ Runs"}
      </button>
      <div className="menu" ref={menuRef}>
        <button onClick={() => setMenu(!menu)} aria-haspopup="menu" aria-expanded={menu}>
          More ▾
        </button>
        {menu && (
          <div className="menu-list" role="menu">
            <MenuItem label="Save as new version…" onPick={p.onCommit} hint="immutable revision" close={close} />
            <MenuItem
              label="Version history"
              onPick={() => !p.historyOpen && p.onToggleHistory()}
              hint="what changed between versions"
              close={close}
            />
            <MenuItem label="Export YAML" onPick={() => p.onExport("yaml")} close={close} />
            <MenuItem label="Export JSON" onPick={() => p.onExport("json")} close={close} />
            <MenuItem label="Import file…" onPick={() => fileRef.current?.click()} close={close} />
            <MenuItem label="Architecture settings" onPick={p.onSettings} hint="policies, requirements" close={close} />
            <MenuItem label="Run validation & record" onPick={p.onValidate} close={close} />
            <MenuItem label="HITL actions" onPick={p.onHitl} hint="work that waits on a person" close={close} />
            <MenuItem label="Quality" onPick={p.onQuality} hint="golden sets, evaluations, release evidence" close={close} />
            <hr />
            <MenuItem
              label="Release…"
              onPick={() => !p.runOpen && p.onToggleRun()}
              hint="plan, approve and apply a saved version, in the Run panel"
              close={close}
            />
          </div>
        )}
      </div>
      <input
        ref={fileRef}
        type="file"
        accept=".yaml,.yml,.json,application/json,application/yaml"
        hidden
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) p.onImport(f);
          e.target.value = "";
        }}
      />
    </header>
  );
}

function MenuItem(props: { label: string; hint?: string; onPick: () => void; close: () => void }) {
  return (
    <button
      role="menuitem"
      onClick={() => {
        props.close();
        props.onPick();
      }}
    >
      {props.label}
      {props.hint && <span className="muted small">{props.hint}</span>}
    </button>
  );
}
