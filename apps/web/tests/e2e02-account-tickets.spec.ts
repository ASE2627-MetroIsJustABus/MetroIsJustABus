import { test, expect, type Locator, type Page } from "@playwright/test";
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import type { components } from "../src/api/generated/ticketing";

// E2E-02 (MET-179): registration, ticket purchase, a purchase retried after a lost response, and the account ticket
// view, on the running MET-83 stack. Checks E2-01 to E2-08 of .ai/sdd/specs/e2e-account-tickets/requirements.md.
// Passwords and tokens stay in memory: journey.json holds only generated addresses, UUIDs and rendered values. The
// runner tests/system/run_e2e02_account_tickets.py reconciles journey.json with the ticketing and payment-sim records.
const OUT = process.env.E2E02_OUT ?? "/tmp/e2e02";
const PURCHASES = "/api/ticketing/v1/purchases";
const ACCOUNT_TICKETS = "/api/ticketing/v1/tickets";
const BROWSER_TIMEZONE = "America/Los_Angeles";

test.use({ timezoneId: BROWSER_TIMEZONE });

type Login = { accessToken: string; user: { id: string } };
type Passenger = { email: string; password: string; userId: string; token: string };
type Purchase = { id: string; status: string; ticketId: string | null };

function isPurchasePost(url: string, method: string): boolean {
  return new URL(url).pathname === PURCHASES && method === "POST";
}

async function register(page: Page, label: string): Promise<Passenger> {
  const email = `e2e02-${label}-${crypto.randomUUID()}@example.invalid`;
  const password = `pw-${crypto.randomUUID()}`;
  await page.goto("/#/account");
  await page.getByLabel("Full name").fill(`E2E-02 passenger ${label}`);
  await page.getByLabel("Email", { exact: true }).fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  const login = page.waitForResponse((r) => r.url().endsWith("/auth/login") && r.status() === 200);
  await page.getByRole("button", { name: "Create account", exact: true }).click();
  const body: Login = await (await login).json();
  await expect(page.getByText(`Signed in as E2E-02 passenger ${label}`)).toBeVisible();
  return { email, password, userId: body.user.id, token: body.accessToken };
}

async function signIn(page: Page, passenger: Passenger): Promise<void> {
  await page.getByRole("button", { name: "Already registered?", exact: true }).click();
  await page.getByLabel("Email", { exact: true }).fill(passenger.email);
  await page.getByLabel("Password", { exact: true }).fill(passenger.password);
  const login = page.waitForResponse((r) => r.url().endsWith("/auth/login") && r.status() === 200);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  passenger.token = ((await (await login).json()) as Login).accessToken;
}

async function renderedTickets(page: Page) {
  const region = page.getByRole("region", { name: "Your tickets", exact: true });
  const items = region.getByTestId("account-ticket");
  async function visibleText(field: Locator) {
    await expect(field).toBeVisible();
    return (await field.innerText()).trim();
  }
  return Promise.all((await items.all()).map(async (item) => ({
    ticketId: await visibleText(item.getByTestId("ticket-number")),
    typeName: await visibleText(item.getByRole("heading", { level: 3 })),
    status: await visibleText(item.getByTestId("ticket-status")),
    price: await visibleText(item.getByTestId("ticket-price")),
    terms: await Promise.all((await item.getByTestId("ticket-term").all()).map(visibleText)),
  })));
}

