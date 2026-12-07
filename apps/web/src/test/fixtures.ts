// Test fixtures read from the real registry manifests and templates shipped with evalmesh_core,
// so client rules are checked against the same contracts as the server.
import { normalizeManifest } from "../ir/graph";
import type { ComponentManifest, SubgraphTemplate } from "../ir/types";

const manifestFiles = import.meta.glob<ComponentManifest>("../../../../packages/core/evalmesh_core/registry/manifests/*.json", {
  eager: true,
  import: "default",
});
const templateFiles = import.meta.glob<SubgraphTemplate>("../../../../packages/core/evalmesh_core/registry/templates/*.json", {
  eager: true,
  import: "default",
});

export const components = Object.values(manifestFiles).map(normalizeManifest);
export const templates = Object.values(templateFiles);

if (components.length < 20 || templates.length < 2) throw new Error("registry fixtures not found");
