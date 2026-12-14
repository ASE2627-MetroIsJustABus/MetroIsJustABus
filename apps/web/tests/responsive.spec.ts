import { test, expect, type Locator, type Page, type TestInfo } from "@playwright/test";
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";

// NFR-060: the passenger web app on the browser/viewport matrix of playwright.config.ts. Each flow registers its own
// passenger (generated address and password, never stored) against the running MET-83 stack.
const OUT = process.env.RESPONSIVE_OUT ?? "/tmp/nfr060-responsive";
const MIN_TOUCH = 44;

type ControlResult = { name: string; interactive: boolean; visible: boolean; inViewport: boolean; width: number; height: number; touchOk: boolean; uncovered: boolean };
type PageResult = { page: string; horizontalScroll: { scrollWidth: number; innerWidth: number; ok: boolean }; clipped: string[]; controls: ControlResult[]; screenshot: string };

// Content items (headings, confirmation text) are checked for visibility, viewport and covering, not touch size.
type Item = [name: string, locator: Locator, interactive?: false];

async function checkPage(page: Page, info: TestInfo, name: string, controls: Item[]): Promise<PageResult> {
  const touch = Boolean(info.project.use.hasTouch);
  const results: ControlResult[] = [];
  for (const [label, control, interactive = true] of controls) {
    await control.scrollIntoViewIfNeeded();
    const visible = await control.isVisible();
    const box = await control.boundingBox();
    const viewport = page.viewportSize() ?? { width: 0, height: 0 };
    const inViewport = !!box && box.x >= 0 && box.y >= 0 && box.x + box.width <= viewport.width + 0.5 && box.y + box.height <= viewport.height + 0.5;
    const uncovered = !!box && await control.evaluate((element, point) => {
      const hit = document.elementFromPoint(point.x, point.y);
      return !!hit && (hit === element || element.contains(hit) || (element as HTMLElement).contains(hit));
    }, { x: box.x + box.width / 2, y: box.y + box.height / 2 });
    const width = Math.round(box?.width ?? 0);
    const height = Math.round(box?.height ?? 0);
    results.push({ name: label, interactive, visible, inViewport, width, height, touchOk: !touch || !interactive || (width >= MIN_TOUCH && height >= MIN_TOUCH), uncovered });
  }
  const horizontalScroll = await page.evaluate(() => {
    const scrollWidth = document.scrollingElement?.scrollWidth ?? 0;
    return { scrollWidth, innerWidth: window.innerWidth, ok: scrollWidth <= window.innerWidth };
  });
  // Text cut off: an element that clips its own overflow while its content is wider or taller than its box.
  const clipped = await page.evaluate(() => [...document.querySelectorAll<HTMLElement>("body *")]
    .filter((element) => {
      const style = getComputedStyle(element);
      const clipsX = ["hidden", "clip"].includes(style.overflowX) || style.textOverflow === "ellipsis";
      const clipsY = ["hidden", "clip"].includes(style.overflowY);
      return (clipsX && element.scrollWidth > element.clientWidth + 1) || (clipsY && element.scrollHeight > element.clientHeight + 1);
    })
    .map((element) => `${element.tagName.toLowerCase()}: ${(element.textContent ?? "").trim().slice(0, 40)}`));
  mkdirSync(OUT, { recursive: true });
  const screenshot = `${info.project.name}-${name}.png`;
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({ path: join(OUT, screenshot), fullPage: true });
  const result = { page: name, horizontalScroll, clipped, controls: results, screenshot };
  writeFileSync(join(OUT, `${info.project.name}-${name}.json`), JSON.stringify(result, null, 2));
  return result;
}

function expectUsable(result: PageResult) {
  expect(result.horizontalScroll.ok, `no horizontal page scroll on ${result.page}`).toBe(true);
  expect(result.clipped, `no clipped text on ${result.page}`).toEqual([]);
  for (const control of result.controls) {
    expect(control, `${result.page}: ${control.name}`).toMatchObject({ visible: true, inViewport: true, touchOk: true, uncovered: true });
  }
}

