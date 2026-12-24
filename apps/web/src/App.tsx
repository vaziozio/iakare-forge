import { ReactFlowProvider } from "@xyflow/react";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, problemDiagnostics, type Candidate, type StackSummary, type WizardInput } from "./api/client";
import type { ProjectStacks } from "./components/Home";
import { AuthGate } from "./components/AuthGate";
import { Canvas } from "./components/Canvas";
import { DiagnosticsPanel } from "./components/DiagnosticsPanel";
import { HitlScreen } from "./components/HitlScreen";
import { MembersScreen } from "./components/MembersScreen";
import { QualityScreen } from "./components/QualityScreen";
import { Home } from "./components/Home";
import { Inspector } from "./components/Inspector";
import { Palette } from "./components/Palette";
import { RunPanel } from "./components/RunPanel";
import { RunsView } from "./components/RunsView";
import { HistoryPanel } from "./components/HistoryPanel";
import { TopBar } from "./components/TopBar";
import { DEMO_INPUT, DEMO_LOCAL_INPUT, Wizard } from "./components/Wizard";
import type { StackSpec } from "./ir/types";
import { isStale, readLink, type View } from "./links";
import { editorStore, useEditor } from "./store";

const LOCAL_KEY = (id: string) => `iakare.draft.${id}`;

interface LocalDraft {
  draftVersion: number;
  doc: StackSpec;
}

function readLocal(id: string): LocalDraft | null {
  try {
    const raw = localStorage.getItem(LOCAL_KEY(id));
    return raw ? (JSON.parse(raw) as LocalDraft) : null;
  } catch {
    return null;
  }
}

function download(name: string, text: string, type: string) {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  URL.revokeObjectURL(url);
}

const dropAddress = () => history.replaceState(null, "", window.location.pathname + window.location.search);

export function App() {
  return (
    <AuthGate>
      <ReactFlowProvider>
        <Studio />
      </ReactFlowProvider>
    </AuthGate>
  );
}

