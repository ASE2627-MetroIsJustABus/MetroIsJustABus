import { test, expect } from "@playwright/test";
import { readFileSync, writeFileSync } from "node:fs";

test("NFR-001: browser passenger uses core, ticketing and independent notification application", async ({ page }) => {
  const passwordFile = process.env.DEMO_PASSWORD_FILE;
  if (!passwordFile || !process.env.DEMO_EMAIL) throw new Error("Generated test credentials are required");
  const observed: { path: string; status: number }[] = [];
  const errors: string[] = [];
  page.on("pageerror", (error) => {
    errors.push(error.message);
    writeFileSync("/evidence/browser-errors.json", JSON.stringify(errors));
  });
  page.on("response", (response) => {
    const url = new URL(response.url());
    if (url.pathname.startsWith("/api/")) observed.push({ path: url.pathname, status: response.status() });
  });
  await page.goto("/#/account");
  writeFileSync("/evidence/runtime.json", JSON.stringify(await page.evaluate(() => ({ secure_context: window.isSecureContext, random_uuid_available: typeof crypto.randomUUID === "function" }))));
  await page.getByLabel("Full name").fill("Architecture passenger");
  await page.getByLabel("Email", { exact: true }).fill(process.env.DEMO_EMAIL);
  await page.getByLabel("Password", { exact: true }).fill(readFileSync(passwordFile, "utf8"));
  const loginResponse = page.waitForResponse((response) => response.url().endsWith("/auth/login") && response.status() === 200);
  await page.getByRole("button", { name: "Create account", exact: true }).click();
  const login: { user: { id: string } } = await (await loginResponse).json();
  await expect(page.getByText("Signed in as Architecture passenger")).toBeVisible();
  const purchased = page.waitForResponse((response) => response.url().endsWith("/purchases") && response.request().method() === "POST");
  await page.getByRole("button", { name: "Buy ticket", exact: true }).click();
  const response = await purchased;
  expect(response.status()).toBe(201);
  const purchase: { id: string; status: string; ticketId: string } = await response.json();
  expect(purchase.status).toBe("COMPLETED");
  await expect(page.getByRole("heading", { name: "Purchase completed", exact: true })).toBeVisible();
  // Coordination only: runner verifies the committed outbox, then starts the real relay.
  writeFileSync("/evidence/purchase.json", JSON.stringify({ status: response.status(), body: purchase, passenger_id: login.user.id, correlation_id: response.headers()["x-correlation-id"] }));
  const inbox = page.getByRole("region", { name: "Your notifications", exact: true });
  await expect(inbox.getByRole("heading", { name: "Purchase confirmed", exact: true })).toHaveCount(1);
  await expect(inbox.getByText(new RegExp(purchase.ticketId))).toBeVisible();
  await page.screenshot({ path: "/evidence/passenger.png", fullPage: true });
  await page.getByRole("button", { name: "Sign out", exact: true }).click();
  await expect(page.getByRole("button", { name: "Create account", exact: true })).toBeVisible();
  await expect(page.getByText("Purchase confirmed", { exact: true })).toHaveCount(0);
  expect(await page.evaluate(() => [localStorage.length, sessionStorage.length])).toEqual([0, 0]);
  expect(errors).toEqual([]);
  writeFileSync("/evidence/browser.json", JSON.stringify({ result: "passed", purchase_id: purchase.id, ticket_id: purchase.ticketId, requests: observed, signed_out: true, persistent_storage_empty: true, page_errors: errors }));
});
