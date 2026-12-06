import { expect, test } from "@playwright/test";

test("risk changes and global resume require the account password", async ({ page }) => {
  const password = process.env.QT_ADMIN_PASSWORD;
  expect(password, "QT_ADMIN_PASSWORD must be set for the e2e test").toBeTruthy();
  const cspErrors: string[] = [];
  page.on("console", (message) => {
    if (message.type() === "error" && /content security policy|csp violation/i.test(message.text())) {
      cspErrors.push(message.text());
    }
  });

  const response = await page.goto("/");
  const csp = response?.headers()["content-security-policy"];
  expect(csp).toContain("default-src 'self'");
  expect(csp).toContain("frame-ancestors 'none'");
  await page.getByLabel("Username").fill(process.env.QT_ADMIN_USERNAME ?? "admin");
  await page.getByLabel("Password").fill(password!);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Exchange sandbox" })).toBeVisible();

  const riskForm = page.getByRole("form", { name: "Exchange risk settings" });
  const maxOrder = riskForm.getByLabel("Max order (USDT)");
  const originalLimit = await maxOrder.inputValue();
  const raisedLimit = String(Number(originalLimit) + 1);
  expect(Number(raisedLimit)).toBeLessThanOrEqual(1_000_000);
  await maxOrder.fill(raisedLimit);

  const riskPassword = riskForm.getByLabel("Account password (required to enable or loosen limits)");
  await expect(riskPassword).toBeVisible();
  const saveRisk = riskForm.getByRole("button", { name: "Save exchange risk settings" });

  const missingPassword = page.waitForResponse((response) =>
    response.url().endsWith("/api/live/risk") && response.request().method() === "PUT");
  await saveRisk.click();
  expect((await missingPassword).status()).toBe(403);
  await expect(page.getByText("Enter the correct account password to confirm.", { exact: true })).toBeVisible();

  await riskPassword.fill("incorrect-password");
  const wrongRiskPassword = page.waitForResponse((response) =>
    response.url().endsWith("/api/live/risk") && response.request().method() === "PUT");
  await saveRisk.click();
  expect((await wrongRiskPassword).status()).toBe(403);
  await expect(page.getByText("Enter the correct account password to confirm.", { exact: true })).toBeVisible();

  await riskPassword.fill(password!);
  const correctRiskPassword = page.waitForResponse((response) =>
    response.url().endsWith("/api/live/risk") && response.request().method() === "PUT");
  await saveRisk.click();
  expect((await correctRiskPassword).status()).toBe(200);
  await expect(page.getByText("Exchange risk settings saved.")).toBeVisible();

  await maxOrder.fill(originalLimit);
  const restoreRisk = page.waitForResponse((response) =>
    response.url().endsWith("/api/live/risk") && response.request().method() === "PUT");
  await saveRisk.click();
  expect((await restoreRisk).status()).toBe(200);

  await page.getByRole("button", { name: "Global kill switch" }).click();
  await page.getByRole("button", { name: "Confirm: halt ALL trading (paper too)" }).click();
  await expect(page.getByRole("button", { name: "Lift global halt" })).toBeVisible();

  const resumePassword = page.getByLabel("Account password", { exact: true });
  await resumePassword.fill("incorrect-password");
  const wrongResumePassword = page.waitForResponse((response) =>
    response.url().endsWith("/api/ops/trading-resume") && response.request().method() === "POST");
  await page.getByRole("button", { name: "Lift global halt" }).click();
  expect((await wrongResumePassword).status()).toBe(403);
  await expect(page.getByText("Enter the correct account password to confirm.", { exact: true })).toBeVisible();

  await resumePassword.fill(password!);
  const correctResumePassword = page.waitForResponse((response) =>
    response.url().endsWith("/api/ops/trading-resume") && response.request().method() === "POST");
  await page.getByRole("button", { name: "Lift global halt" }).click();
  expect((await correctResumePassword).status()).toBe(200);
  await expect(page.getByRole("button", { name: "Global kill switch" })).toBeVisible();
  expect(cspErrors).toEqual([]);
});
