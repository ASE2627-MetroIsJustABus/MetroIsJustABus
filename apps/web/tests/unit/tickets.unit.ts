// FR-034 / E2E-02 (MET-179): run with `npm run test:unit` (node --test). Pure helpers of the My tickets view.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { formatAmount, orderTickets, ticketFacts, termEntries } from "../../src/tickets.ts";

const catalogue: Record<string, string> = JSON.parse(readFileSync(new URL("../../src/en.json", import.meta.url), "utf8"));

test("prices in minor units are shown with two decimals and never as floats", () => {
  assert.equal(formatAmount(150), "1.50");
  assert.equal(formatAmount(1200), "12.00");
  assert.equal(formatAmount(0), "0.00");
  assert.equal(formatAmount(5), "0.05");
  assert.equal(formatAmount(123456789), "1234567.89");
});

test("terms are listed as sorted key/value pairs; empty or missing terms give no entries", () => {
  assert.deepEqual(termEntries({}), []);
  assert.deepEqual(termEntries(null), []);
  assert.deepEqual(termEntries(undefined), []);
  assert.deepEqual(termEntries(["not", "an", "object"]), []);
  assert.deepEqual(termEntries({ validityMinutes: 90, journeys: 3 }), [["journeys", "3"], ["validityMinutes", "90"]]);
  assert.deepEqual(termEntries({ lines: ["A", "B"], night: false }), [["lines", '["A","B"]'], ["night", "false"]]);
});

test("optional ticket facts appear only when the API returns them", () => {
  assert.deepEqual(ticketFacts({ remainingJourneys: null, validUntil: null }), []);
  assert.deepEqual(ticketFacts({ remainingJourneys: 0, validUntil: null }), [["remainingJourneys", { count: 0 }]]);
  assert.deepEqual(ticketFacts({ remainingJourneys: 3, validUntil: "2026-12-10T10:00:00Z" }), [
    ["remainingJourneys", { count: 3 }],
    ["validUntil", { date: "2026-12-10T10:00:00Z" }],
  ]);
});

test("every key the view uses exists in the text catalogue", () => {
  const keys = ["tickets", "emptyTickets", "ticketStatus", "ticketNumber", "remainingJourneys", "validUntil", "term", "issuedAt"];
  for (const key of keys) assert.ok(Object.hasOwn(catalogue, key), key);
  for (const status of ["ISSUED", "ACTIVE", "USED_UP", "EXPIRED", "CANCELLED"]) {
    assert.ok(Object.hasOwn(catalogue, `status_${status}`), status);
  }
});

// FR-034: My tickets order. Usable tickets first, each group newest first; all shown in a scroll box.
const ticket = (id: string, status: string, issuedAt: string) => ({ id, status, issuedAt });

test("FR-034: usable tickets (issued, active) come first, each group newest first", () => {
  const ordered = orderTickets([
    ticket("used-new", "USED_UP", "2026-12-14T10:00:00Z"),
    ticket("issued-old", "ISSUED", "2026-12-10T08:00:00Z"),
    ticket("expired-old", "EXPIRED", "2026-12-01T08:00:00Z"),
    ticket("active-new", "ACTIVE", "2026-12-13T08:00:00Z"),
    ticket("cancelled-mid", "CANCELLED", "2026-12-12T08:00:00Z"),
  ]);
  assert.deepEqual(ordered.map((t) => t.id), ["active-new", "issued-old", "used-new", "cancelled-mid", "expired-old"]);
});

test("FR-034: the order is stable for equal times and does not change the input", () => {
  const input = [ticket("b", "ISSUED", "2026-12-14T10:00:00Z"), ticket("a", "ISSUED", "2026-12-14T10:00:00Z")];
  assert.deepEqual(orderTickets(input).map((t) => t.id), ["b", "a"]);
  assert.deepEqual(input.map((t) => t.id), ["b", "a"]);
});

test("FR-034: the scroll boxes are named from the catalogue and the old toggle texts are gone", () => {
  assert.equal(catalogue.allTicketsLabel, "All your tickets");
  assert.equal(catalogue.allNotificationsLabel, "All your notifications");
  assert.equal(catalogue.showAllTickets, undefined);
  assert.equal(catalogue.showFewerTickets, undefined);
});
