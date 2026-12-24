import { defaultPrincipal, getMe, principalStorageKey } from "../auth";
import { DeployPanel } from "./DeployPanel";
import { EvalPanel } from "./EvalPanel";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  api,
  ApiError,
  type Citation,
  type EvaluationStatus,
  type GuardrailRecord,
  type InvokeOptions,
  type InvokeResult,
  type KnowledgeDoc,
  type Reason,
  type RunScore,
  type RunVote,
  type RuntimeStatus,
  type Span,
  type ToolCallRecord,
} from "../api/client";
import { editorStore } from "../store";
import { parsePairs } from "./SchemaForm";
import { answerSegments, guardrailLine } from "./answerText";
import { SELF_JUDGED_NOTE, costText, judgeText, scoreText } from "./evalFormat";
import { VoteButtons } from "./VoteButtons";

interface Props {
  stackId: string;
  /** The open project: its release policy gates releases (ADR-0046). */
  projectId: string | null;
  latestRevision: number;
  /** Changes on every saved draft: the panel reads the status again ("Save as vN" appears without reopening). */
  draftVersion?: number;
  onSaveVersion: () => Promise<void>;
}

function errorText(err: unknown): { text: string; reasons: Reason[] } {
  if (err instanceof ApiError) {
    const { providerCode, providerMessage } = err.problem;
    const said = [providerCode, providerMessage].filter(Boolean).join(": ");
    return { text: said ? `${err.message} · provider says: ${said}` : err.message, reasons: err.problem.reasons ?? [] };
  }
  return { text: err instanceof Error ? err.message : String(err), reasons: [] };
}

