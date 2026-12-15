/** Who the studio is signed in as (ADR-0054), and the few helpers that depend on it. */

export interface Me {
  mode: "local" | "oidc";
  /** Browser sign-in is configured on this installation. */
  signIn: boolean;
  signedIn: boolean;
  sessionEnded?: boolean;
  user?: { id: string; name: string | null; email: string | null };
  via?: "local" | "session" | "token";
  tenant?: string | null;
  tenants?: string[];
  /** Display names of the person's tenants (only when there are several). */
  tenantNames?: Record<string, string>;
  roles?: { projectId: string | null; role: string }[];
}

/** Sent on every studio request: a request signed in by the session cookie must carry it (CSRF, RFC 10017 §6.1.3.3). */
export const CLIENT_HEADER = "X-Iakare-Client";
export const CLIENT_VALUE = "studio";
/** Fired when the API answers 401 to a signed-in studio: the session ended (idle, expired, signed out elsewhere). */
export const SESSION_ENDED = "iakare:session-ended";

let current: Me | null = null;

export function setMe(me: Me | null): void {
  current = me;
}

export function getMe(): Me | null {
  return current;
}

/** The end user a request runs as by default: oneself (local mode: `local-user`). */
export function defaultPrincipal(): string {
  return current?.mode === "oidc" && current.user ? current.user.id : "local-user";
}

/** Where the *Ask as* value is remembered: per signed-in person, so one person's choice never carries to another. */
export function principalStorageKey(): string {
  return current?.mode === "oidc" && current.user ? `iakare.principal.${current.user.id}` : "iakare.principal";
}

export function signInUrl(next: string): string {
  return `/auth/login?next=${encodeURIComponent(next.startsWith("/") ? next : "/")}`;
}

export function displayName(me: Me): string {
  return me.user?.name || me.user?.email || me.user?.id || "unknown";
}

/** "admin in every project", "editor in 2 projects, viewer in 1 project", or "no role yet". */
export function roleLine(me: Me): string {
  const roles = me.roles ?? [];
  if (!roles.length) return "no role yet";
  const everywhere = roles.filter((r) => r.projectId === null).map((r) => r.role);
  const perProject = new Map<string, number>();
  for (const r of roles) if (r.projectId !== null) perProject.set(r.role, (perProject.get(r.role) ?? 0) + 1);
  const parts = everywhere.map((r) => `${r} in every project`);
  for (const [role, n] of perProject) parts.push(`${role} in ${n} project${n === 1 ? "" : "s"}`);
  return parts.join(", ");
}

/** The message for a failed sign-in, from the hash the API's callback sends the browser to. */
export function signInProblem(hash: string): string | null {
  return /(^|[#&])signin=failed/.test(hash) ? "Sign-in did not complete. Try again; if it keeps failing, ask your administrator." : null;
}

/** Whether the members screen is offered (ADR-0055): signed in with OIDC as an admin of every project. */
export function canManageMembers(me: Me | null): boolean {
  return me?.mode === "oidc" && !!me.roles?.some((r) => r.role === "admin" && r.projectId === null);
}

/** ADR-0056: the tenant a person chose last, remembered per person in this browser. */
function tenantKey(userId: string): string {
  return `iakare.tenant.${userId}`;
}

/** The remembered tenant to ask for, if it is still one of theirs and not already the current one. */
export function rememberedTenant(me: Me): string | null {
  if (me.mode !== "oidc" || !me.user || (me.tenants?.length ?? 0) < 2) return null;
  const chosen = localStorage.getItem(tenantKey(me.user.id));
  if (!chosen) return null;
  if (!me.tenants?.includes(chosen)) {
    localStorage.removeItem(tenantKey(me.user.id));
    return null;
  }
  return chosen === me.tenant ? null : chosen;
}

export function rememberTenant(me: Me, tenant: string): void {
  if (me.user) localStorage.setItem(tenantKey(me.user.id), tenant);
}

export function tenantName(me: Me, tenant: string): string {
  return me.tenantNames?.[tenant] ?? tenant;
}