async function register(page: Page, info: TestInfo, flow: string) {
  await page.goto("/#/account");
  await page.getByLabel("Full name").fill(`Responsive ${flow}`);
  await page.getByLabel("Email", { exact: true }).fill(`nfr060-${info.project.name}-${flow}-${Date.now()}@example.invalid`);
  await page.getByLabel("Password", { exact: true }).fill(`pw-${crypto.randomUUID()}`);
  await page.getByRole("button", { name: "Create account", exact: true }).click();
  await expect(page.getByText(`Signed in as Responsive ${flow}`)).toBeVisible();
}

async function buy(page: Page) {
  const purchased = page.waitForResponse((response) => response.url().endsWith("/purchases") && response.request().method() === "POST");
  await page.getByRole("button", { name: "Buy ticket", exact: true }).first().click();
  expect((await purchased).status()).toBe(201);
  await expect(page.getByRole("heading", { name: "Purchase completed", exact: true })).toBeVisible();
}

test("NFR-060 account: register and sign-in forms are usable", async ({ page }, info) => {
  await page.goto("/#/account");
  const registerForm = await checkPage(page, info, "account", [
    ["Full name", page.getByLabel("Full name")],
    ["Email", page.getByLabel("Email", { exact: true })],
    ["Password", page.getByLabel("Password", { exact: true })],
    ["Create account", page.getByRole("button", { name: "Create account", exact: true })],
    ["Already registered?", page.getByRole("button", { name: "Already registered?", exact: true })],
  ]);
  expectUsable(registerForm);
  await page.getByRole("button", { name: "Already registered?", exact: true }).click();
  await expect(page.getByRole("button", { name: "Sign in", exact: true })).toBeVisible();
  await expect(page.getByLabel("Full name")).toHaveCount(0);
  await page.getByRole("button", { name: "Need an account?", exact: true }).click();
  await register(page, info, "account");
});

test("NFR-060 purchase: choose a ticket and buy it", async ({ page }, info) => {
  await register(page, info, "purchase");
  const catalogue = page.getByRole("button", { name: "Buy ticket", exact: true }).first();
  await expect(catalogue).toBeVisible();
  await buy(page);
  const result = await checkPage(page, info, "purchase", [
    ["Sign out", page.getByRole("button", { name: "Sign out", exact: true })],
    ["Buy ticket", page.getByRole("button", { name: "Buy ticket", exact: true }).first()],
    ["Purchase completed", page.getByRole("heading", { name: "Purchase completed", exact: true }), false],
    ["Ticket id", page.getByText(/^Ticket [0-9a-f-]{36}$/), false],
    // E2E-02 (MET-179): the My tickets section shows the bought ticket.
    ["Your tickets", page.getByRole("heading", { name: "Your tickets", exact: true }), false],
    ["Ticket number", page.getByRole("region", { name: "Your tickets", exact: true }).getByTestId("ticket-number").first(), false],
  ]);
  expectUsable(result);
});

test("NFR-060 notifications: the purchase confirmation reaches the inbox", async ({ page }, info) => {
  await register(page, info, "notifications");
  await buy(page);
  const inbox = page.getByRole("region", { name: "Your notifications", exact: true });
  await expect(inbox.getByRole("heading", { name: "Purchase confirmed", exact: true })).toHaveCount(1);
  await inbox.getByRole("button", { name: "Refresh inbox", exact: true }).click();
  const result = await checkPage(page, info, "notifications", [
    ["Your notifications", inbox.getByRole("heading", { name: "Your notifications", exact: true }), false],
    ["Refresh inbox", inbox.getByRole("button", { name: "Refresh inbox", exact: true })],
    ["Purchase confirmed", inbox.getByRole("heading", { name: "Purchase confirmed", exact: true }), false],
    ["Sign out", page.getByRole("button", { name: "Sign out", exact: true })],
  ]);
  expectUsable(result);
  await page.getByRole("button", { name: "Sign out", exact: true }).click();
  await expect(page.getByRole("button", { name: "Create account", exact: true })).toBeVisible();
});
