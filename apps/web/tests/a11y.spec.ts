// NFR-061 (MET-122): WCAG 2.1 AA checks of the passenger web app. Every API is mocked with page.route, so the spec
// needs only the built web (vite preview or the web image), no backend:
//   WEB_URL=http://127.0.0.1:4173 PW_CHANNEL=msedge npx playwright test --project=a11y-desktop --project=a11y-mobile
// A11Y_REPORT=<file> appends one JSON line per screen with the axe results (all impacts).
import { appendFileSync, readFileSync } from "node:fs";
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page, type Route } from "@playwright/test";

const en: Record<string, string> = JSON.parse(readFileSync(new URL("../src/en.json", import.meta.url), "utf8"));
const LINE = "0f1e2d3c-4b5a-4968-8776-655443322110";
const STOP = "1a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d";
const TRIP = "2b3c4d5e-6f7a-4b8c-9d0e-1f2a3b4c5d6e";
const TYPE = "3c4d5e6f-7a8b-4c9d-8e1f-2a3b4c5d6e7f";
const TICKET = "4d5e6f7a-8b9c-4d0e-9f1a-2b3c4d5e6f7a";
const USER = "5e6f7a8b-9c0d-4e1f-8a2b-3c4d5e6f7a8b";
const DAY = "2026-12-11";
const at = (time: string) => `${DAY}T${time}:00Z`;

const LINES = { results: [{ id: LINE, code: "H1", name: "Harbour line", status: "ACTIVE", disruptions: [] }] };
const STOPS = { results: [{ id: STOP, code: "HS1", name: "Harbour stop", status: "ACTIVE", disruptions: [] }] };
const DISRUPTION = { id: "6f7a8b9c-0d1e-4f2a-9b3c-4d5e6f7a8b9c", title: "Roadworks on Harbour line", description: "Expect delays.",
  type: "DELAY", status: "ACTIVE", delayMinutes: 5, effectiveFrom: at("06:00"), effectiveTo: at("20:00"),
  scope: { lines: [{ id: LINE, code: "H1", name: "Harbour line" }], stops: [], tripIds: [] } };
const SUMMARY = { id: DISRUPTION.id, title: DISRUPTION.title, description: DISRUPTION.description, type: "DELAY", status: "ACTIVE",
  delayMinutes: 5, effectiveFrom: DISRUPTION.effectiveFrom, effectiveTo: DISRUPTION.effectiveTo };
const STOP_TIMES = [0, 5].map((minute, i) => ({ id: `st-${i}`, stopId: i ? STOP : LINE, stopName: i ? "Harbour stop" : "Depot",
  stopCode: i ? "HS1" : "DP", position: i + 1, scheduledDepartureAt: at(`08:0${minute}`), expectedDepartureAt: at(`08:0${minute + 5}`) }));
const TRIP_BODY = { id: TRIP, publicIdentifier: "H1-0800", lineId: LINE, lineCode: "H1", lineName: "Harbour line", directionLabel: "Harbour",
  serviceDate: DAY, operationalStatus: "DELAYED", delayMinutes: 5, disruptions: [SUMMARY], stopTimes: STOP_TIMES, startTime: "08:00:00" };
const SESSION = { accessToken: "test-token", tokenType: "Bearer", expiresIn: 900, issuedAt: at("08:00"), expiresAt: at("08:15"), sessionId: "s",
  user: { id: USER, email: "ana@example.invalid", fullName: "Ana Passenger", contactEmail: "ana@example.invalid", phone: "", role: "passenger",
    status: "ACTIVE", createdAt: at("08:00") } };
const TICKET_BODY = { id: TICKET, status: "ACTIVE", ticketType: { id: TYPE, code: "SINGLE", name: "Single journey" }, priceCents: 150, currency: "EUR",
  terms: { journeys: 1 }, remainingJourneys: 1, activatedAt: null, validUntil: null, issuedAt: at("08:01"), createdAt: at("08:01"),
  validationHistory: [] };

