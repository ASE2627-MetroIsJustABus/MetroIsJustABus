// FR-024 (MET-23): run with `npm run test:unit` (node --test). Pure helpers of the public consultation screens.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { OPERATING_ZONE, defaultWindow, departureState, localDate, localTime, parseView, viewHash } from "../../src/consultation.ts";

const catalogue: Record<string, string> = JSON.parse(readFileSync(new URL("../../src/en.json", import.meta.url), "utf8"));

test("NFR-033: dates and times are read in the operating time zone, not the browser's", () => {
  assert.equal(OPERATING_ZONE, "Europe/Lisbon");
  // 23:30 UTC on 31 March 2027 is already 1 April in Lisbon (summer time, UTC+1).
  const late = new Date("2027-03-31T23:30:00Z");
  assert.equal(localDate(late), "2027-04-01");
  assert.equal(localTime(late), "00:30");
  // Winter: Lisbon equals UTC.
  assert.equal(localTime(new Date("2026-12-10T08:05:00Z")), "08:05");
});

test("FR-005/FR-007: the default departure window starts now and lasts two hours, never past midnight", () => {
  assert.deepEqual(defaultWindow(new Date("2026-12-10T08:05:00Z")), { serviceDate: "2026-12-10", fromTime: "08:05", toTime: "10:05" });
  assert.deepEqual(defaultWindow(new Date("2026-12-10T22:40:00Z")), { serviceDate: "2026-12-10", fromTime: "22:40", toTime: "23:59" });
});

test("FR-011/FR-013: a departure's status, delay and disruption mark come only from the API fields", () => {
  const base = { operationalStatus: "ON_TIME" as const, delayMinutes: null, disruptions: [] };
  assert.deepEqual(departureState(base), { key: "trip_ON_TIME", count: 0, disrupted: false });
  assert.deepEqual(departureState({ ...base, operationalStatus: "DELAYED", delayMinutes: 7 }), { key: "trip_DELAYED", count: 7, disrupted: false });
  assert.deepEqual(departureState({ ...base, operationalStatus: "CANCELLED", disruptions: [{}] }), { key: "trip_CANCELLED", count: 0, disrupted: true });
  assert.deepEqual(departureState({ ...base, operationalStatus: "DIVERTED" }), { key: "trip_DIVERTED", count: 0, disrupted: false });
  for (const status of ["ON_TIME", "DELAYED", "CANCELLED", "DIVERTED"]) assert.ok(catalogue[`trip_${status}`], `missing text trip_${status}`);
});

test("FR-024: every view has a stable address, and unknown addresses fall back to the network list", () => {
  const id = "0f1e2d3c-4b5a-4968-8776-655443322110";
  for (const view of [{ name: "lines" }, { name: "line", id }, { name: "stops" }, { name: "stop", id }, { name: "disruptions" }, { name: "account" }] as const) {
    assert.deepEqual(parseView(viewHash(view)), view);
  }
  assert.deepEqual(parseView(""), { name: "lines" });
  assert.deepEqual(parseView("#/lines/not-a-uuid"), { name: "lines" });
  assert.deepEqual(parseView("#/elsewhere"), { name: "lines" });
});