/** Run a saved version: credentials, knowledge base and questions with cited answers (M2). */
export function RunPanel({ stackId, projectId, latestRevision, draftVersion, onSaveVersion }: Props) {
  const [status, setStatus] = useState<RuntimeStatus | null>(null);
  const [statusError, setStatusError] = useState<string | null>(null);
  const [principal, setPrincipal] = useState(() => localStorage.getItem(principalStorageKey()) ?? defaultPrincipal());
  const [docs, setDocs] = useState<KnowledgeDoc[]>([]);
  const [hidden, setHidden] = useState(0);
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    try {
      const s = await api.runtimeStatus(stackId);
      setStatus(s);
      setStatusError(null);
      if (s.ingestion.runnable) {
        const k = await api.knowledge(stackId, principal);
        setDocs(k.items);
        setHidden(k.hiddenByAcl);
      } else {
        setDocs([]);
      }
    } catch (err) {
      setStatusError(errorText(err).text);
    }
  }, [stackId, principal]);

  useEffect(() => {
    const t = setTimeout(() => void refresh(), 0); // async fetch; state is set when the response arrives
    return () => clearTimeout(t);
  }, [refresh, latestRevision, draftVersion]);

  // Poll while documents are being ingested or the knowledge base is being reindexed.
  const pending = docs.some((d) => d.status === "queued" || d.status === "processing") || !!status?.knowledge?.reindexing;
  useEffect(() => {
    if (!pending) return;
    const t = setInterval(() => void refresh(), 2000);
    return () => clearInterval(t);
  }, [pending, refresh]);

  useEffect(() => localStorage.setItem(principalStorageKey(), principal), [principal]);

  const saveVersion = async () => {
    setBusy(true);
    try {
      await onSaveVersion();
      await refresh();
    } finally {
      setBusy(false);
    }
  };

  if (statusError) {
    return (
      <div className="inspector run">
        <h3>Run</h3>
        <p className="error">{statusError}</p>
        <button onClick={() => void refresh()}>Retry</button>
      </div>
    );
  }
  if (!status) return <div className="inspector run muted">Checking what can run…</div>;

  const missingKeys = status.credentials.filter((c) => !c.set);
  const canAsk = status.serving.runnable && missingKeys.length === 0 && status.secretBackend.configured;

  return (
    <div className="inspector run">
      <h3>
        Run <span className="muted small">{status.revision ? `version v${status.revision}` : "no saved version"}</span>
        {status.release && <span className="badge release">released: v{status.release.revision}</span>}
      </h3>
      <p className="muted small">
        Runs a saved, immutable version of this design with real providers. Drafts never execute. Component status is{" "}
        <span className="badge experimental">experimental</span> until verified against a live provider.
      </p>

      {(status.revision === null || status.draftAhead) && (
        <div className="run-callout">
          {status.revision === null
            ? "Save a version of this design to run it."
            : "The design has changes that are not in the saved version."}
          <button className="primary" disabled={busy} onClick={() => void saveVersion()}>
            Save as v{(status.revision ?? 0) + 1}
          </button>
        </div>
      )}

      {status.credentials.length > 0 && (
        <>
          <h4>Credentials</h4>
          <p className="muted small">Paste your provider API key here. It is encrypted at rest and never shown again.</p>
          {status.credentials.map((c) => (
            <CredentialRow key={c.ref} cref={c.ref} set={c.set} disabled={!status.secretBackend.configured} onChange={refresh} />
          ))}
        </>
      )}

      <h4>Readiness</h4>
      {status.serving.runnable ? (
        <p className="ok-line">✓ The request path can run{status.serving.model ? ` with model ${status.serving.model}` : ""}.</p>
      ) : (
        <ReasonList reasons={status.serving.reasons} />
      )}
      {status.defaults.map((d) => (
        <p key={`${d.node}:${d.key}`} className="warn-line" role="status">
          No model chosen for <code>{d.node}</code>: the default <code>{String(d.value)}</code> will be used.{" "}
          <button className="link" onClick={() => editorStore.getState().select({ kind: "item", id: d.node })}>
            Pick a model
          </button>{" "}
          to pin it.
        </p>
      ))}
      {!status.secretBackend.configured && status.credentials.length > 0 && (
        <p className="warn-line">
          Credentials cannot be stored: the API has no master key. Set <code>IAKARE_SECRETS_MASTER_KEY</code> (see .env.example) and restart
          the API.
        </p>
      )}
      {status.vectorStore && !status.vectorStore.reachable && (
        <p className="warn-line">
          Qdrant is not reachable (probe failed). Start it: docker compose … up -d qdrant (docs/getting-started.md).
        </p>
      )}

      {status.ingestion.present && (
        <Knowledge stackId={stackId} status={status} docs={docs} hidden={hidden} principal={principal} onChange={refresh} />
      )}

      <h4>Ask</h4>
      <div className="field">
        <label htmlFor="run-principal">Ask as (principal for document access)</label>
        <input id="run-principal" value={principal} onChange={(e) => setPrincipal(e.target.value.trim() || defaultPrincipal())} />
        <span className="muted small">
          {getMe()?.mode === "oidc"
            ? principal === defaultPrincipal()
              ? "You. Another person's id runs the request as them (editors only); it is recorded in the audit log."
              : "Asking as someone else: recorded on the run and in the audit log."
            : "Not a login: local mode trusts this value. It filters which documents can be retrieved."}
        </span>
      </div>
      {status.serving.runnable && status.serving.evaluation && <EvaluationLine evaluation={status.serving.evaluation} />}
      <Ask
        stackId={stackId}
        principal={principal}
        enabled={canAsk}
        notExecuted={status.serving.notExecuted}
        revision={status.revision}
        evaluation={status.serving.evaluation ?? null}
        onRun={refresh}
      />
      {canAsk && status.revision !== null && (
        <EvalPanel
          stackId={stackId}
          principal={principal}
          toolkits={status.serving.toolkits ?? []}
          evaluation={status.serving.evaluation ?? null}
        />
      )}
      {canAsk && status.revision !== null && (
        <DeployPanel stackId={stackId} projectId={projectId} latestRevision={status.revision} onChange={() => void refresh()} />
      )}
    </div>
  );
}

function ReasonList({ reasons }: { reasons: Reason[] }) {
  if (!reasons.length) return null;
  return (
    <ul className="reasons">
      {reasons.map((r, i) => (
        <li key={i}>
          {r.node ? (
            <button className="link" onClick={() => editorStore.getState().select({ kind: "item", id: r.node })}>
              {r.node}
            </button>
          ) : null}{" "}
          {r.reason.replace(`'${r.node}': `, "")}
        </li>
      ))}
    </ul>
  );
}