test("E2E-02 account tickets: register, buy, retry after a lost response, reload and isolate", async ({ page }) => {
  mkdirSync(OUT, { recursive: true });
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));

  // E2-01: a new passenger registers and is signed in.
  const a = await register(page, "a");

  // E2-02: an active catalogue type with its price and conditions.
  const offer = page.locator("article").filter({
    has: page.getByRole("heading", { name: "Demo single", exact: true }),
  });
  await expect(offer).toBeVisible();
  await expect(offer.getByRole("heading", { name: "Demo single", exact: true })).toBeVisible();
  await expect(offer.getByText("1.50 EUR", { exact: true })).toBeVisible();
  await expect(offer.getByText("One journey", { exact: true })).toBeVisible();
  const offerText = (await offer.innerText()).replace(/\s+/g, " ").trim();
  const buy = offer.getByRole("button", { name: "Buy ticket", exact: true });

  // E2-03: a simulated, approved purchase completes and shows the ticket id.
  const firstResponse = page.waitForResponse((r) => isPurchasePost(r.url(), r.request().method()));
  await buy.click();
  const first = await firstResponse;
  expect(first.status()).toBe(201);
  const firstBody: Purchase = await first.json();
  expect(firstBody.status).toBe("COMPLETED");
  expect(firstBody.ticketId).toMatch(/^[0-9a-f-]{36}$/);
  await expect(page.getByText(`Ticket ${firstBody.ticketId}`, { exact: true })).toBeVisible();
  const firstKey = first.request().headers()["idempotency-key"];

  // E2-07: the server handles the next purchase, but its response never reaches the page.
  const lost: { key: string; status: number; body: Purchase }[] = [];
  await page.route("**" + PURCHASES, async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    const handled = await route.fetch();
    lost.push({ key: route.request().headers()["idempotency-key"] ?? "", status: handled.status(), body: await handled.json() });
    await route.abort("connectionreset");
  });
  await buy.click();
  await expect(page.getByRole("alert").filter({ hasText: "The request could not be completed" })).toBeVisible();
  await page.unrouteAll({ behavior: "wait" });
  expect(lost).toHaveLength(1);
  expect(lost[0]!.status).toBe(201);
  expect(lost[0]!.key).not.toBe(firstKey);

  const retryResponse = page.waitForResponse((r) => isPurchasePost(r.url(), r.request().method()));
  await buy.click();
  const retry = await retryResponse;
  const retryKey = retry.request().headers()["idempotency-key"];
  const retryBody: Purchase = await retry.json();
  expect(retryKey).toBe(lost[0]!.key);
  expect(retry.status()).toBe(201);
  expect(retryBody).toEqual(lost[0]!.body);
  expect(retryBody.status).toBe("COMPLETED");
  await expect(page.getByText(`Ticket ${retryBody.ticketId}`, { exact: true })).toBeVisible();

  // E2-04: after a reload and a new sign-in, My tickets lists exactly the two issued tickets.
  await page.reload();
  await signIn(page, a);
  const region = page.getByRole("region", { name: "Your tickets", exact: true });
  await expect(region.getByTestId("account-ticket")).toHaveCount(2);
  const shownA = await renderedTickets(page);
  expect(shownA.map((t) => t.ticketId).sort()).toEqual([firstBody.ticketId, retryBody.ticketId].sort());
  for (const shown of shownA) expect(shown.status).toBe("Status: Issued");

  // E2-05 (API side): the passenger's own API returns the tickets the view shows; the runner compares with the DB.
  const auth = (token: string) => ({ headers: { Authorization: `Bearer ${token}` } });
  const apiTickets: unknown[] = [];
  for (const id of [firstBody.ticketId, retryBody.ticketId]) {
    const detail = await page.request.get(`/api/ticketing/v1/tickets/${id}`, auth(a.token));
    expect(detail.status()).toBe(200);
    apiTickets.push(await detail.json());
  }

  // E2-06: another passenger sees none of these tickets.
  await page.getByRole("button", { name: "Sign out", exact: true }).click();
  const b = await register(page, "b");
  await expect(region.getByText("You have no tickets yet.", { exact: true })).toBeVisible();
  await expect(region.getByTestId("account-ticket")).toHaveCount(0);
  const foreign = await page.request.get(`/api/ticketing/v1/tickets/${firstBody.ticketId}`, auth(b.token));
  expect(foreign.status()).toBe(404);
  const listB = await page.request.get("/api/ticketing/v1/tickets", auth(b.token));
  expect(listB.status()).toBe(200);
  expect((await listB.json()).results).toEqual([]);

  expect(errors).toEqual([]);
  writeFileSync(join(OUT, "journey.json"), JSON.stringify({
    result: "passed",
    payment: "simulated (payment-sim, sim_approve); no real payment",
    passenger_a: { id: a.userId, email: a.email },
    passenger_b: { id: b.userId, email: b.email },
    offer: offerText,
    first: { purchase_id: firstBody.id, ticket_id: firstBody.ticketId, idempotency_key: firstKey },
    retried: {
      purchase_id: retryBody.id,
      ticket_id: retryBody.ticketId,
      idempotency_key: retryKey,
      lost_response_status: lost[0]!.status,
      retry_status: retry.status(),
      same_key: retryKey === lost[0]!.key,
    },
    rendered_tickets_a: shownA,
    api_tickets_a: apiTickets,
    passenger_b_foreign_detail_status: foreign.status(),
    page_errors: errors,
  }, null, 2));
});

