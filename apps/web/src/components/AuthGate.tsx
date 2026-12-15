import { useCallback, useEffect, useState, type ReactNode } from "react";
import { api } from "../api/client";
import {
  canManageMembers,
  displayName,
  rememberedTenant,
  rememberTenant,
  roleLine,
  setMe,
  SESSION_ENDED,
  signInProblem,
  signInUrl,
  tenantName,
  type Me,
} from "../auth";
import { editorStore } from "../store";

/** ADR-0054: in OIDC mode the studio is shown only to a signed-in person with a role; local mode passes through. */
export function AuthGate({ children }: { children: ReactNode }) {
  const [me, setState] = useState<Me | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [problem] = useState(() => signInProblem(window.location.hash));

  const load = useCallback(() => {
    api
      .me()
      .then(async (first) => {
        // ADR-0056: a person in several tenants comes back to the one they chose last.
        const chosen = rememberedTenant(first);
        return chosen ? await api.me(chosen) : first;
      })
      .then(
        (m) => {
          setMe(m);
          setState(m);
          setError(null);
        },
        (e: unknown) => setError(e instanceof Error ? e.message : String(e)),
      );
  }, []);

  useEffect(() => {
    if (problem) history.replaceState(null, "", window.location.pathname);
    const t = setTimeout(load, 0);
    const ended = () => {
      setState((m) => {
        const next = m ? { ...m, signedIn: false, sessionEnded: true } : m;
        setMe(next);
        return next;
      });
    };
    window.addEventListener(SESSION_ENDED, ended);
    return () => {
      clearTimeout(t);
      window.removeEventListener(SESSION_ENDED, ended);
    };
  }, [load, problem]);

  if (error) {
    return (
      <div className="signin">
        <h1>Iakare Forge</h1>
        <p className="error">{error}</p>
        <button onClick={load}>Try again</button>
      </div>
    );
  }
  if (me === null) return <div className="signin muted">Loading…</div>;
  if (me.mode === "local") return <>{children}</>;

  if (!me.signedIn) {
    const next = window.location.pathname + window.location.hash;
    return (
      <div className="signin">
        <h1>Iakare Forge</h1>
        {me.sessionEnded && <p>Your session ended. Sign in again to continue; drafts are kept in this browser.</p>}
        {problem && <p className="error">{problem}</p>}
        {me.signIn ? (
          <a className="button primary" href={signInUrl(next)}>
            Sign in
          </a>
        ) : (
          <p className="muted">This installation has no browser sign-in configured. Ask your administrator (IAKARE_OIDC_CLIENT_ID).</p>
        )}
      </div>
    );
  }

  if (!me.roles?.length) {
    return (
      <div className="signin">
        <h1>Iakare Forge</h1>
        <p>
          Signed in as <strong>{displayName(me)}</strong>, with no role yet. An administrator grants one; then reload this page.
        </p>
        <SignOut />
      </div>
    );
  }

  return (
    <div className="account-shell">
      <div className="account-bar small" role="status">
        <span>
          Signed in as <strong>{displayName(me)}</strong>
          {me.user?.email && me.user.name ? <span className="muted"> · {me.user.email}</span> : null}
        </span>
        <span className="muted">{roleLine(me)}</span>
        {(me.tenants?.length ?? 0) > 1 && <TenantSwitch me={me} />}
        {canManageMembers(me) && (
          <a className="link" href="#members">
            Members
          </a>
        )}
        <SignOut />
      </div>
      <div className="account-body">{children}</div>
    </div>
  );
}

/** ADR-0056: switch tenant. The studio reloads at home: projects, designs and runs all belong to one tenant. */
function TenantSwitch({ me }: { me: Me }) {
  const change = (tenant: string) => {
    if (tenant === me.tenant) return;
    if (editorStore.getState().dirty && !window.confirm("Switch tenant? Unsaved changes stay in this browser's autosave.")) return;
    rememberTenant(me, tenant);
    window.location.assign(window.location.pathname);
  };
  return (
    <label className="tenant-switch muted">
      tenant
      <select value={me.tenant ?? ""} onChange={(e) => change(e.target.value)} aria-label="Tenant">
        {(me.tenants ?? []).map((t) => (
          <option key={t} value={t}>
            {tenantName(me, t)}
          </option>
        ))}
      </select>
    </label>
  );
}

function SignOut() {
  const [busy, setBusy] = useState(false);
  const out = async () => {
    setBusy(true);
    try {
      const { redirect } = await api.logout();
      setMe(null);
      window.location.assign(redirect);
    } catch {
      setBusy(false);
    }
  };
  return (
    <button className="link small" disabled={busy} onClick={() => void out()}>
      Sign out
    </button>
  );
}