function CredentialRow({
  cref,
  set,
  disabled,
  onChange,
}: {
  cref: string;
  set: boolean;
  disabled: boolean;
  onChange: () => Promise<void>;
}) {
  const [value, setValue] = useState("");
  const [replacing, setReplacing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const editing = !set || replacing;

  const save = async () => {
    try {
      await api.putSecret(cref, value);
      setValue(""); // never kept in state after it is sent
      setError(null);
      setReplacing(false);
      await onChange();
    } catch (err) {
      setError(errorText(err).text);
    }
  };

  return (
    <div className="cred">
      <div className="cred-head">
        <code>{cref}</code>
        {set ? <span className="badge implemented">stored</span> : <span className="badge unknown">missing</span>}
        {set && !editing && (
          <button className="link small" onClick={() => setReplacing(true)}>
            replace
          </button>
        )}
      </div>
      {editing && (
        <form
          className="cred-form"
          onSubmit={(e) => {
            e.preventDefault();
            if (value) void save();
          }}
        >
          <input
            type="password"
            autoComplete="off"
            spellCheck={false}
            placeholder="Paste API key (write-only)"
            value={value}
            disabled={disabled}
            onChange={(e) => setValue(e.target.value)}
            aria-label={`Value for ${cref}`}
          />
          <button type="submit" disabled={disabled || !value}>
            Store
          </button>
        </form>
      )}
      <span className="muted small">Encrypted at rest; the value is never shown or exported.</span>
      {error && <span className="error">{error}</span>}
    </div>
  );
}

function Knowledge(props: {
  stackId: string;
  status: RuntimeStatus;
  docs: KnowledgeDoc[];
  hidden: number;
  principal: string;
  onChange: () => Promise<void>;
}) {
  const { stackId, status, docs, hidden, principal, onChange } = props;
  const [visibility, setVisibility] = useState<"everyone" | "private">("everyone");
  const [error, setError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const kb = status.knowledge;

  const run = async (fn: () => Promise<unknown>) => {
    try {
      setError(null);
      await fn();
      await onChange();
    } catch (err) {
      setError(errorText(err).text);
    }
  };

  const upload = async (files: FileList) => {
    setUploading(true);
    for (const f of Array.from(files)) await run(() => api.uploadDocument(stackId, f, principal, visibility));
    setUploading(false);
  };

  return (
    <>
      <h4>Knowledge base</h4>
      {!status.ingestion.runnable ? (
        <ReasonList reasons={status.ingestion.reasons} />
      ) : (
        <>
          <p className="muted small">
            PDF (with a text layer) or plain text. Files are parsed, chunked, embedded with the embedding model of the saved version and
            stored in Qdrant with an access list.
          </p>
          <div className="upload-row">
            <select value={visibility} onChange={(e) => setVisibility(e.target.value as "everyone" | "private")} aria-label="Visibility">
              <option value="everyone">Visible to everyone</option>
              <option value="private">Only {principal}</option>
            </select>
            <button disabled={uploading || !status.revision} onClick={() => fileRef.current?.click()}>
              {uploading ? "Uploading…" : "Add documents…"}
            </button>
            <input
              ref={fileRef}
              type="file"
              hidden
              multiple
              accept=".pdf,.txt,.md,application/pdf,text/plain"
              onChange={(e) => {
                if (e.target.files?.length) void upload(e.target.files);
                e.target.value = "";
              }}
            />
          </div>
          {docs.length === 0 && (
            <p className="muted small">No documents yet{hidden ? ` you can see (${hidden} private to others)` : ""}.</p>
          )}
          <ul className="docs">
            {docs.map((d) => (
              <li key={d.id}>
                <div className="doc-head">
                  <strong title={d.filename}>{d.filename}</strong>
                  <span className={`badge doc-${d.status}`}>{d.status}</span>
                </div>
                <div className="muted small">
                  {d.pages != null && `${d.pages} page${d.pages === 1 ? "" : "s"} · `}
                  {d.status === "indexed" && `${d.chunks} chunks · `}
                  {d.visibility === "everyone" ? "everyone" : `only ${d.owner}`}
                  {d.owner === principal && (
                    <>
                      {" · "}
                      <button
                        className="link small"
                        onClick={() =>
                          void run(() => api.setVisibility(stackId, d.id, d.visibility === "everyone" ? "private" : "everyone", principal))
                        }
                      >
                        make {d.visibility === "everyone" ? "private" : "visible to everyone"}
                      </button>
                    </>
                  )}
                  {" · "}
                  <button
                    className="link small danger-link"
                    onClick={() =>
                      window.confirm(`Remove ${d.filename} from the knowledge base?`) &&
                      void run(() => api.deleteDocument(stackId, d.id, principal))
                    }
                  >
                    remove
                  </button>
                </div>
                {d.warning && <p className="warn-line small">{d.warning}</p>}
                {d.error && (
                  <span className="error small">
                    {d.error}{" "}
                    {d.status === "failed" && (
                      <button className="link small" onClick={() => void run(() => api.retryDocument(stackId, d.id, principal))}>
                        retry
                      </button>
                    )}
                  </span>
                )}
              </li>
            ))}
          </ul>
          {hidden > 0 && docs.length > 0 && <p className="muted small">{hidden} document(s) private to other principals are hidden.</p>}
          {kb && (
            <p className="muted small">
              Index {kb.activeVersion ? `v${kb.activeVersion} · ${kb.chunks} chunks · ${kb.fingerprint}` : "not built yet"}{" "}
              {kb.reindexing ? (
                <span>· reindexing…</span>
              ) : (
                kb.activeVersion && (
                  <button
                    className="link small"
                    title="Parse, chunk and embed every document again with the latest saved version, then switch atomically"
                    onClick={() => void run(() => api.reindex(stackId))}
                  >
                    reindex
                  </button>
                )
              )}
            </p>
          )}
          {kb && kb.staleDocuments > 0 && !kb.reindexing && (
            <p className="warn-line small" data-testid="stale-documents">
              {kb.staleDocuments} document(s) were parsed or chunked with an earlier version of the design. Reindex to apply the latest one.
            </p>
          )}
        </>
      )}
      {error && <span className="error">{error}</span>}
    </>
  );
}

function Ask({
  stackId,
  principal,
  enabled,
  notExecuted,
  evaluation,
  revision,
  onRun,
}: {
  revision: number | null;
  stackId: string;
  principal: string;
  enabled: boolean;
  notExecuted: Reason[];
  evaluation: EvaluationStatus | null;
  onRun: () => Promise<void>;
}) {
  const [question, setQuestion] = useState("");
  const [result, setResult] = useState<InvokeResult | null>(null);
  const [error, setError] = useState<{ text: string; reasons: Reason[] } | null>(null);
  const [failedSpans, setFailedSpans] = useState<Span[] | null>(null);
  const [running, setRunning] = useState(false);
  const [open, setOpen] = useState<Citation | null>(null);
  const [partial, setPartial] = useState("");
  const [liveTools, setLiveTools] = useState<ToolCallRecord[]>([]);
  // One conversation at a time: the server creates its id on the first question; memory and pending actions follow it.
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [history, setHistory] = useState<{ q: string; a: string }[]>([]);
  const [valuesText, setValuesText] = useState("");

  const sessionValues = (): Record<string, string> | undefined => parsePairs(valuesText);

  const ask = async (text: string = question, decision?: InvokeOptions["decision"]) => {
    setRunning(true);
    setError(null);
    setFailedSpans(null);
    setOpen(null);
    setResult(null);
    setPartial("");
    setLiveTools([]);
    try {
      // Streamed: tool calls and text appear as they happen; citations and the trace arrive with the final result.
      const out = await api.invokeStream(
        stackId,
        text,
        principal,
        (t) => setPartial((p) => p + t),
        // The test bench names the latest saved version: requests without one go to the release (ADR-0028).
        { revision: revision ?? undefined, sessionId: sessionId ?? undefined, sessionValues: sessionValues(), decision },
        (call) => setLiveTools((calls) => [...calls, call]),
      );
      setResult(out);
      setSessionId(out.sessionId);
      setHistory((h) => [...h, { q: text, a: out.answer }]);
      setQuestion("");
      setPartial("");
      setLiveTools([]);
      void onRun();
    } catch (err) {
      setResult(null);
      setError(errorText(err));
      // The failed run's steps (names, timings, sanitized provider error), so a failure can be diagnosed here.
      const runId = err instanceof ApiError ? err.problem.runId : undefined;
      if (runId)
        void api.getRun(stackId, runId).then(
          (r) => setFailedSpans(r.spans),
          () => undefined,
        );
    } finally {
      setRunning(false);
    }
  };

  const newConversation = async (forget: boolean) => {
    if (forget && sessionId) {
      try {
        await api.deleteSession(stackId, sessionId);
      } catch (err) {
        setError(errorText(err));
        return;
      }
    }
    setSessionId(null);
    setHistory([]);
    setResult(null);
  };

  const pending = result?.pendingAction ?? null;

  return (
    <div className="ask">
      <details className="conversation">
        <summary className="muted small">
          Conversation {sessionId ? `· ${history.length} message${history.length === 1 ? "" : "s"}` : "· new"}
        </summary>
        <label className="field">
          <span className="small">
            Session values, one <code>key=value</code> per line (what a channel would know, e.g. <code>customer_phone=…</code>). Tools
            receive them through the toolkit's boundArguments; the model never sees them.
          </span>
          <textarea rows={2} value={valuesText} onChange={(e) => setValuesText(e.target.value)} spellCheck={false} />
        </label>
        <div className="row">
          <button type="button" disabled={running || !sessionId} onClick={() => void newConversation(false)}>
            New conversation
          </button>
          <button
            type="button"
            disabled={running || !sessionId}
            title="Delete its memory, session values and actions on the server"
            onClick={() => void newConversation(true)}
          >
            Delete this conversation
          </button>
        </div>
      </details>
      {history.length > 1 && (
        <ol className="history">
          {history.slice(0, -1).map((m, i) => (
            <li key={i}>
              <p className="q">{m.q}</p>
              <p className="a">
                <AnswerText text={m.a} citations={[]} onOpen={() => undefined} />
              </p>
            </li>
          ))}
        </ol>
      )}
      {error && (
        <div className="error">
          {error.text}
          <ReasonList reasons={error.reasons} />
          {failedSpans && <Trace spans={failedSpans} open />}
        </div>
      )}
      {running && (partial || liveTools.length > 0) && (
        <div className="answer" aria-live="polite">
          <ToolCalls calls={liveTools} />
          {partial && <p className="answer-text streaming">{partial}</p>}
        </div>
      )}
      {result && (
        <div className="answer">
          {history.length > 0 && <p className="q">{history.at(-1)?.q}</p>}
          {result.action && <ActionLine outcome={result.action} />}
          {result.noEvidence && <p className="warn-line">No supporting passage was found in the documents this principal can read.</p>}
          <ToolCalls calls={result.toolCalls ?? []} />
          <GuardrailNotes records={result.guardrails ?? []} />
          {result.stopReason === "max_steps" && (
            <p className="warn-line">The agent stopped at its step or tool-call limit before finishing (see the agent's maxSteps).</p>
          )}
          <p className="answer-text">
            <AnswerText text={result.answer} citations={result.citations} onOpen={setOpen} />
          </p>
          {pending && (
            <div className="pending-action" role="group" aria-label="Action waiting for confirmation">
              <p>
                <strong>Waiting for your confirmation:</strong> <code>{pending.tool}</code>
              </p>
              <dl>
                {Object.entries(pending.arguments).map(([k, v]) => (
                  <div key={k}>
                    <dt>{k}</dt>
                    <dd>{typeof v === "string" ? v : JSON.stringify(v)}</dd>
                  </div>
                ))}
              </dl>
              <p className="muted small">
                Nothing has run yet. It runs once, exactly as shown, only if you confirm before{" "}
                {new Date(pending.expiresAt).toLocaleTimeString()}. Replying "yes" or "no" works too.
              </p>
              <div className="row">
                <button
                  className="primary"
                  disabled={running}
                  onClick={() => void ask("Yes, confirm.", { actionId: pending.id, approve: true })}
                >
                  Confirm
                </button>
                <button disabled={running} onClick={() => void ask("No, don't do it.", { actionId: pending.id, approve: false })}>
                  Decline
                </button>
              </div>
            </div>
          )}
          {open && (
            <blockquote className="source">
              <div className="muted small">
                [{open.n}] {open.filename}, page {open.page} · similarity {open.score}
              </div>
              {open.text}
            </blockquote>
          )}
          {result.citations.length > 0 && (
            <div className="chips">
              {result.citations.map((c) => (
                <button key={c.n} className="chip" onClick={() => setOpen(open?.n === c.n ? null : c)}>
                  [{c.n}] {c.filename} p.{c.page}
                </button>
              ))}
            </div>
          )}
          {result.invalidCitations.length > 0 && (
            <p className="warn-line small">
              The model cited sources that were not provided: {result.invalidCitations.map((n) => `[${n}]`).join(" ")}
            </p>
          )}
          <p className="muted small">
            v{result.revision} · {result.model} · {Math.round(result.latencyMs)} ms
            {result.usage.inputTokens != null &&
              ` · ${result.usage.inputTokens} in / ${result.usage.outputTokens ?? "?"} out tokens (provider-reported)`}
            {result.cost && ` · ${costText(result.cost)}`}
          </p>
          <RunVoting key={`vote-${result.runId}`} stackId={stackId} runId={result.runId} principal={result.principal} />
          <Trace spans={result.spans} />
          {evaluation?.online && <Scores key={result.runId} stackId={stackId} runId={result.runId} rate={evaluation.sampleRate} />}
          {notExecuted.length > 0 && (
            <details>
              <summary className="muted small">Not executed on this request ({notExecuted.length})</summary>
              <ul className="spans">
                {notExecuted.map((n) => (
                  <li key={n.node}>
                    <code>{n.node}</code> <span className="muted">{n.reason}</span>
                  </li>
                ))}
              </ul>
            </details>
          )}
        </div>
      )}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (question.trim()) void ask();
        }}
      >
        <textarea
          rows={3}
          maxLength={4000}
          placeholder={enabled ? "Ask a question…" : "Complete the readiness steps above to ask a question."}
          value={question}
          disabled={!enabled}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && (e.ctrlKey || e.metaKey) && question.trim()) void ask();
          }}
        />
        <button type="submit" className="primary" disabled={!enabled || running || !question.trim()}>
          {running ? "Running…" : "Ask"}
        </button>
      </form>
    </div>
  );
}

