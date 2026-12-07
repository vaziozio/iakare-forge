import type { StackSummary } from "../api/client";

export function Home(props: {
  stacks: StackSummary[];
  onWizard: () => void;
  onDemo: () => void;
  onBlank: () => void;
  onImport: (file: File) => void;
  onOpen: (id: string) => void;
}) {
  return (
    <div className="home">
      <section className="hero">
        <div className="home-brand">◆ Iakare Forge</div>
        <h1>Design an AI application, visually.</h1>
        <p className="muted">
          Answer three questions and get validated architectures you can edit on a canvas, export as YAML and version. Then run
          the saved version: upload documents, add your own API key and ask questions with cited answers. Infrastructure is not
          provisioned in this version.
        </p>
      </section>

      <section className="start-cards">
        <button className="start-card featured" onClick={props.onDemo}>
          <span className="choice-icon">▶</span>
          <strong>Try the demo</strong>
          <span className="muted">A policy assistant that answers from your documents with citations. Upload a PDF, add a Gemini key, ask.</span>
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

      {props.stacks.length > 0 && (
        <section className="recent">
          <h4>Your architectures</h4>
          <ul>
            {props.stacks.map((s) => (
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
        </section>
      )}
    </div>
  );
}
