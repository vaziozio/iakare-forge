// Files for the wizard (ADR-0031): requirement files and sample documents, profiled on the server and dropped there.
// The profile (metadata) drives the chunking suggestion by rules; the text extract goes to the description only when the
// user adds it, and from there to a model only with the description's own consent.
import { useState } from "react";
import { api, type FileProfile } from "../api/client";
import { piiSummary, sizeLabel } from "./fileProfileFormat";

const ACCEPT = ".pdf,.txt,.md,.markdown,.csv,.json";
const MAX_FILES = 10;

export function WizardFiles(props: { files: FileProfile[]; onFiles: (files: FileProfile[]) => void; onAddText: (text: string) => void }) {
  const [busy, setBusy] = useState(false);
  const [errors, setErrors] = useState<string[]>([]);
  const [open, setOpen] = useState<string | null>(null);

  const add = async (list: FileList | null) => {
    if (!list?.length) return;
    setBusy(true);
    const found: FileProfile[] = [];
    const problems: string[] = [];
    for (const file of Array.from(list).slice(0, Math.max(0, MAX_FILES - props.files.length))) {
      try {
        found.push(await api.profileFile(file));
      } catch (err) {
        problems.push(`${file.name}: ${err instanceof Error ? err.message : String(err)}`);
      }
    }
    if (list.length > MAX_FILES - props.files.length) problems.push(`At most ${MAX_FILES} files.`);
    const names = new Set(found.map((f) => f.filename));
    props.onFiles([...props.files.filter((f) => !names.has(f.filename)), ...found]);
    setErrors(problems);
    setBusy(false);
  };

  return (
    <section className="wizard-files">
      <h3>Files (optional)</h3>
      <p className="muted small">
        Requirements or sample documents: PDF, text, Markdown, CSV or JSON, up to 10 MB each. This server reads them to describe their shape
        (length, headings, tables, language, personal-data patterns) and keeps nothing. No model sees a file; you can add its text to the
        description above, where you choose what is sent.
      </p>
      <label className="button">
        {busy ? "Reading…" : "Add files…"}
        <input
          type="file"
          accept={ACCEPT}
          multiple
          hidden
          disabled={busy}
          onChange={(e) => {
            void add(e.target.files);
            e.target.value = "";
          }}
        />
      </label>
      {errors.map((e) => (
        <p key={e} className="error small">
          {e}
        </p>
      ))}
      <ul className="file-profiles">
        {props.files.map((f) => {
          const pii = piiSummary(f);
          return (
            <li key={f.filename}>
              <div className="file-head">
                <strong>{f.filename}</strong>
                <span className="muted small">
                  {f.kind.toUpperCase()} · {sizeLabel(f.bytes)}
                  {f.kind === "pdf" ? ` · ${f.pagesWithText}/${f.pages} pages with text` : ""} · ~{f.approxTokens.toLocaleString()} tokens
                </span>
                <button className="link" onClick={() => props.onFiles(props.files.filter((x) => x.filename !== f.filename))}>
                  remove
                </button>
              </div>
              <p className="small">
                {f.units.count} {f.units.unit}
                {f.units.count === 1 ? "" : "s"}, median ~{f.units.medianTokens} tokens (90% under {f.units.p90Tokens})
                {f.headings
                  ? ` · ${f.headings} heading${f.headings === 1 ? "" : "s"}${f.headingsMethod === "heuristic" ? " (guessed from short lines)" : ""}`
                  : ""}
                {f.tables
                  ? ` · ${f.kind === "csv" ? `table of ${f.tableRows} rows × ${f.columns ?? "?"} columns` : `${f.tables} table${f.tables === 1 ? "" : "s"}`}`
                  : ""}{" "}
                · language: {f.language.value === "unknown" ? "not recognised" : `${f.language.value} (guess)`}
              </p>
              {pii && <p className="hint warn small">Looks like personal data: {pii} (counted by patterns; values are not shown here).</p>}
              {f.promptInjectionSignals.length > 0 && (
                <p className="hint warn small">
                  Contains text that looks like instructions to a model: {f.promptInjectionSignals.join(", ")}.
                </p>
              )}
              {f.warnings
                .filter((w) => !w.startsWith("Patterns that look like personal data"))
                .map((w) => (
                  <p key={w} className="hint warn small">
                    {w}
                  </p>
                ))}
              <div className="file-actions">
                <button className="link" onClick={() => setOpen(open === f.filename ? null : f.filename)}>
                  {open === f.filename ? "Hide text" : "Show text"}
                </button>
                <button className="link" onClick={() => props.onAddText(`From ${f.filename}:\n${f.extract}`)}>
                  Add text to the description
                </button>
              </div>
              {open === f.filename && (
                <pre className="file-extract">
                  {f.extract}
                  {f.extractTruncated ? "\n… (cut at 4,000 characters, the description's limit)" : ""}
                </pre>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