const TOOL_STATUS: Record<ToolCallRecord["status"], string> = {
  ok: "✓",
  blocked: "⛔ refused",
  error: "✗ error",
  timeout: "⏱ timed out",
  pending: "⏸ proposed, waiting for confirmation",
};

const ACTION_TEXT: Record<NonNullable<InvokeResult["action"]>["status"], string> = {
  executed: "Confirmed and executed",
  failed: "Confirmed, but it did not run",
  rejected: "Declined: nothing was done",
  refused: "Nothing was done",
};

function ActionLine({ outcome }: { outcome: NonNullable<InvokeResult["action"]> }) {
  const good = outcome.status === "executed" || outcome.status === "rejected";
  return (
    <p className={good ? "notice-line" : "warn-line"}>
      {ACTION_TEXT[outcome.status]}
      {outcome.tool && (
        <>
          {" "}
          · <code>{outcome.tool}</code>
        </>
      )}
      {outcome.reason && ` — ${outcome.reason}`}
    </p>
  );
}

const GUARD_TEXT: Record<GuardrailRecord["outcome"], string> = {
  allowed: "",
  flagged: "The input check found prompt-injection signals; the request continued (flag mode)",
  blocked: "The input check blocked this request",
  redacted: "The output check redacted personal data",
  withheld: "The output check withheld the answer: no valid citation and no successful tool call",
};

