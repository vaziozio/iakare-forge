import { useEffect, useState } from "react";
import { api, type LocalModels, type Project, type StackSummary } from "../api/client";
import { applyTheme, readTheme } from "../theme";
import { newestFirst } from "./homeFormat";

export interface ProjectStacks {
  project: Project;
  stacks: StackSummary[];
}

export function Home(props: {
  /** Every project with its stacks: opening one switches to its project. */
  groups: ProjectStacks[];
  onWizard: () => void;
  onHitl: () => void;
  onQuality: () => void;
  onDemo: () => void;
  onLocalDemo: () => void;
  onBlank: () => void;
  onImport: (file: File) => void;
  onOpen: (id: string) => void;
}) {
  const [theme, setTheme] = useState(readTheme);
  const [local, setLocal] = useState<LocalModels | null>(null);
  useEffect(() => {
    api.localModels().then(setLocal, () => setLocal({ configured: false }));
  }, []);
  const localReady = Boolean(local?.configured && local.reachable && !local.missing?.length);
  let localHint = "Checking for a local model server…";
  if (local && !local.configured) localHint = "Off. Start the stack with --profile local (see Getting started) to run with no API key.";
  else if (local && !local.reachable) localHint = "Configured, but the model server is not reachable yet.";
  else if (local?.missing?.length) localHint = `Model server is up; still downloading: ${local.missing.join(", ")}.`;
  else if (localReady)
    localHint = `Runs on this machine with ${local?.chatModel} and ${local?.embedModel}. No API key, nothing leaves your computer.`;

  const toggleTheme = () => {
    const next = theme === "dark" ? "light" : "dark";
    applyTheme(next);
    setTheme(next);
  };

  return (
    <div className="home-layout">
      <aside className="home-sidebar">
        <div className="home-brand">◆ Iakare Forge</div>
        <nav>
          <button className="home-nav-item" onClick={props.onHitl}>
            <strong>HITL actions</strong>
            <span className="muted small">Work that waits on a person: golden-set cases to review, across every project.</span>
          </button>
          <button className="home-nav-item" onClick={props.onQuality}>
            <strong>Quality</strong>
            <span className="muted small">
              Golden sets with every version, the evaluations run on them and what each release relied on.
            </span>
          </button>
        </nav>
        <button className="home-theme" onClick={toggleTheme}>
          {theme === "dark" ? "Light mode" : "Dark mode"}
        </button>
      </aside>
      <div className="home-scroll">
        <div className="home">
          <section className="hero">
            <h1>Design an AI application, visually.</h1>
            <p className="muted">
              Answer three questions and get validated architectures you can edit on a canvas, export as YAML and version. Then run the
              saved version: upload documents, add your own API key and ask questions with cited answers. Infrastructure is not provisioned
              in this version.
            </p>
          </section>

          <section className="start-cards">
            <button className="start-card featured" onClick={props.onDemo}>
              <span className="choice-icon">▶</span>
              <strong>Try the demo</strong>
              <span className="muted">
                A policy assistant that answers from your documents with citations. Upload a PDF, add a Gemini key, ask.
              </span>
            </button>
            <button className="start-card" onClick={props.onLocalDemo} disabled={!localReady} title={localHint}>
              <span className="choice-icon">⌂</span>
              <strong>Try it locally — no API key</strong>
              <span className="muted">{localHint}</span>
            </button>
            <button className="start-card" onClick={props.onWizard}>
              <span className="choice-icon">✨</span>
              <strong>Start with the wizard</strong>
              <span className="muted">Three questions about your use case, data and priorities. Compare three designs.</span>
            </button>
            <button className="start-card" onClick={props.onBlank}>
              <span className="choice-icon">＋</span>
              <strong>Blank canvas</strong>
              <span className="muted">Pick components from the catalog yourself.</span>
            </button>
            <label className="start-card">
              <span className="choice-icon">⇪</span>
              <strong>Import YAML / JSON</strong>
              <span className="muted">Open an exported architecture file.</span>
              <input
                type="file"
                accept=".yaml,.yml,.json,application/json,application/yaml"
                hidden
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) props.onImport(f);
                  e.target.value = "";
                }}
              />
            </label>
          </section>

          {props.groups.some((g) => g.stacks.length > 0) && (
            <section className="recent">
              <h4>Your architectures</h4>
              {newestFirst(props.groups).map((g) => (
                <div key={g.project.id} className="recent-project">
                  {props.groups.length > 1 && <h5 className="muted">{g.project.name}</h5>}
                  <ul>
                    {g.stacks.map((s) => (
                      <li key={s.id}>
                        <button className="recent-item" onClick={() => props.onOpen(s.id)}>
                          <strong>{s.name}</strong>
                          <span className="muted small">
                            {s.latestRevision ? `r${s.latestRevision}` : "draft"} · updated {new Date(s.updatedAt).toLocaleString()}
                          </span>
                        </button>
                      </li>
                    ))}
                  </ul>
                </div>
              ))}
            </section>
          )}
        </div>
      </div>
    </div>
  );
}