function Studio() {
  const doc = useEditor((s) => s.doc);
  const dirty = useEditor((s) => s.dirty);
  const selection = useEditor((s) => s.selection);
  const [view, setView] = useState<View>({ name: "home" });
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [checksOpen, setChecksOpen] = useState(false);
  const [runOpen, setRunOpen] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false); // ADR-0035: one side panel at a time with Run
  const [runsView, setRunsView] = useState(false); // ADR-0027: the Runs view replaces the canvas
  const [wizardNoteHidden, setWizardNoteHidden] = useState(false);
  const [projectId, setProjectId] = useState<string | null>(null);
  const [stacks, setStacks] = useState<StackSummary[]>([]);
  // Every project's stacks, for the home page (the editor works in one project at a time).
  const [groups, setGroups] = useState<ProjectStacks[]>([]);
  const [stackId, setStackId] = useState<string | null>(null);
  const [draftVersion, setDraftVersion] = useState(0);
  const [latestRevision, setLatestRevision] = useState(0);
  const [busy, setBusy] = useState(false);
  const [validating, setValidating] = useState(false);
  const [toast, setToast] = useState<{ kind: "info" | "error"; text: string } | null>(null);
  const [conflict, setConflict] = useState(false);
  const [bootError, setBootError] = useState<{ title: string; detail: string } | null>(null);
  const validationSeq = useRef(0);

  const notify = (kind: "info" | "error", text: string) => setToast({ kind, text });

  const openStack = useCallback(async (id: string) => {
    const s = await api.stack(id);
    const local = readLocal(id);
    editorStore.getState().load(s.draft);
    if (local && local.draftVersion === s.draftVersion && JSON.stringify(local.doc) !== JSON.stringify(s.draft)) {
      editorStore.getState().load(local.doc);
      editorStore.setState({ dirty: true });
      notify("info", "Restored unsaved local changes for this architecture.");
    } else if (local && local.draftVersion !== s.draftVersion) {
      localStorage.removeItem(LOCAL_KEY(id));
    }
    setStackId(id);
    setDraftVersion(s.draftVersion);
    setLatestRevision(s.latestRevision);
    setConflict(false);
    setSettingsOpen(false);
    setRunOpen(false);
    setHistoryOpen(false);
    setRunsView(false);
    setWizardNoteHidden(false);
    setPaletteOpen(editorStore.getState().doc.nodes.length === 0 && editorStore.getState().doc.subgraphs.length === 0);
    setView({ name: "editor" });
  }, []);

  const refreshStacks = useCallback(async (pid: string) => {
    const list = await api.stacks(pid);
    setStacks(list);
    return list;
  }, []);

  const refreshGroups = useCallback(async () => {
    const projects = await api.projects();
    const lists = await Promise.all(projects.map((p) => api.stacks(p.id)));
    setGroups(projects.map((project, i) => ({ project, stacks: lists[i] ?? [] })));
  }, []);

  // Boot: catalog, default project, most recent stack. Guarded: StrictMode runs effects twice in dev.
  const booted = useRef(false);
  const linksReady = useRef(false); // the address was read: from here on it follows the screen
  useEffect(() => {
    if (booted.current) return;
    booted.current = true;
    (async () => {
      try {
        const [components, templates, projects] = await Promise.all([api.components(), api.templates(), api.projects()]);
        editorStore.getState().setCatalog(components, templates);
        // Deep links for docs and demos: #demo opens the one-click demo, #stack=<id> opens an architecture, in the
        // project it belongs to (any project, not only the first).
        const link = readLink(window.location.hash);
        const linkedStack = link?.name === "stack" ? await api.stack(link.id).catch(() => null) : null;
        let project = projects.find((p) => p.id === linkedStack?.projectId) ?? projects[0];
        if (!project) {
          try {
            project = await api.createProject("Default");
          } catch (err) {
            if (err instanceof ApiError && err.problem.status === 403) {
              // A viewer or operator in a tenant with no project yet (ADR-0056): nothing to show, nothing they may create.
              setBootError({
                title: "No projects here yet",
                detail:
                  "This tenant has no project, and your role cannot create one. Someone with the editor or admin role " +
                  "in every project creates the first one.",
              });
              return;
            }
            // Another tab created it concurrently.
            if (!(err instanceof ApiError && err.problem.status === 409)) throw err;
            project = (await api.projects())[0];
          }
        }
        if (!project) throw new Error("No project available");
        setProjectId(project.id);
        const list = await refreshStacks(project.id);
        await refreshGroups();
        if (linkedStack) {
          if (list.some((x) => x.id === linkedStack.id)) await openStack(linkedStack.id);
        } else if (link && link.name !== "stack") setView(link);
        linksReady.current = true;
      } catch (err) {
        const denied = err instanceof ApiError && (err.problem.status === 401 || err.problem.status === 403);
        setBootError({
          title: denied ? "No access" : "Cannot reach the Iakare Forge API",
          detail: err instanceof Error ? err.message : String(err),
        });
      }
    })();
  }, [refreshStacks, refreshGroups, openStack]);

  // Autosave to localStorage so a refresh never loses the draft.
  useEffect(() => {
    if (!stackId) return;
    if (dirty) localStorage.setItem(LOCAL_KEY(stackId), JSON.stringify({ draftVersion, doc } satisfies LocalDraft));
    else localStorage.removeItem(LOCAL_KEY(stackId));
  }, [doc, dirty, stackId, draftVersion]);

  // Incremental validation (debounced). Server is authoritative; stale responses are ignored.
  useEffect(() => {
    if (!stackId) return;
    const seq = ++validationSeq.current;
    const t = setTimeout(async () => {
      setValidating(true);
      try {
        const { report } = await api.validateDocument(doc);
        if (seq === validationSeq.current) editorStore.getState().setReport(report, []);
      } catch (err) {
        if (seq === validationSeq.current) editorStore.getState().setReport(null, problemDiagnostics(err));
      } finally {
        if (seq === validationSeq.current) setValidating(false);
      }
    }, 400);
    return () => clearTimeout(t);
  }, [doc, stackId]);

  const save = useCallback(async (): Promise<boolean> => {
    if (!stackId) return false;
    if (!editorStore.getState().dirty) return true;
    setBusy(true);
    try {
      const out = await api.saveDraft(stackId, editorStore.getState().doc, draftVersion);
      setDraftVersion(out.draftVersion);
      editorStore.getState().markSaved(out.draft);
      localStorage.removeItem(LOCAL_KEY(stackId));
      if (projectId) void refreshStacks(projectId);
      notify("info", "Draft saved.");
      return true;
    } catch (err) {
      if (err instanceof ApiError && err.problem.status === 412) setConflict(true);
      else if (err instanceof ApiError && err.problem.status === 422) editorStore.getState().setReport(null, problemDiagnostics(err));
      notify("error", err instanceof Error ? err.message : String(err));
      return false;
    } finally {
      setBusy(false);
    }
  }, [stackId, draftVersion, projectId, refreshStacks]);

  const commit = useCallback(
    async (fixedMessage?: string) => {
      if (!stackId || !(await save())) return;
      const message = fixedMessage ?? window.prompt("Revision message (optional)") ?? null;
      setBusy(true);
      try {
        const rev = await api.commitRevision(stackId, message || null);
        setLatestRevision(rev.revision);
        const s = await api.stack(stackId);
        setDraftVersion(s.draftVersion);
        editorStore.getState().markSaved(s.draft);
        notify(
          "info",
          rev.created ? `Revision r${rev.revision} created (${rev.semanticHash.slice(0, 19)}…).` : `No changes since r${rev.revision}.`,
        );
      } catch (err) {
        notify("error", err instanceof Error ? err.message : String(err));
      } finally {
        setBusy(false);
      }
    },
    [stackId, save],
  );

  const validatePersisted = useCallback(async () => {
    if (!stackId || !(await save())) return;
    try {
      const { report } = await api.validateStack(stackId);
      editorStore.getState().setReport(report, []);
      notify("info", `Validation recorded: ${report.status.replaceAll("_", " ")}.`);
    } catch (err) {
      notify("error", err instanceof Error ? err.message : String(err));
    }
  }, [stackId, save]);

  const exportStack = useCallback(
    async (format: "yaml" | "json") => {
      if (!stackId || !(await save())) return;
      try {
        const body = await api.exportStack(stackId, format);
        const text = typeof body === "string" ? body : JSON.stringify(body, null, 2);
        download(
          `${editorStore.getState().doc.metadata.name}.${format}`,
          text,
          format === "json" ? "application/json" : "application/yaml",
        );
      } catch (err) {
        notify("error", err instanceof Error ? err.message : String(err));
      }
    },
    [stackId, save],
  );

  const importFile = useCallback(
    async (file: File) => {
      if (!projectId) return;
      if (file.size > 1_000_000) return notify("error", "File exceeds 1 MB.");
      try {
        const res = await api.importStack(projectId, await file.text());
        await refreshStacks(projectId);
        await openStack(res.stack.id);
        notify("info", res.migrationNotes.length ? `Imported with migration: ${res.migrationNotes.join("; ")}` : "Imported.");
      } catch (err) {
        if (err instanceof ApiError) editorStore.getState().setReport(null, problemDiagnostics(err));
        notify("error", err instanceof Error ? err.message : String(err));
      }
    },
    [projectId, refreshStacks, openStack],
  );

  const newStack = useCallback(async () => {
    if (!projectId) return;
    if (editorStore.getState().dirty && !window.confirm("Discard unsaved changes? (They stay in local autosave.)")) return;
    const name = window.prompt("Architecture name", "untitled");
    if (!name) return;
    try {
      const s = await api.createStack(projectId, name);
      await refreshStacks(projectId);
      await openStack(s.id);
    } catch (err) {
      notify("error", err instanceof Error ? err.message : String(err));
    }
  }, [projectId, refreshStacks, openStack]);

  const useCandidate = useCallback(
    async (input: WizardInput, c: Candidate) => {
      if (!projectId) return;
      const taken = new Set(stacks.map((s) => s.name));
      let name = input.name.trim();
      for (let i = 2; taken.has(name); i++) name = `${input.name.trim()}-${i}`;
      const doc = { ...c.stack, metadata: { ...c.stack.metadata, name } };
      const s = await api.createStack(projectId, name, doc);
      await refreshStacks(projectId);
      await openStack(s.id);
      notify("info", `Created "${name}" from the ${c.title} design.`);
    },
    [projectId, stacks, refreshStacks, openStack],
  );

  // A stack of any project (the HITL screen lists every project's work).
  const openAnyStack = useCallback(
    async (id: string) => {
      const s = await api.stack(id);
      setProjectId(s.projectId);
      await refreshStacks(s.projectId);
      await openStack(id);
    },
    [refreshStacks, openStack],
  );

  const goHome = useCallback(() => {
    if (projectId) void refreshStacks(projectId);
    void refreshGroups();
    setView({ name: "home" });
  }, [projectId, refreshStacks, refreshGroups]);

  // An address opened while the studio is running (a link, a pasted address, Back) works like one opened at start.
  useEffect(() => {
    const onHash = () => {
      const link = readLink(window.location.hash);
      if (!link || !linksReady.current) return;
      if (link.name === "home") goHome();
      else if (link.name !== "stack") setView(link);
      else
        openAnyStack(link.id).catch((err: unknown) => {
          notify("error", `Could not open the linked architecture: ${err instanceof Error ? err.message : String(err)}`);
          dropAddress();
        });
    };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, [goHome, openAnyStack]);

  // Leaving the place an address names drops the address, so the same link works again and a reload stays here.
  useEffect(() => {
    if (linksReady.current && isStale(window.location.hash, view, stackId)) dropAddress();
  }, [view, stackId]);

  // Keyboard shortcuts (inputs keep their own undo).
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (view.name !== "editor") return;
      const mod = e.ctrlKey || e.metaKey;
      if (!mod) return;
      const inField = (e.target as HTMLElement | null)?.closest("input, textarea, select");
      const key = e.key.toLowerCase();
      if (key === "s") {
        e.preventDefault();
        void save();
      } else if (!inField && key === "z") {
        e.preventDefault();
        if (e.shiftKey) editorStore.getState().redo();
        else editorStore.getState().undo();
      } else if (!inField && key === "y") {
        e.preventDefault();
        editorStore.getState().redo();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [save, view.name]);

  if (bootError) {
    return (
      <div className="boot-error">
        <h2>{bootError.title}</h2>
        <p>{bootError.detail}</p>
        <p className="muted">Then reload this page.</p>
      </div>
    );
  }

  if (view.name === "hitl" && projectId) {
    return (
      <div className="app">
        <HitlScreen onHome={goHome} onOpenStack={(id) => void openAnyStack(id)} />
      </div>
    );
  }

  if (view.name === "members") {
    return (
      <div className="app">
        <MembersScreen onHome={goHome} />
      </div>
    );
  }

  if (view.name === "quality" && projectId) {
    return (
      <div className="app">
        <QualityScreen projectId={projectId} onHome={goHome} onOpenStack={(id) => void openAnyStack(id)} />
      </div>
    );
  }

  if (view.name === "home" || !projectId) {
    return (
      <div className="app">
        <Home
          groups={groups}
          onDemo={() => setView({ name: "wizard", demo: "gemini" })}
          onLocalDemo={() => setView({ name: "wizard", demo: "local" })}
          onWizard={() => setView({ name: "wizard", demo: false })}
          onHitl={() => setView({ name: "hitl" })}
          onQuality={() => setView({ name: "quality" })}
          onBlank={() => void newStack()}
          onImport={(f) => void importFile(f)}
          onOpen={(id) => void openAnyStack(id)}
        />
        {toast && (
          <div className={`toast ${toast.kind}`} role="status" onClick={() => setToast(null)}>
            {toast.text}
          </div>
        )}
      </div>
    );
  }

  if (view.name === "wizard") {
    return (
      <div className="app">
        <Wizard
          key={view.demo || "wizard"}
          initial={view.demo === "local" ? DEMO_LOCAL_INPUT : view.demo ? DEMO_INPUT : undefined}
          startAtResults={Boolean(view.demo)}
          onCancel={goHome}
          onUse={useCandidate}
        />
      </div>
    );
  }

  const fromWizard = doc.provenance?.origin === "wizard";
  const inspectorOpen = selection !== null || settingsOpen;
  const columns = `${paletteOpen ? "260px " : ""}1fr${inspectorOpen ? " 340px" : ""}${runOpen || historyOpen ? " 400px" : ""}`;

  return (
    <div className="app">
      <TopBar
        latestRevision={latestRevision}
        onHitl={() => setView({ name: "hitl" })}
        onQuality={() => setView({ name: "quality" })}
        busy={busy}
        paletteOpen={paletteOpen}
        runOpen={runOpen}
        onToggleRun={() => {
          setRunOpen(!runOpen);
          setHistoryOpen(false);
        }}
        historyOpen={historyOpen}
        onToggleHistory={() => {
          setHistoryOpen(!historyOpen);
          setRunOpen(false);
        }}
        runsView={runsView}
        onToggleRunsView={() => setRunsView(!runsView)}
        onHome={goHome}
        onTogglePalette={() => setPaletteOpen(!paletteOpen)}
        onSettings={() => {
          editorStore.getState().select(null);
          setSettingsOpen(true);
        }}
        onSave={() => void save()}
        onCommit={() => void commit()}
        onValidate={() => void validatePersisted()}
        onImport={(f) => void importFile(f)}
        onExport={(f) => void exportStack(f)}
      />
      {conflict && (
        <div className="banner error" role="alert">
          This draft was changed elsewhere. Your local changes are kept in autosave.
          <button onClick={() => stackId && (localStorage.removeItem(LOCAL_KEY(stackId)), void openStack(stackId))}>
            Load server version
          </button>
        </div>
      )}
      {fromWizard && !wizardNoteHidden && (
        <div className="banner info" role="note">
          <span>
            <strong>Generated by the wizard.</strong> Click any box to see and edit its settings. <span className="pill warn">Yellow</span>{" "}
            boxes still need a value you must choose. Model IDs you leave empty run with the provider&apos;s documented default (shown on
            the box) — pick one to pin it. Open <strong>▶ Run</strong> to add your API key and documents and ask questions.
          </span>
          <button className="link" onClick={() => setWizardNoteHidden(true)}>
            Got it
          </button>
        </div>
      )}
      {runsView && stackId && <RunsView stackId={stackId} />}
      <main className="workspace" style={{ gridTemplateColumns: columns, display: runsView && stackId ? "none" : undefined }}>
        {paletteOpen && <Palette />}
        <Canvas key={stackId ?? "none"} />
        {inspectorOpen && (
          <div className="side">
            <button
              className="side-close link"
              aria-label="Close panel"
              onClick={() => {
                editorStore.getState().select(null);
                setSettingsOpen(false);
              }}
            >
              ✕
            </button>
            <Inspector />
          </div>
        )}
        {runOpen && stackId && (
          <div className="side">
            <button className="side-close link" aria-label="Close run panel" onClick={() => setRunOpen(false)}>
              ✕
            </button>
            <RunPanel
              stackId={stackId}
              projectId={projectId}
              latestRevision={latestRevision}
              draftVersion={draftVersion}
              onSaveVersion={() => commit("Saved from the Run panel")}
            />
          </div>
        )}
        {historyOpen && stackId && (
          <div className="side">
            <button className="side-close link" aria-label="Close history" onClick={() => setHistoryOpen(false)}>
              ✕
            </button>
            <HistoryPanel stackId={stackId} latestRevision={latestRevision} draftVersion={draftVersion} unsaved={dirty} />
          </div>
        )}
      </main>
      <DiagnosticsPanel validating={validating} open={checksOpen} onToggle={() => setChecksOpen(!checksOpen)} />
      {toast && (
        <div className={`toast ${toast.kind}`} role="status" onClick={() => setToast(null)}>
          {toast.text}
        </div>
      )}
    </div>
  );
}