/** Guardrail decisions of a run: outcome, signal names and redaction counts (never the checked text). */
function GuardrailNotes({ records }: { records: GuardrailRecord[] }) {
  const shown = records.filter((r) => r.outcome !== "allowed");
  if (shown.length === 0) return null;
  return (
    <>
      {shown.map((r) => {
        const details = r.signals?.length
          ? r.signals.join(", ").replaceAll("_", " ")
          : Object.entries(r.redactions ?? {})
              .map(([kind, n]) => `${n} ${kind.replaceAll("_", " ")}`)
              .join(", ") || r.reason;
        return (
          <p key={r.node + r.check} className="warn-line small">
            {GUARD_TEXT[r.outcome]}
            {details ? ` (${details})` : ""}. <span className="muted">{r.node}</span>
          </p>
        );
      })}
    </>
  );
}

/** Tool calls of a run: name and outcome only (arguments and results are never shown or stored). */
function ToolCalls({ calls }: { calls: ToolCallRecord[] }) {
  if (!calls.length) return null;
  return (
    <ul className="tool-calls" aria-label="Tool calls">
      {calls.map((c, i) => (
        <li key={i} className={`tool-call ${c.status}`}>
          <span className="tool-status">{c.confirmed ? "✓ confirmed by the user" : TOOL_STATUS[c.status]}</span> <code>{c.tool}</code>
          {c.status === "ok" || c.status === "error" ? <span className="muted small"> {Math.round(c.durationMs)} ms</span> : null}
          {c.reason && c.status !== "ok" && <span className="muted small"> — {c.reason}</span>}
        </li>
      ))}
    </ul>
  );
}