test("FR-034 / NFR-033: account shows returned validation history and Lisbon dates", async ({ page }) => {
  const issuedAt = "2026-07-01T22:30:00Z";
  const decidedAt = "2026-07-01T23:15:00Z";
  const validUntil = "2026-07-01T23:30:00Z";
  const ticket: components["schemas"]["TicketResponse"] = {
    id: crypto.randomUUID(),
    ticketType: { id: crypto.randomUUID(), code: "DEMO", name: "Demo single" },
    status: "ACTIVE",
    terms: { journeys: 1 },
    priceCents: 150,
    currency: "EUR",
    remainingJourneys: 1,
    activatedAt: decidedAt,
    createdAt: issuedAt,
    issuedAt,
    validUntil,
    validationHistory: [{ id: crypto.randomUUID(), decidedAt, result: "ACCEPTED" }],
  };
  await page.route((url) => url.pathname === ACCOUNT_TICKETS, (route) =>
    route.fulfill({ json: { results: [ticket], nextCursor: null } }));
  await register(page, "history");
  expect(await page.evaluate(() => Intl.DateTimeFormat().resolvedOptions().timeZone)).toBe(BROWSER_TIMEZONE);

  const region = page.getByRole("region", { name: "Your tickets", exact: true });
  await expect(region.getByText("Bought Jul 1, 2026, 11:30 PM", { exact: true })).toBeVisible();
  await expect(region.getByText("Valid until Jul 2, 2026, 12:30 AM", { exact: true })).toBeVisible();
  await expect(region.getByRole("heading", { name: "Validation history" })).toBeVisible();
  await expect(region.getByText("Accepted · Jul 2, 2026, 12:15 AM", { exact: true })).toBeVisible();
});

test("FR-034 / NFR-060: all tickets and all notifications sit in focusable scroll boxes", async ({ page }) => {
  // Passenger C buys 4 tickets through the page; the runner reconciles only passengers A and B, so this adds nothing
  // to its checks. No route is mocked: the tickets and the purchase confirmations come from the stack.
  await register(page, "c");
  const offer = page.locator("article").filter({ has: page.getByRole("heading", { name: "Demo single", exact: true }) });
  const buy = offer.getByRole("button", { name: "Buy ticket", exact: true });
  const bought: string[] = [];
  for (let i = 0; i < 4; i++) {
    const response = page.waitForResponse((r) => isPurchasePost(r.url(), r.request().method()));
    await buy.click();
    const body: Purchase = await (await response).json();
    expect(body.status).toBe("COMPLETED");
    await expect(page.getByText(`Ticket ${body.ticketId}`, { exact: true })).toBeVisible();
    bought.push(body.ticketId!);
  }

  async function expectScrollBox(box: Locator) {
    await expect(box).toHaveAttribute("tabindex", "0");
    const style = await box.evaluate((el) => ({ overflowY: getComputedStyle(el).overflowY, maxHeight: getComputedStyle(el).maxHeight }));
    expect(style.overflowY).toBe("auto");
    expect(style.maxHeight).not.toBe("none");
    await box.focus();
    await expect(box).toBeFocused();
  }

  const card = page.getByRole("region", { name: "Your tickets", exact: true });
  const tickets = page.getByRole("region", { name: "All your tickets", exact: true });
  await expect(tickets.getByTestId("account-ticket")).toHaveCount(4);
  await expectScrollBox(tickets);
  // Newest first: the most recent purchase is at the top, the first one at the bottom.
  await expect(tickets.getByTestId("account-ticket").first().getByTestId("ticket-number")).toHaveText(bought[3]!);
  await expect(tickets.getByTestId("account-ticket").last().getByTestId("ticket-number")).toHaveText(bought[0]!);
  await expect(card.getByRole("button", { name: /Show (all|fewer)/ })).toHaveCount(0);

  // Four purchase confirmations arrive in the inbox, inside the same kind of box; Refresh stays outside it.
  const inboxCard = page.getByRole("region", { name: "Your notifications", exact: true });
  const notifications = page.getByRole("region", { name: "All your notifications", exact: true });
  await expect(notifications.getByRole("article")).toHaveCount(4);
  await expect(notifications).toHaveAttribute("aria-live", "polite");
  await expectScrollBox(notifications);
  await expect(inboxCard.getByRole("button", { name: "Refresh inbox", exact: true })).toBeVisible();
  await expect(notifications.getByRole("button", { name: "Refresh inbox", exact: true })).toHaveCount(0);
});