type State = { coreDown: boolean; registerConflict: boolean; purchased: boolean; manyTickets?: boolean };

async function mockApi(page: Page, state: State) {
  await page.route("**/api/**", async (route: Route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    const json = (body: unknown, status = 200) => route.fulfill({ status, json: body });
    if (path.startsWith("/api/core/v1/") && state.coreDown) {
      return json({ error: { code: "DEPENDENCY_UNAVAILABLE", message: "Unavailable", correlationId: "a11y" } }, 503);
    }
    if (path === "/api/core/v1/lines") return json(LINES);
    if (path === "/api/core/v1/stops") return json(STOPS);
    if (path === `/api/core/v1/lines/${LINE}/stops`) {
      return json({ lineId: LINE, lineCode: "H1", lineName: "Harbour line", disruptions: [SUMMARY], patterns: [{ id: "p1", directionLabel: "Harbour",
        revision: 1, stops: [{ position: 1, stopId: STOP, code: "HS1", name: "Harbour stop", disruptions: [] }] }] });
    }
    if (path === `/api/core/v1/lines/${LINE}/schedule`) return json({ trips: [TRIP_BODY] });
    if (path === `/api/core/v1/stops/${STOP}/lines`) {
      return json({ stopId: STOP, stopName: "Harbour stop", stopCode: "HS1", disruptions: [],
        lines: [{ id: LINE, code: "H1", name: "Harbour line", directions: ["Harbour"], disruptions: [] }] });
    }
    if (path === `/api/core/v1/stops/${STOP}/departures`) {
      return json({ stopId: STOP, stopCode: "HS1", stopName: "Harbour stop", serviceDate: DAY, disruptions: [], departures: [{
        tripId: TRIP, stopPosition: 2, lineCode: "H1", directionLabel: "Harbour", operationalStatus: "DELAYED", delayMinutes: 5,
        scheduledDepartureAt: at("08:05"), expectedDepartureAt: at("08:10"), disruptions: [SUMMARY] }] });
    }
    if (path === `/api/core/v1/trips/${TRIP}`) return json(TRIP_BODY);
    if (path === "/api/core/v1/disruptions") return json({ results: [DISRUPTION] });
    if (path === "/api/occupancy/v1/trips/" + TRIP + "/expected-crowding") {
      return json({ tripId: TRIP, serviceDate: DAY, expectedCrowding: "MEDIUM", isHistoricalEstimate: true });
    }
    if (path === "/api/core/v1/auth/register") {
      return state.registerConflict
        ? json({ error: { code: "DUPLICATE_ACCOUNT", message: "Exists", correlationId: "a11y" } }, 409)
        : json(SESSION.user, 201);
    }
    if (path === "/api/core/v1/auth/login") return json(SESSION);
    if (path === "/api/core/v1/auth/logout") return route.fulfill({ status: 204 });
    if (path === "/api/core/v1/me/profile") {
      if (request.method() === "PATCH") return json({ error: { code: "VALIDATION_ERROR", message: "Invalid", correlationId: "a11y" } }, 400);
      return json({ id: USER, email: "ana@example.invalid", fullName: "Ana Passenger", contactEmail: "ana@example.invalid", phone: "" });
    }
    if (path === "/api/ticketing/v1/ticket-types") {
      return json({ results: [{ id: TYPE, code: "SINGLE", name: "Single journey", description: "One journey on any line.", priceCents: 150,
        currency: "EUR", terms: { journeys: 1 } }] });
    }
    if (path === "/api/ticketing/v1/purchases") {
      state.purchased = true;
      return json({ id: "p-1", status: "COMPLETED", ticketTypeId: TYPE, priceCents: 150, currency: "EUR", createdAt: at("08:01"), ticketId: TICKET }, 201);
    }
    if (path === "/api/ticketing/v1/tickets") {
      if (state.manyTickets) {
        return json({ results: [1, 2, 3, 4].map((n) => ({ ...TICKET_BODY, id: TICKET.slice(0, -1) + n, issuedAt: at(`08:0${n}`) })) });
      }
      return json({ results: state.purchased ? [TICKET_BODY] : [] });
    }
    if (path === "/api/notifications/v1/inbox") {
      return json({ unreadCount: 1, items: [{ id: "n-1", title: "Roadworks on Harbour line", body: "Expect delays.", read: false }] });
    }
    return json({ error: { code: "NOT_FOUND", message: "Not mocked", correlationId: "a11y" } }, 404);
  });
}

const TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"];

// Runs axe on the page; reports every violation and fails on serious or critical ones.
async function audit(page: Page, screen: string, project: string) {
  const result = await new AxeBuilder({ page }).withTags(TAGS).analyze();
  const violations = result.violations.map((v) => ({ id: v.id, impact: v.impact, nodes: v.nodes.length, help: v.help,
    criteria: v.tags.filter((tag) => /^wcag\d{3,4}$/.test(tag)) }));
  if (process.env.A11Y_REPORT) appendFileSync(process.env.A11Y_REPORT, JSON.stringify({ project, screen, violations, passes: result.passes.length }) + "\n");
  const blocking = violations.filter((v) => v.impact === "serious" || v.impact === "critical");
  expect(blocking, `${screen}: serious/critical axe violations`).toEqual([]);
}

// Every visible interactive element, as a stable descriptor, in DOM order.
async function interactive(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const visible = (el: Element) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== "hidden"; };
    return [...document.querySelectorAll("a[href], button:not([disabled]), input:not([type=hidden]):not([disabled]), select:not([disabled]), textarea")]
      .filter(visible).map((el, i) => { (el as HTMLElement).dataset.a11yIndex = String(i); return String(i); });
  });
}

// Tabs through the page and returns the order in which the indexed elements received focus.
async function tabOrder(page: Page, max: number): Promise<string[]> {
  await page.evaluate(() => { (document.activeElement as HTMLElement | null)?.blur(); window.scrollTo(0, 0); });
  await page.locator("body").focus();
  const seen: string[] = [];
  for (let i = 0; i < max; i++) {
    await page.keyboard.press("Tab");
    const index = await page.evaluate(() => (document.activeElement as HTMLElement | null)?.dataset.a11yIndex ?? null);
    if (index === null || index === seen.at(-1)) continue; // date/time inputs take one Tab per segment
    if (seen.includes(index)) break; // wrapped around to the start
    seen.push(index);
  }
  return seen;
}

// 2.4.7: the computed outline or box-shadow of a keyboard-focused element differs from its unfocused look.
async function focusIndicatorDiffers(page: Page, selector: string): Promise<boolean> {
  const element = page.locator(selector).first();
  const look = () => element.evaluate((el) => { const s = getComputedStyle(el); return [s.outlineStyle, s.outlineWidth, s.outlineColor, s.boxShadow].join("|"); });
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
  const before = await look();
  await page.keyboard.press("Shift"); // keyboard modality, so :focus-visible applies to the next focus
  await element.focus();
  const after = await look();
  return before !== after;
}

async function tabUntil(page: Page, matches: (desc: { tag: string; text: string; label: string }) => boolean, max = 80) {
  for (let i = 0; i < max; i++) {
    await page.keyboard.press("Tab");
    const desc = await page.evaluate(() => {
      const el = document.activeElement as HTMLElement;
      return { tag: el.tagName.toLowerCase(), text: (el.textContent ?? "").trim(), label: el.getAttribute("aria-label") ?? (el.closest("label")?.textContent ?? "").trim() };
    });
    if (matches(desc)) return;
  }
  throw new Error("element not reached with Tab");
}