/** What the design's evaluator does with real runs (ADR-0021). */
function EvaluationLine({ evaluation }: { evaluation: EvaluationStatus }) {
  const notMeasured = Object.keys(evaluation.notMeasured);
  return (
    <p className="muted small">
      {evaluation.online ? (
        <>
          Quality checks: {Math.round(evaluation.sampleRate * 100)}% of runs are scored after the answer ({evaluation.judged.join(", ")}) by{" "}
          {evaluation.judge ? judgeText(evaluation.judge) : ""}. Scores are signals from a model, not truth.
          {evaluation.judge?.selfJudged && <span className="self-judged"> {SELF_JUDGED_NOTE}</span>}
        </>
      ) : (
        <>Online quality checks are off: {evaluation.offReason}.</>
      )}
      {notMeasured.length > 0 && <> Not measured: {notMeasured.join(", ")}.</>}
    </p>
  );
}

/** ADR-0062: the vote of whoever asked, sent as the same principal as the request. */
function RunVoting({ stackId, runId, principal }: { stackId: string; runId: string; principal: string }) {
  const [mine, setMine] = useState<RunVote | null>(null);
  return <VoteButtons mine={mine} onVote={(vote, reason) => api.voteOnRun(stackId, runId, principal, vote, reason).then(setMine)} />;
}

