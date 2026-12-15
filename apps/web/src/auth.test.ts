import { afterEach, describe, expect, it } from "vitest";
import { canManageMembers, defaultPrincipal, principalStorageKey, roleLine, setMe, signInProblem, signInUrl, type Me } from "./auth";

const oidc = (roles: Me["roles"]): Me => ({
  mode: "oidc",
  signIn: true,
  signedIn: true,
  user: { id: "u1", name: "Ana", email: null },
  roles,
});

describe("auth helpers", () => {
  afterEach(() => setMe(null));

  it("runs as oneself by default and remembers Ask as per person", () => {
    expect(defaultPrincipal()).toBe("local-user");
    expect(principalStorageKey()).toBe("iakare.principal");
    setMe(oidc([]));
    expect(defaultPrincipal()).toBe("u1");
    expect(principalStorageKey()).toBe("iakare.principal.u1");
  });

  it("summarizes roles", () => {
    expect(roleLine(oidc([]))).toBe("no role yet");
    expect(roleLine(oidc([{ projectId: null, role: "admin" }]))).toBe("admin in every project");
    expect(
      roleLine(
        oidc([
          { projectId: "p1", role: "editor" },
          { projectId: "p2", role: "editor" },
          { projectId: "p1", role: "viewer" },
        ]),
      ),
    ).toBe("editor in 2 projects, viewer in 1 project");
  });

  it("returns only to this site and reads a failed sign-in", () => {
    expect(signInUrl("/#stack=1")).toBe("/auth/login?next=%2F%23stack%3D1");
    expect(signInUrl("https://evil.test")).toBe("/auth/login?next=%2F");
    expect(signInProblem("#signin=failed")).toMatch(/did not complete/);
    expect(signInProblem("#stack=1")).toBeNull();
  });
});

describe("canManageMembers", () => {
  const base: Me = { mode: "oidc", signIn: true, signedIn: true, user: { id: "u", name: null, email: null } };
  it("offers the members screen only to an admin of every project", () => {
    expect(canManageMembers({ ...base, roles: [{ projectId: null, role: "admin" }] })).toBe(true);
    expect(canManageMembers({ ...base, roles: [{ projectId: "p", role: "admin" }] })).toBe(false);
    expect(canManageMembers({ ...base, roles: [{ projectId: null, role: "operator" }] })).toBe(false);
    expect(canManageMembers({ ...base, mode: "local", roles: [{ projectId: null, role: "admin" }] })).toBe(false);
    expect(canManageMembers(null)).toBe(false);
  });
});
