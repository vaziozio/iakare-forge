import { expect, test, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const example = readFileSync(path.resolve(here, "../../../examples/stack.yaml"), "utf8");

// The studio without any model: import -> edit -> undo/redo -> save -> validate -> export -> version -> Run panel -> HITL.
// Fast and deterministic, so it can run before every push (a few seconds against a running stack).
test("studio: import, edit, save, version and export", async ({ page }) => {
  test.setTimeout(90_000);
  const problems = watchForProblems(page);
  page.on("dialog", (d) => void d.accept()); // revision message prompt

  const name = `e2e-studio-${Date.now()}`;
  // Import needs the current project, which a fresh database creates on load: wait for its architecture list.
  const ready = page.waitForResponse((r) => /\/api\/v1\/projects\/[^/]+\/stacks$/.test(new URL(r.url()).pathname));
  await page.goto("/");
  await ready;
  await page.locator(".start-cards input[type=file]").setInputFiles({
    name: `${name}.yaml`,
    mimeType: "application/yaml",
    buffer: Buffer.from(example.replace("rag-mcp-agent-demo", name)),
  });
  await expect(toast(page)).toContainText("Imported");
  const revision = page.locator(".topbar .revision");
  await expect(revision).toContainText("saved");

  const nodes = page.locator(".react-flow__node");
  const before = await nodes.count();
  expect(before).toBeGreaterThan(5);

  await page.getByRole("button", { name: "＋ Add component" }).click();
  await page.getByPlaceholder("Search name or capability…").fill("Signed webhook alert");
  await page.locator(".palette-item:not(.template)").first().click();
  await expect(nodes).toHaveCount(before + 1);
  await expect(revision).toContainText("unsaved");

  await page.getByRole("button", { name: "Undo" }).click();
  await expect(nodes).toHaveCount(before);
  await page.getByRole("button", { name: "Redo" }).click();
  await expect(nodes).toHaveCount(before + 1);

  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(toast(page)).toContainText("Draft saved");
  await expect(revision).toContainText("· saved");

  await menu(page, "Run validation & record");
  await expect(toast(page)).toContainText("Validation recorded");

  const download = page.waitForEvent("download");
  await menu(page, "Export YAML");
  const file = await download;
  expect(file.suggestedFilename()).toBe(`${name}.yaml`);
  const exported = readFileSync(await file.path(), "utf8");
  expect(exported).toContain(`name: ${name}`);
  expect(exported).toMatch(/componentRef: alert\.webhook@/);

  await menu(page, "Save as new version…");
  await expect(toast(page)).toContainText(/Revision r\d+ created|No changes since/);
  const version = (await revision.textContent())?.match(/v(\d+)/)?.[1];
  expect(version, "a saved version shows in the top bar").toBeTruthy();

  // The Run panel opens on the saved version; this design needs a Gemini key, so Readiness lists it (no model is called).
  await page.getByRole("button", { name: "▶ Run" }).click();
  await expect(page.getByRole("heading", { name: `Run version v${version}` })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Readiness" })).toBeVisible();

  // History (ADR-0035): the draft equals the new version; removing the alert and saving shows up as one removed component.
  await menu(page, "Version history");
  const history = page.locator(".version-history");
  await expect(history.getByRole("heading", { name: "History" })).toBeVisible();
  await expect(history.locator(".diff-view")).toContainText(`No changes to the architecture from v${version} to draft`);
  await page.getByRole("button", { name: "Undo" }).click();
  await expect(nodes).toHaveCount(before);
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(revision).toContainText("· saved");
  await expect(history.locator(".diff-view")).toContainText(`v${version} → draft: 0 added · 1 removed · 0 changed`);
  await expect(history.locator(".diff-item.removed")).toContainText(/alert\.webhook@/);

  await menu(page, "HITL actions");
  await expect(page.getByRole("heading", { name: "HITL actions" })).toBeVisible();

  expect(problems, "no console errors or failed API calls").toEqual([]);
});

function toast(page: Page) {
  return page.locator(".toast").last();
}

async function menu(page: Page, item: string) {
  await page.getByRole("button", { name: "More ▾" }).click();
  await page.getByRole("menuitem", { name: item }).click();
}

/** Console errors and API answers of 4xx/5xx (a 403 here would mean local mode refused the browser). */
function watchForProblems(page: Page): string[] {
  const problems: string[] = [];
  page.on("console", (m) => {
    if (m.type() === "error") problems.push(`console: ${m.text()}`);
  });
  page.on("response", (r) => {
    const url = new URL(r.url());
    if ((url.pathname.startsWith("/api/") || url.pathname.startsWith("/runtime/")) && r.status() >= 400)
      problems.push(`${r.request().method()} ${url.pathname} -> ${r.status()}`);
  });
  return problems;
}
