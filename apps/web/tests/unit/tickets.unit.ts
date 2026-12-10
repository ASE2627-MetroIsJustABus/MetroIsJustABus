// FR-034 / E2E-02 (MET-179): run with `npm run test:unit` (node --test). Pure helpers of the My tickets view.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { formatAmount, ticketFacts, termEntries } from "../../src/tickets.ts";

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
