// FR-009 (MET-13): run with `npm run test:unit` (node --test). Trip-screen helpers.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { crowdingKey, departureState, parseView, viewHash } from "../../src/consultation.ts";

const catalogue: Record<string, string> = JSON.parse(readFileSync(new URL("../../src/en.json", import.meta.url), "utf8"));
const TRIP = "0f1e2d3c-4b5a-4968-8776-655443322110";

test("A-11: crowding is a coarse label, 'not available' or 'out of date', never a number", () => {
  assert.equal(crowdingKey({ expectedCrowding: "LOW" }), "crowding_LOW");
  assert.equal(crowdingKey({ expectedCrowding: "MEDIUM" }), "crowding_MEDIUM");
  assert.equal(crowdingKey({ expectedCrowding: "HIGH" }), "crowding_HIGH");
  assert.equal(crowdingKey({ expectedCrowding: "UNKNOWN" }), "crowding_UNKNOWN");
  assert.equal(crowdingKey({ expectedCrowding: "STALE" }), "crowding_STALE");
  assert.equal(crowdingKey("error"), "crowdingUnavailable"); // NFR-024: the trip still shows
  for (const key of ["crowding_LOW", "crowding_MEDIUM", "crowding_HIGH", "crowding_UNKNOWN", "crowding_STALE", "crowdingUnavailable", "crowdingTitle"]) {
    assert.ok(catalogue[key], `missing text ${key}`);
    assert.doesNotMatch(catalogue[key]!, /\d/, `${key} must not contain a number`);
  }
  assert.match(catalogue.crowdingTitle!, /estimate/i);
});

test("FR-009: a trip screen has an address with the trip and the service date", () => {
  const view = { name: "trip", id: TRIP, date: "2026-12-10" } as const;
  assert.equal(viewHash(view), `#/trips/${TRIP}?date=2026-12-10`);
  assert.deepEqual(parseView(viewHash(view)), view);
  assert.deepEqual(parseView(`#/trips/${TRIP}`), { name: "trip", id: TRIP });
  assert.deepEqual(parseView(`#/trips/${TRIP}?date=10-12-2026`), { name: "trip", id: TRIP });
  assert.deepEqual(parseView("#/trips/not-a-uuid"), { name: "lines" });
});

test("FR-011: the trip status uses the same helper as the departure board", () => {
  assert.deepEqual(departureState({ operationalStatus: "DELAYED", delayMinutes: 7, disruptions: [{}] }), { key: "trip_DELAYED", count: 7, disrupted: true });
});
