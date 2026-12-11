import { expect, test } from "@playwright/test";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const policy = path.resolve(here, "../../../examples/docs/sample-travel-policy.txt");

// The whole product path with real components and no API key: wizard -> saved version -> upload -> index -> cited answer -> release plan.
test("local demo: design, index a document and get a cited answer", async ({ page }) => {
  await page.goto("/");
  const local = page.getByRole("button", { name: /Try it locally/ });
  await expect(local, "local model server must be configured and its models pulled").toBeEnabled({ timeout: 120_000 });
  await local.click();

  const lean = page.locator(".candidate").filter({ hasText: "Lean" });
  await expect(lean.getByText("Can run in this version")).toBeVisible();
  await expect(lean.getByText("Data stays in your network")).toBeVisible();
  await lean.getByRole("button", { name: "Use this design" }).click();

  await page.getByRole("button", { name: "▶ Run" }).click();
  await page.getByRole("button", { name: "Save as v1" }).click();
  await expect(page.getByText(/The request path can run with model/)).toBeVisible();
  await expect(page.getByRole("heading", { name: "Credentials" })).toHaveCount(0); // local mode needs no key

  await page.locator('input[type="file"][accept*=".pdf"]').setInputFiles(policy);
  const doc = page.locator(".docs li").filter({ hasText: "sample-travel-policy.txt" });
  await expect(doc.getByText("indexed")).toBeVisible({ timeout: 180_000 });

  const question = page.getByPlaceholder("Ask a question…");
  await question.fill("What is the hotel cap per night?");
  await question.press("Control+Enter"); // the save toast can cover the Ask button on small viewports
  const answer = page.locator(".answer").last();
  await expect(answer.getByText(/180/)).toBeVisible({ timeout: 180_000 });
  await expect(answer.getByRole("button", { name: /sample-travel-policy\.txt/ })).toBeVisible();
  await expect(answer.getByText(/Trace/)).toBeVisible();

  // Release: a plan bound to its hash. Nothing is approved or applied here.
  await page.getByRole("button", { name: "Plan release of v1" }).click();
  const plan = page.locator(".deploy-plan");
  await expect(plan).toContainText("Plan for v1");
  await expect(plan.locator(".badge")).toHaveText("planned");
  await expect(plan.getByLabel("Plan hash to approve")).toBeVisible();
});
