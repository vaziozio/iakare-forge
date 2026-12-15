import { useCallback, useEffect, useState } from "react";
import { api, type GrantRole, type MemberPerson, type MemberRole, type Members } from "../api/client";
import { getMe } from "../auth";

const ROLES: MemberRole["role"][] = ["viewer", "editor", "operator", "admin"];
const ROLE_HINT: Record<MemberRole["role"], string> = {
  viewer: "reads designs, runs and evaluations",
  editor: "edits and runs designs, evaluates",
  operator: "deploys and manages application keys",
  admin: "everything, including secrets and members",
};

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

function who(p: MemberPerson): string {
  return p.name || p.email || p.subject;
}

function when(iso: string | null): string {
  return iso ? new Date(iso).toLocaleString() : "never in the studio";
}

/** Members (ADR-0055): who has which role in this tenant; admins of every project grant and remove roles. */
export function MembersScreen({ onHome }: { onHome: () => void }) {
  const [data, setData] = useState<Members | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [person, setPerson] = useState<{ email: string; userId?: string; label?: string }>({ email: "" });
  const [role, setRole] = useState<MemberRole["role"]>("viewer");
  const [scope, setScope] = useState<string>("");
  const [busy, setBusy] = useState(false);
  const me = getMe();

  const load = useCallback(async () => {
    try {
      setData(await api.members());
      setError(null);
    } catch (err) {
      setError(errorText(err));
    }
  }, []);

  useEffect(() => {
    const t = setTimeout(() => void load(), 0);
    return () => clearTimeout(t);
  }, [load]);

  async function grant(e: React.FormEvent) {
    e.preventDefault();
    const body: GrantRole = { role, projectId: scope || null };
    if (person.userId) body.userId = person.userId;
    else body.email = person.email.trim();
    setBusy(true);
    try {
      const r = await api.grantRole(body);
      const where = scope ? `in ${data?.projects.find((p) => p.id === scope)?.name ?? "the project"}` : "in every project";
      const name = person.label ?? person.email.trim();
      setNotice(r.created ? `${name} is now ${role} ${where}.` : `${name} already was ${role} ${where}.`);
      setPerson({ email: "" });
      setError(null);
      await load();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  async function remove(p: MemberPerson, r: MemberRole) {
    const where = r.projectId ? `in ${r.projectName ?? "a project"}` : "in every project";
    const self = p.userId === me?.user?.id ? " This is you: you may lose access to this screen." : "";
    if (!window.confirm(`Remove ${who(p)}'s role ${r.role} ${where}? Access ends at their next request.${self}`)) return;
    try {
      await api.removeRole(r.id);
      setNotice(`Removed ${r.role} ${where} from ${who(p)}.`);
      setError(null);
      await load();
    } catch (err) {
      setError(errorText(err));
    }
  }

  return (
    <div className="hitl members">
      <header className="hitl-top">
        <button className="link" onClick={onHome}>
          ◆ Iakare Forge
        </button>
        <h2>Members</h2>
        <span className="muted small">Roles are read on every request: a change applies at once. Every change is in the audit log.</span>
      </header>
      <div className="members-body">
        {error && <p className="error">{error}</p>}
        {notice && !error && <p className="notice">{notice}</p>}
        {data?.mode === "local" && (
          <p className="muted">Local mode has one user, admin of everything. Members apply when the API runs with OIDC.</p>
        )}
        {data && data.mode === "oidc" && (
          <>
            <form className="members-grant" onSubmit={(e) => void grant(e)}>
              <h3>Give a role</h3>
              <label>
                Person
                <input
                  type="email"
                  placeholder="email they sign in with"
                  value={person.userId ? (person.label ?? "") : person.email}
                  readOnly={!!person.userId}
                  onChange={(e) => setPerson({ email: e.target.value })}
                  required
                />
              </label>
              {person.userId && (
                <button type="button" className="link small" onClick={() => setPerson({ email: "" })}>
                  clear
                </button>
              )}
              <label>
                Role
                <select value={role} onChange={(e) => setRole(e.target.value as MemberRole["role"])}>
                  {ROLES.map((r) => (
                    <option key={r} value={r}>
                      {r} — {ROLE_HINT[r]}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Where
                <select value={scope} onChange={(e) => setScope(e.target.value)}>
                  <option value="">every project</option>
                  {data.projects.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </label>
              <button className="primary" disabled={busy}>
                Give role
              </button>
              <p className="muted small">
                The person must have signed in once (they see “no role yet”). Nobody is invited by email ahead of time.
              </p>
            </form>

            {data.waiting && data.waiting.length > 0 && (
              <section>
                <h3>Signed in, no role yet</h3>
                <table className="quality-table">
                  <tbody>
                    {data.waiting.map((p) => (
                      <tr key={p.userId}>
                        <td>
                          <strong>{who(p)}</strong>
                          {p.email && p.name && <span className="muted"> · {p.email}</span>}
                        </td>
                        <td className="muted">last sign-in: {when(p.lastSignInAt)}</td>
                        <td className="quality-actions">
                          <button className="link" onClick={() => setPerson({ email: "", userId: p.userId, label: who(p) })}>
                            Give a role
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </section>
            )}

            <section>
              <h3>With a role ({data.items.length})</h3>
              <table className="quality-table">
                <thead>
                  <tr>
                    <th>Person</th>
                    <th>Roles</th>
                    <th>Last sign-in to the studio</th>
                  </tr>
                </thead>
                <tbody>
                  {data.items.map((p) => (
                    <tr key={p.userId}>
                      <td>
                        <strong>{who(p)}</strong>
                        {p.userId === me?.user?.id && <span className="badge">you</span>}
                        {p.email && p.name && <div className="muted small">{p.email}</div>}
                      </td>
                      <td>
                        {p.roles.map((r) => (
                          <span key={r.id} className="member-role" title={`granted by ${r.grantedBy} on ${when(r.grantedAt)}`}>
                            {r.role} {r.projectId ? `in ${r.projectName ?? r.projectId}` : "in every project"}
                            <button className="link" aria-label={`Remove ${r.role} from ${who(p)}`} onClick={() => void remove(p, r)}>
                              ×
                            </button>
                          </span>
                        ))}
                      </td>
                      <td className="muted">{when(p.lastSignInAt)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
          </>
        )}
      </div>
    </div>
  );
}