/** The judged scores of one run: written after the answer, so polled for a short while. */
function Scores({ stackId, runId, rate }: { stackId: string; runId: string; rate: number }) {
  const [scores, setScores] = useState<RunScore[] | null>(null);
  useEffect(() => {
    let stop = false;
    let tries = 0;
    const poll = async () => {
      try {
        const run = await api.getRun(stackId, runId);
        if (stop) return;
        setScores(run.scores);
        if (run.scores.some((s) => s.status === "queued") && ++tries < 40) setTimeout(() => void poll(), 1500);
      } catch {
        // the answer is shown either way; scores are optional
      }
    };
    void poll();
    return () => {
      stop = true;
    };
  }, [stackId, runId]);
  if (scores === null) return null;
  if (scores.length === 0)
    return <p className="muted small">Quality: this run was not in the sample ({Math.round(rate * 100)}% of runs are scored).</p>;
  return (
    <ul className="spans">
      {scores.map((s) => (
        <li key={`${s.source}-${s.metric}`} className={s.status === "failed" ? "error" : undefined}>
          {scoreText(s)}{" "}
          <span className="muted small">
            · {judgeText({ component: s.judgeComponent, model: s.judgeModel, selfJudged: s.selfJudged })} · {s.promptVersion}
          </span>
        </li>
      ))}
    </ul>
  );
}

function Trace({ spans, open = false }: { spans: Span[]; open?: boolean }) {
  return (
    <details open={open}>
      <summary className="muted small">Trace ({spans.length} steps)</summary>
      <ul className="spans">
        {spans.map((s, i) => (
          <li key={i}>
            <code>{s.name}</code> {s.node && <span className="muted">{s.node}</span>} <span>{s.duration_ms} ms</span>{" "}
            {s.status !== "ok" && (
              <span className="error">
                {s.status}
                {typeof s.attributes.providerStatus === "number" && ` · HTTP ${s.attributes.providerStatus}`}
                {typeof s.attributes.providerCode === "string" && ` · ${s.attributes.providerCode}`}
              </span>
            )}
            {typeof s.attributes.retried === "string" && <span className="muted"> · retried after {s.attributes.retried}</span>}
            {typeof s.attributes.providerMessage === "string" && <div className="muted small">{s.attributes.providerMessage}</div>}
            {guardrailLine(s) && <div className="guard-line small">{guardrailLine(s)}</div>}
          </li>
        ))}
      </ul>
    </details>
  );
}

function AnswerText({ text, citations, onOpen }: { text: string; citations: Citation[]; onOpen: (c: Citation) => void }) {
  const byN = new Map(citations.map((c) => [c.n, c]));
  return (
    <>
      {answerSegments(text).map((s, i) => {
        if (s.kind === "bold") return <strong key={i}>{s.value}</strong>;
        if (s.kind === "code") return <code key={i}>{s.value}</code>;
        const c = s.kind === "cite" ? byN.get(s.n) : undefined;
        return c ? (
          <button key={i} className="cite" title={`${c.filename}, page ${c.page}`} onClick={() => onOpen(c)}>
            {s.value}
          </button>
        ) : (
          <span key={i}>{s.value}</span>
        );
      })}
    </>
  );
}
