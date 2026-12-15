import { useCallback, useEffect, useState } from "react";
import { api, ApiError, type AppKey } from "../api/client";
import { endUserLine, parseExpiry, usageLine } from "./appKeysFormat";
import { when } from "./qualityFormat";

/** Keys an application outside the studio uses to call this app on /runtime/v1 (ADR-0051). Operators and admins. */
export function AppKeys({ stackId }: { stackId: string }) {
  const [keys, setKeys] = useState<AppKey[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [assertPrincipal, setAssertPrincipal] = useState(false);
  const [expiry, setExpiry] = useState("");
  const [rate, setRate] = useState("60");
  const [shown, setShown] = useState<{ name: string; key: string } | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    api.appKeys(stackId).then(
      (r) => {
        setKeys(r.items);
        setError(null);
      },
      (e: unknown) =>
        setError(e instanceof ApiError && e.problem.status === 403 ? "Only operators and admins manage application keys." : String(e)),
    );
  }, [stackId]);
  useEffect(() => {
    const t = setTimeout(load, 0);
    return () => clearTimeout(t);
  }, [load]);

  const create = async () => {
    const days = parseExpiry(expiry);
    const perMinute = Number(rate);
    if (!name.trim() || days === "invalid" || !Number.isInteger(perMinute) || perMinute < 1) {
      setError("Give a name, an expiry of 1–365 days (or none) and a whole number of requests per minute.");
      return;
    }
    setBusy(true);
    try {
      const k = await api.createAppKey(stackId, { name: name.trim(), assertPrincipal, expiresInDays: days, ratePerMinute: perMinute });
      setShown({ name: k.name, key: k.key });
      setName("");
      load();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  };

  const revoke = async (k: AppKey) => {
    if (!window.confirm(`Revoke "${k.name}"? Applications using it stop working at once. This cannot be undone.`)) return;
    try {
      await api.revokeAppKey(stackId, k.id);
      load();
    } catch (e) {
      setError(String(e));
    }
  };

  return (
    <details className="app-keys small">
      <summary>Application keys {keys ? `(${keys.filter((k) => k.status === "active").length} active)` : ""}</summary>
      <p className="muted">
        For an application outside the studio: <code>Authorization: Bearer &lt;key&gt;</code> on <code>/runtime/v1</code>, this app only.
        The key is shown once and stored as a hash.
      </p>
      {shown && (
        <div className="app-key-shown" role="alert">
          <strong>{shown.name}</strong>: copy it now, it will not be shown again.
          <code>{shown.key}</code>
          <button type="button" onClick={() => void navigator.clipboard.writeText(shown.key)}>
            Copy
          </button>
          <button type="button" className="link" onClick={() => setShown(null)}>
            Done
          </button>
        </div>
      )}
      {error && <p className="error">{error}</p>}
      {keys && keys.length > 0 && (
        <ul className="app-key-list">
          {keys.map((k) => (
            <li key={k.id}>
              <strong>{k.name}</strong> <code>{k.prefix}</code>{" "}
              <span className={`badge ${k.status === "active" ? "ok" : "muted"}`}>{k.status}</span>
              <div className="muted">
                {endUserLine(k)} · {k.ratePerMinute}/min · {usageLine(k)}
              </div>
              <div className="muted">
                created by {k.createdBy}, {when(k.createdAt)}
                {k.expiresAt ? ` · expires ${when(k.expiresAt)}` : ""}
                {k.revokedAt ? ` · revoked by ${k.revokedBy ?? "?"}, ${when(k.revokedAt)}` : ""}
              </div>
              {k.status === "active" && (
                <button type="button" className="link" onClick={() => void revoke(k)}>
                  Revoke
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      {keys && (
        <div className="app-key-form">
          <input
            aria-label="Key name"
            placeholder="name, e.g. website"
            value={name}
            maxLength={80}
            onChange={(e) => setName(e.target.value)}
          />
          <label>
            <input type="checkbox" checked={assertPrincipal} onChange={(e) => setAssertPrincipal(e.target.checked)} /> may name the end user
            (a backend you trust)
          </label>
          <input
            aria-label="Expires in days"
            placeholder="expires in days (empty: never)"
            value={expiry}
            onChange={(e) => setExpiry(e.target.value)}
          />
          <input aria-label="Requests per minute" value={rate} onChange={(e) => setRate(e.target.value)} size={5} /> per minute
          <button type="button" disabled={busy} onClick={() => void create()}>
            Create key
          </button>
        </div>
      )}
    </details>
  );
}
