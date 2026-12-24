// Addresses inside the studio: #stack=<id>, #hitl, #quality, #members, and #demo / #demo-local for the one-click demo.

export type Demo = false | "gemini" | "local";
export type View =
  { name: "home" } | { name: "wizard"; demo: Demo } | { name: "editor" } | { name: "hitl" } | { name: "quality" } | { name: "members" };

/** What an address opens; null for one that is not the studio's (e.g. a sign-in problem). */
export function readLink(hash: string): View | { name: "stack"; id: string } | null {
  const id = /^#stack=([\w-]+)$/.exec(hash)?.[1];
  if (id) return { name: "stack", id };
  if (hash === "" || hash === "#") return { name: "home" };
  if (hash === "#hitl" || hash === "#quality" || hash === "#members") return { name: hash.slice(1) as "hitl" | "quality" | "members" };
  if (hash === "#demo") return { name: "wizard", demo: "gemini" };
  if (hash === "#demo-local") return { name: "wizard", demo: "local" };
  return null;
}

/** True when the address names another place than the one shown: it must go, or following the same link again does nothing. */
export function isStale(hash: string, view: View, stackId: string | null): boolean {
  const link = readLink(hash);
  if (link === null || link.name === "home") return false;
  if (link.name === "stack") return view.name !== "editor" || link.id !== stackId;
  if (link.name === "wizard") return view.name !== "wizard" || link.demo !== view.demo;
  return link.name !== view.name;
}
