import { test, expect, type Page, type TestInfo } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

// FR-024 (MET-23): a visitor, never signed in, consults the network (FR-001..FR-013) on the MET-83 stack.
// tests/system/run_public_consultation.py seeds the network through core's staff API and passes the departure window.
const OUT = process.env.CONSULT_OUT ?? "/tmp/fr024-consultation";
const DATE = process.env.CONSULT_DATE ?? "";
const FROM = process.env.CONSULT_FROM ?? "";
const TO = process.env.CONSULT_TO ?? "";
const PLANNED_DAY = process.env.CONSULT_PLANNED_DAY ?? "";

async function shot(page: Page, info: TestInfo, name: string) {
  mkdirSync(OUT, { recursive: true });
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({ path: join(OUT, `${info.project.name}-${name}.png`), fullPage: true });
}

test.beforeEach(() => {
  if (!DATE || !FROM || !TO) throw new Error("CONSULT_DATE, CONSULT_FROM and CONSULT_TO come from the seeding runner");
});

test("FR-024: a visitor browses lines, a stop's departures and disruptions without an account", async ({ page, context }, info) => {
  const authorised: string[] = [];
  page.on("request", (request) => { if (request.headers()["authorization"]) authorised.push(request.url()); });

  // FR-001/FR-002: lines -> a line with its ordered stops; the line-wide disruption is marked.
  await page.goto("/");
  await expect(page.getByRole("navigation", { name: "Main" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Network" })).toHaveAttribute("aria-current", "page");
  await page.getByRole("link", { name: /FR24\s+Campus Express/ }).click();
  await expect(page.getByRole("heading", { name: "FR24 · Campus Express" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Direction: Outbound" })).toBeVisible();
  const stops = page.locator("ol.stops > li");
  await expect(stops).toHaveCount(3);
  await expect(stops.nth(0)).toContainText("Campus Gate");
  await expect(stops.nth(2)).toContainText("Regional Hospital");
  await expect(page.getByTestId("disruption-mark").filter({ hasText: "FR24 roadworks delay" }).first()).toBeVisible();
  await shot(page, info, "line");

  // FR-003: the stop and the lines serving it; FR-005/FR-007: departures for the seeded window;
  // FR-011/FR-013: delayed and cancelled trips are marked as the API reports them.
  await page.getByRole("link", { name: /Central Station/ }).first().click();
  await expect(page.getByRole("heading", { name: "Central Station (FR24-CEN)" })).toBeVisible();
  await expect(page.getByRole("link", { name: /FR24\s+Campus Express/ })).toBeVisible();
  await page.getByLabel("Date").fill(DATE);
  await page.getByLabel("From").fill(FROM);
  await page.getByLabel("To").fill(TO);
  await page.getByRole("button", { name: "Show departures" }).click();
  const departures = page.getByTestId("departure");
  await expect(departures.first()).toBeVisible();
  await expect(page.locator('[data-testid=departure][data-status=DELAYED]').first()).toContainText(/Delayed 5 min/);
  await expect(page.locator('[data-testid=departure][data-status=CANCELLED]').first()).toContainText("Cancelled");
  await shot(page, info, "stop-departures");

  // FR-010/FR-012: active and planned disruptions with their scope.
  await page.getByRole("link", { name: "Disruptions" }).click();
  const active = page.getByTestId("disruption").filter({ hasText: "FR24 roadworks delay" });
  await expect(active).toBeVisible();
  await expect(active).toContainText("Lines affected: FR24");
  await shot(page, info, "disruptions");
  await page.getByLabel("Show").selectOption("PLANNED");
  const planned = page.getByTestId("disruption").filter({ hasText: "FR24 planned diversion" });
  await expect(planned).toBeVisible();
  await expect(planned).toContainText("Stops affected: Regional Hospital");

  // FR-001: the stop list (Departures) works from a fresh load too.
  await page.getByRole("link", { name: "Departures" }).click();
  await page.getByLabel("Find a stop").fill("campus");
  await expect(page.getByRole("link", { name: /Campus Gate/ })).toBeVisible();
  await shot(page, info, "stops");
  await page.getByRole("link", { name: "Network" }).click();
  await expect(page.getByRole("heading", { name: "Lines" })).toBeVisible();
  await shot(page, info, "network");

  // No consultation request carried credentials, and nothing was stored.
  expect(authorised).toEqual([]);
  expect(await page.evaluate(() => [localStorage.length, sessionStorage.length])).toEqual([0, 0]);
  expect(await context.cookies()).toEqual([]);
});

test("FR-024: account features stay behind sign-in", async ({ page }) => {
  await page.goto("/");
  // Nothing to buy and no tickets or inbox in the public screens.
  await expect(page.getByRole("button", { name: "Buy ticket" })).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "Your tickets", exact: true })).toHaveCount(0);
  await page.getByRole("link", { name: "Account" }).click();
  await expect(page.getByRole("button", { name: "Create account", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Buy ticket" })).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "Your notifications", exact: true })).toHaveCount(0);
  // The APIs behind those features refuse an anonymous caller.
  const purchase = await page.request.post("/api/ticketing/v1/purchases", { data: {}, headers: { "Idempotency-Key": crypto.randomUUID() } });
  expect(purchase.status()).toBe(401);
  expect((await page.request.get("/api/ticketing/v1/tickets")).status()).toBe(401);
  expect((await page.request.get("/api/notifications/v1/inbox")).status()).toBe(401);
});

test("FR-008: a visitor finds lines and stops by name and by code, labelled by type", async ({ page }, info) => {
  await page.goto("/");
  const box = page.getByLabel("Name or code");
  const results = page.getByTestId("search-result");
  const byCode = (code: string) => results.filter({ has: page.locator("strong", { hasText: new RegExp(`^${code}$`) }) });
  async function search(text: string) {
    await box.fill(text);
    await page.getByRole("button", { name: "Search", exact: true }).click();
  }

  await search("central"); // by stop name
  await expect(results.filter({ hasText: "Central Station" })).toHaveAttribute("data-type", "stop");
  await expect(results.filter({ hasText: "Central Station" })).toContainText("Stop");
  await expect(results.locator("xpath=self::*[@data-type='line']")).toHaveCount(0);

  await search("fr2"); // by code, case-insensitive: both lines (and the stops whose codes start with FR2)
  await expect(results.locator("xpath=self::*[@data-type='line']")).toHaveCount(2);
  await expect(byCode("FR24-CEN")).toHaveAttribute("data-type", "stop");
  await expect(byCode("FR24")).toHaveAttribute("data-type", "line");
  await expect(byCode("FR25")).toContainText("Line");

  await search("harbour"); // one line and one stop by name: both types in one list
  await expect(results.filter({ hasText: "Harbour Shuttle" })).toHaveAttribute("data-type", "line");
  await expect(results.filter({ hasText: "Harbour Quay" })).toHaveAttribute("data-type", "stop");
  await shot(page, info, "search");
  await results.filter({ hasText: "Harbour Quay" }).getByRole("link").click();
  await expect(page.getByRole("heading", { name: "Harbour Quay (FR25-HAR)" })).toBeVisible();

  await page.goto("/");
  await search("qqqzzz");
  await expect(page.getByText("No lines or stops match.")).toBeVisible();
  await expect(results).toHaveCount(0);
});

test("FR-014: active disruptions filtered by line, stop and period; filters combine and live in the address", async ({ page }, info) => {
  if (!PLANNED_DAY) throw new Error("CONSULT_PLANNED_DAY comes from the seeding runner");
  const items = page.getByTestId("disruption");
  const titles = async () => (await items.locator("h3").allTextContents()).filter((title) => /^(FR24|Central Station)/.test(title)).sort();
  await page.goto("/#/disruptions");
  await expect(items.first()).toBeVisible();
  // Only currently active ones: the ended and the planned disruption are not in the active list.
  await expect.poll(titles).toEqual(["Central Station lift out of service", "FR24 Central platform change", "FR24 roadworks delay", "FR24 trip cancelled"]);

  await page.getByLabel("Line", { exact: true }).selectOption({ label: "FR24 · Campus Express" });
  await expect(items.filter({ hasText: "Central Station lift out of service" })).toHaveCount(0);
  await expect.poll(titles).toEqual(["FR24 Central platform change", "FR24 roadworks delay"]);
  expect(page.url()).toContain("line=");

  await page.getByLabel("Stop", { exact: true }).selectOption({ label: "Central Station (FR24-CEN)" });
  await expect(items).toHaveCount(1); // line AND stop
  await expect.poll(titles).toEqual(["FR24 Central platform change"]);
  await shot(page, info, "disruptions-filtered");

  // The filtered view is a link: reloading it gives the same list.
  await page.reload();
  await expect(items).toHaveCount(1);
  await expect(page.getByLabel("Stop", { exact: true })).toHaveValue(/[0-9a-f-]{36}/);

  await page.getByRole("link", { name: "Clear filters" }).click();
  await expect(items.filter({ hasText: "Central Station lift out of service" })).toBeVisible();

  await page.getByLabel("Stop", { exact: true }).selectOption({ label: "Central Station (FR24-CEN)" });
  await expect.poll(titles).toEqual(["Central Station lift out of service", "FR24 Central platform change"]);
  await page.getByRole("link", { name: "Clear filters" }).click();

  // Period: planned disruptions on the planned day, and none on a day without any.
  await page.getByLabel("Show").selectOption("PLANNED");
  await page.getByLabel("From date").fill(PLANNED_DAY);
  await page.getByLabel("To date").fill(PLANNED_DAY);
  await expect(items.filter({ hasText: "FR24 planned diversion" })).toBeVisible();
  const before = new Date(`${PLANNED_DAY}T12:00:00Z`);
  before.setUTCDate(before.getUTCDate() - 2);
  const other = before.toISOString().slice(0, 10);
  await page.getByLabel("From date").fill(other);
  await page.getByLabel("To date").fill(other);
  await expect(page.getByText("No disruptions match these filters.")).toBeVisible();
});
