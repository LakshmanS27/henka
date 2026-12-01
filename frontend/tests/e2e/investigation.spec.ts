import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

function localToken(): string {
  if (process.env.HENKA_E2E_TOKEN) return process.env.HENKA_E2E_TOKEN;
  const content = readFileSync(resolve(process.cwd(), "../.env"), "utf8");
  const token = content.match(/^HENKA_API_TOKEN=(.+)$/m)?.[1]?.trim();
  if (!token)
    throw new Error("Configure an E2E access token before browser tests.");
  return token;
}

test("real repository investigation, evidence, graph, tests, and export", async ({
  page,
}) => {
  const failures: string[] = [];
  page.on("pageerror", (error) => failures.push(error.message));
  await page.addInitScript(
    (token) => sessionStorage.setItem("henka-session-token", token),
    localToken(),
  );
  await page.goto("/repositories");
  const repoName = "Sample commerce";
  const repoCards = page
    .locator(".repository-card")
    .filter({ hasText: /sample-commerce/ });
  // Repeatable against the same local workspace; never delete a user's registration.
  await expect(
    page.getByRole("heading", { name: "Your code, in context." }),
  ).toBeVisible();
  await expect(page.getByText("Loading repositories…")).toBeHidden();
  if ((await repoCards.count()) === 0) {
    await page
      .getByRole("button", { name: "Register repository", exact: true })
      .first()
      .click();
    await page.getByLabel("Display name").fill(repoName);
    await page
      .getByLabel("Repository path")
      .fill(
        process.env.HENKA_E2E_REPOSITORY ?? "/repositories/sample-commerce",
      );
    await page
      .getByRole("dialog")
      .getByRole("button", { name: "Register repository", exact: true })
      .click();
    await expect(page.getByRole("dialog")).toBeHidden();
  }
  await page.getByRole("link", { name: "Investigations", exact: true }).click();
  await page
    .getByRole("button", { name: "New investigation", exact: true })
    .click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Changes to review").selectOption("committed");
  const repositoryOption = dialog
    .getByLabel("Repository", { exact: true })
    .locator("option")
    .filter({ hasText: /Sample commerce|sample-commerce/ })
    .first();
  await expect(repositoryOption).toBeAttached();
  await dialog
    .getByLabel("Repository", { exact: true })
    .selectOption((await repositoryOption.getAttribute("value")) ?? "");
  await dialog.getByLabel("Base revision").fill("main");
  await dialog.getByLabel("Target revision").fill("feature/discount-update");
  await dialog.getByRole("button", { name: "Start investigation" }).click();
  await expect(page).toHaveURL(/\/investigations\/[a-f0-9-]+$/);
  await expect(
    page.getByRole("heading", { name: "Change assessment" }),
  ).toBeVisible({ timeout: 75_000 });
  await expect(page.locator(".finding-card").first()).toBeVisible();
  await page.locator(".finding-expand").first().click();
  await expect(page.locator(".evidence-excerpt").first()).toBeVisible();
  await page.getByRole("tab", { name: "Impact graph" }).click();
  await expect(page.locator(".react-flow__node").first()).toBeVisible();
  await page.getByRole("tab", { name: "Test analysis" }).click();
  await expect(
    page.getByRole("heading", { name: "test_premium_checkout" }).first(),
  ).toBeVisible();
  await expect(
    page.getByText("inspected", { exact: true }).first(),
  ).toBeVisible();
  await page.getByRole("tab", { name: "Evidence", exact: true }).click();
  await page.getByLabel("Search evidence").fill("pricing.py");
  await page.locator(".evidence-list-item").first().click();
  await expect(page.locator(".evidence-excerpt")).toBeVisible();
  await expect(page.locator(".evidence-excerpt")).toContainText(
    "calculate_discount",
  );
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Markdown", exact: true }).click();
  expect((await download).suggestedFilename()).toMatch(/^henka-.*\.md$/);
  await page.screenshot({
    path: "test-results/henka-investigation.png",
    fullPage: true,
  });
  expect(failures).toEqual([]);
});

test("mobile connection view stays within the viewport", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await expect(
    page.getByRole("button", { name: "Connect workspace" }),
  ).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);
  await page.screenshot({
    path: "test-results/henka-mobile.png",
    fullPage: true,
  });
});

test("working changes are previewed, selected, and reported as an immutable capture", async ({
  page,
}) => {
  test.skip(
    !process.env.HENKA_E2E_WORKING_REPOSITORY,
    "Requires an isolated repository with controlled working edits",
  );
  await page.addInitScript(
    (token) => sessionStorage.setItem("henka-session-token", token),
    localToken(),
  );
  await page.goto("/");
  await page
    .getByRole("button", { name: "New investigation", exact: true })
    .click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByLabel("Changes to review")).toHaveValue(
    "working-tree",
  );
  const repositoryOption = dialog
    .getByLabel("Repository", { exact: true })
    .locator("option")
    .filter({ hasText: /Sample commerce|sample-commerce/ })
    .first();
  await expect(repositoryOption).toBeAttached();
  await dialog
    .getByLabel("Repository", { exact: true })
    .selectOption((await repositoryOption.getAttribute("value")) ?? "");
  await expect(
    dialog.getByRole("button", { name: "Start investigation" }),
  ).toBeDisabled();
  await dialog
    .getByRole("button", { name: "Preview changes and budget" })
    .click();
  await expect(
    dialog.getByRole("heading", { name: "Review preview", exact: true }),
  ).toBeVisible();
  await dialog
    .getByRole("checkbox", { name: "new_contract.py", exact: true })
    .check();
  await expect(
    dialog.getByRole("button", { name: "Start investigation" }),
  ).toBeDisabled();
  await dialog
    .getByRole("button", { name: "Preview changes and budget" })
    .click();
  await expect(
    dialog.getByRole("heading", { name: "Review preview", exact: true }),
  ).toBeVisible();
  await dialog.getByRole("button", { name: "Start investigation" }).click();
  await expect(page).toHaveURL(/\/investigations\/[a-f0-9-]+$/);
  await expect(
    page.getByRole("heading", { name: "Change assessment" }),
  ).toBeVisible({ timeout: 75_000 });
  await expect(page.getByLabel("Review coverage")).toContainText(
    "Static repository analysis",
  );
  const id = page.url().split("/").at(-1);
  const response = await page.request.get(
    `/api/v1/investigations/${id}/report`,
    { headers: { Authorization: `Bearer ${localToken()}` } },
  );
  expect(response.status()).toBe(200);
  const report = await response.json();
  expect(report.source_mode).toBe("working-tree");
  expect(report.workspace_hash).toMatch(/^[a-f0-9]{64}$/);
  expect(
    report.changed_files.some(
      (file: { new_path: string | null }) =>
        file.new_path === "new_contract.py",
    ),
  ).toBe(true);
  expect(
    report.evidence.some(
      (entry: { source_kind: string }) => entry.source_kind === "workspace",
    ),
  ).toBe(true);
  await page.getByRole("tab", { name: "Evidence", exact: true }).click();
  await page.getByLabel("Search evidence").fill("new_contract.py");
  await page.locator(".evidence-list-item").first().click();
  await expect(page.locator(".evidence-excerpt .commit-chip")).toContainText(
    "Working changes",
  );
  await page.screenshot({
    path: "test-results/henka-working-changes.png",
    fullPage: true,
  });
});