test.describe("WCAG 2.1 AA, automated (axe)", () => {
  test("public screens", async ({ page }, info) => {
    const state: State = { coreDown: false, registerConflict: false, purchased: false };
    await mockApi(page, state);
    const project = info.project.name;
    await page.goto("/#/lines");
    await expect(page.getByText("Harbour line").first()).toBeVisible();
    await page.getByLabel(en.searchLabel!).fill("Har");
    await page.getByRole("button", { name: en.searchButton }).click();
    await expect(page.getByTestId("search-result").first()).toBeVisible();
    await audit(page, "network: lines and search", project);
    await page.goto(`/#/lines/${LINE}`);
    await expect(page.getByTestId("line-trip").first()).toBeVisible();
    await audit(page, "line detail", project);
    await page.goto(`/#/stops/${STOP}`);
    await expect(page.getByTestId("departure").first()).toBeVisible();
    await audit(page, "stop departure board", project);
    await page.goto(`/#/trips/${TRIP}?date=${DAY}`);
    await expect(page.getByTestId("trip-crowding")).toBeVisible();
    await audit(page, "trip detail with crowding", project);
    await page.goto(`/#/disruptions?status=ACTIVE&line=${LINE}`);
    await expect(page.getByTestId("disruption").first()).toBeVisible();
    await audit(page, "disruptions with filters", project);
    state.coreDown = true;
    await page.reload();
    await expect(page.getByTestId("degraded-notice").first()).toBeVisible();
    await audit(page, "degraded banner (saved data)", project);
  });

  test("account screens", async ({ page }, info) => {
    const state: State = { coreDown: false, registerConflict: true, purchased: false };
    await mockApi(page, state);
    const project = info.project.name;
    await page.goto("/#/account");
    await audit(page, "register form", project);
    await page.getByLabel(en.name!).fill("Ana Passenger");
    await page.getByLabel(en.email!).fill("ana@example.invalid");
    await page.getByLabel(en.password!).fill("correct-horse-1");
    await page.getByRole("button", { name: en.register, exact: true }).click();
    await expect(page.getByRole("alert")).toBeVisible();
    await audit(page, "register form with error", project);
    await page.getByRole("button", { name: en.loginMode }).click();
    await audit(page, "sign-in form", project);
    await page.getByLabel(en.email!).fill("ana@example.invalid");
    await page.getByLabel(en.password!).fill("correct-horse-1");
    await page.getByRole("button", { name: en.login, exact: true }).click();
    await expect(page.getByRole("heading", { name: en.catalogue })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Roadworks on Harbour line" })).toBeVisible();
    await audit(page, "ticket types, My tickets, profile, inbox", project);
    await page.getByRole("button", { name: en.buy }).first().click();
    await expect(page.getByRole("heading", { name: en.purchaseComplete })).toBeVisible();
    await expect(page.getByTestId("account-ticket")).toBeVisible();
    await audit(page, "purchase confirmation and My tickets", project);
  });
});

test.describe("WCAG 2.1 AA, ticket and notification scroll boxes (FR-034)", () => {
  test("both lists are named, focusable scroll boxes without axe violations", async ({ page }, info) => {
    await mockApi(page, { coreDown: false, registerConflict: false, purchased: false, manyTickets: true });
    await page.goto("/#/account");
    await page.getByRole("button", { name: en.loginMode }).click();
    await page.getByLabel(en.email!).fill("ana@example.invalid");
    await page.getByLabel(en.password!).fill("correct-horse-1");
    await page.getByRole("button", { name: en.login, exact: true }).click();
    const tickets = page.getByRole("region", { name: en.allTicketsLabel, exact: true });
    const inbox = page.getByRole("region", { name: en.allNotificationsLabel, exact: true });
    await expect(tickets.getByTestId("account-ticket")).toHaveCount(4);
    await expect(tickets.getByRole("list")).toHaveCount(1); // the box wraps the list, which keeps its list role
    await expect(inbox.getByRole("article")).toHaveCount(1);
    for (const box of [tickets, inbox]) await expect(box).toHaveAttribute("tabindex", "0");
    await audit(page, "ticket and notification scroll boxes", info.project.name);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(page.viewportSize()!.width);
  });
});

test.describe("WCAG 2.1 AA, checked by test", () => {
  test("language and a title per screen (3.1.1, 2.4.2)", async ({ page }) => {
    await mockApi(page, { coreDown: false, registerConflict: false, purchased: false });
    const titles = new Set<string>();
    for (const hash of ["#/lines", `#/lines/${LINE}`, "#/stops", `#/stops/${STOP}`, `#/trips/${TRIP}?date=${DAY}`, "#/disruptions", "#/account"]) {
      await page.goto("/" + hash);
      await expect(page.locator("html")).toHaveAttribute("lang", "en");
      await expect(page.locator("h2").first()).toBeVisible();
      const title = await page.title();
      expect(title, hash).toMatch(/\S+ \S/);
      titles.add(title);
    }
    expect(titles.size, "each screen has its own title").toBeGreaterThanOrEqual(5);
  });

  test("keyboard reach, order and visible focus on the main screens (2.1.1, 2.4.3, 2.4.7)", async ({ page }) => {
    await mockApi(page, { coreDown: false, registerConflict: false, purchased: false });
    for (const hash of ["#/lines", `#/stops/${STOP}`, `#/trips/${TRIP}?date=${DAY}`, "#/disruptions", "#/account"]) {
      await page.goto("/" + hash);
      await expect(page.locator("h2").first()).toBeVisible();
      await page.waitForLoadState("networkidle");
      const all = await interactive(page);
      const order = await tabOrder(page, all.length * 4 + 10);
      expect([...order].sort((a, b) => +a - +b), `${hash}: every interactive element is reachable by Tab`).toEqual(all);
      // Single-page navigation keeps the browser's Tab starting point, so the sequence may start mid-page; it must
      // still follow the reading (DOM) order, wrapping once.
      const start = all.indexOf(order[0]!);
      expect(order, `${hash}: Tab follows the reading order`).toEqual([...all.slice(start), ...all.slice(0, start)]);
      for (const selector of ["a[href]", "button", "input", "select"]) {
        if (await page.locator(selector).count()) expect(await focusIndicatorDiffers(page, selector), `${hash}: ${selector} shows focus`).toBe(true);
      }
    }
  });

  test("keyboard only: search, open the line, open a trip; sign in; buy a ticket (2.1.1)", async ({ page }) => {
    await mockApi(page, { coreDown: false, registerConflict: false, purchased: false });
    await page.goto("/#/lines");
    await expect(page.getByText("Harbour line").first()).toBeVisible();
    await tabUntil(page, (d) => d.tag === "input" && d.label.includes(en.searchLabel!));
    await page.keyboard.type("Har");
    await page.keyboard.press("Enter");
    await expect(page.getByTestId("search-result").first()).toBeVisible();
    await tabUntil(page, (d) => d.tag === "a" && d.text.includes("Harbour line"));
    await page.keyboard.press("Enter");
    await expect(page.getByTestId("line-trip").first()).toBeVisible();
    await tabUntil(page, (d) => d.tag === "a" && d.text.includes("H1-0800"));
    await page.keyboard.press("Enter");
    await expect(page.getByTestId("trip-crowding")).toBeVisible();

    await page.goto("/#/account");
    await tabUntil(page, (d) => d.tag === "button" && d.text === en.loginMode);
    await page.keyboard.press("Enter");
    await tabUntil(page, (d) => d.tag === "input" && d.label.startsWith(en.email!));
    await page.keyboard.type("ana@example.invalid");
    await page.keyboard.press("Tab");
    await page.keyboard.type("correct-horse-1");
    await page.keyboard.press("Enter");
    await expect(page.getByRole("heading", { name: en.catalogue })).toBeVisible();
    await tabUntil(page, (d) => d.tag === "button" && d.text === en.buy, 120);
    await page.keyboard.press("Enter");
    await expect(page.getByRole("heading", { name: en.purchaseComplete })).toBeVisible();
  });

  test("names, labels and errors announced and linked to fields (1.3.1, 4.1.2, 3.3.1, 3.3.2)", async ({ page }) => {
    await mockApi(page, { coreDown: false, registerConflict: true, purchased: false });
    for (const hash of ["#/lines", `#/stops/${STOP}`, "#/disruptions", "#/account"]) {
      await page.goto("/" + hash);
      await expect(page.locator("h2").first()).toBeVisible();
      for (const field of await page.locator("input, select, textarea").all()) await expect(field).toHaveAccessibleName(/\S/);
      for (const control of await page.locator("button, a[href]").all()) await expect(control).toHaveAccessibleName(/\S/);
    }
    await page.goto("/#/account");
    await page.getByLabel(en.name!).fill("Ana Passenger");
    await page.getByLabel(en.email!).fill("ana@example.invalid");
    await page.getByLabel(en.password!).fill("correct-horse-1");
    await page.getByRole("button", { name: en.register, exact: true }).click();
    const alert = page.getByRole("alert");
    await expect(alert).toHaveText(en.duplicateAccount!);
    const alertId = await alert.getAttribute("id");
    expect(alertId, "the error has an id fields can point to").toBeTruthy();
    await expect(page.getByLabel(en.email!)).toHaveAttribute("aria-describedby", new RegExp(`\\b${alertId}\\b`));
    await expect(page.getByLabel(en.email!)).toHaveAttribute("aria-invalid", "true");

    await page.getByRole("button", { name: en.loginMode }).click();
    await page.getByLabel(en.email!).fill("ana@example.invalid");
    await page.getByLabel(en.password!).fill("correct-horse-1");
    await page.getByRole("button", { name: en.login, exact: true }).click();
    const contact = page.getByLabel(en.contactEmail!);
    await contact.fill("not-an-email");
    await page.getByRole("button", { name: en.saveProfile }).click();
    const problem = page.getByRole("alert").filter({ hasText: en.profileEmailInvalid! });
    await expect(problem).toBeVisible();
    const problemId = await problem.getAttribute("id");
    expect(problemId).toBeTruthy();
    await expect(contact).toHaveAttribute("aria-describedby", new RegExp(`\\b${problemId}\\b`));
    await expect(contact).toHaveAttribute("aria-invalid", "true");
  });

  test("reflow at 320 px and 200 % text with WCAG text spacing (1.4.10, 1.4.4, 1.4.12)", async ({ page }) => {
    await mockApi(page, { coreDown: false, registerConflict: false, purchased: true });
    await page.setViewportSize({ width: 320, height: 640 });
    const screens = ["#/lines", `#/stops/${STOP}`, `#/trips/${TRIP}?date=${DAY}`];
    for (const hash of screens) {
      await page.goto("/" + hash);
      await expect(page.locator("h2").first()).toBeVisible();
      const width = await page.evaluate(() => document.documentElement.scrollWidth);
      expect(width, `${hash}: no horizontal scrolling at 320 px`).toBeLessThanOrEqual(320);
    }
    await page.setViewportSize({ width: 1280, height: 800 });
    for (const hash of screens) {
      await page.goto("/" + hash);
      await expect(page.locator("h2").first()).toBeVisible();
      await page.addStyleTag({ content: "html { font-size: 200% !important; } * { line-height: 1.5 !important; letter-spacing: .12em !important; word-spacing: .16em !important; } p { margin-bottom: 2em !important; }" });
      const clipped = await page.evaluate(() => [...document.querySelectorAll("h1, h2, h3, p, a, button, label")]
        .filter((el) => { const s = getComputedStyle(el); return (s.overflow === "hidden" || s.textOverflow === "ellipsis") && el.scrollWidth > el.clientWidth + 1; })
        .map((el) => el.textContent?.slice(0, 40)));
      expect(clipped, `${hash}: no text clipped at 200 % with text spacing`).toEqual([]);
      expect(await page.evaluate(() => document.documentElement.scrollWidth), `${hash}: no horizontal scrolling at 200 %`).toBeLessThanOrEqual(1280);
    }
  });
});
