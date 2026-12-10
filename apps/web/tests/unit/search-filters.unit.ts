// FR-008 / FR-014 (MET-12, MET-18): run with `npm run test:unit` (node --test). Search and disruption-filter helpers.
import { test } from "node:test";
import assert from "node:assert/strict";
import { disruptionQuery, parseView, searchResults, viewHash, zonedDayStart } from "../../src/consultation.ts";

const LINE = "0f1e2d3c-4b5a-4968-8776-655443322110";
const STOP = "1a2b3c4d-5e6f-4071-8293-a4b5c6d7e8f9";

test("NFR-033: a Lisbon calendar day starts at its local midnight, in UTC", () => {
  assert.equal(zonedDayStart("2026-12-10"), "2026-12-10T00:00:00.000Z"); // winter: UTC+0
  assert.equal(zonedDayStart("2027-07-01"), "2027-06-30T23:00:00.000Z"); // summer: UTC+1
  assert.equal(zonedDayStart("2027-03-28"), "2027-03-28T00:00:00.000Z"); // the day summer time starts
});

test("FR-014: filters become one API query; every entity filter must match (match=all)", () => {
  assert.deepEqual(disruptionQuery({}), { status: "ACTIVE", match: "all", limit: 200 });
  assert.deepEqual(disruptionQuery({ status: "PLANNED", line: LINE, stop: STOP, from: "2026-12-10", to: "2026-12-11" }), {
    status: "PLANNED", lineId: LINE, stopId: STOP, match: "all", limit: 200,
    periodFrom: "2026-12-10T00:00:00.000Z", periodTo: "2026-12-12T00:00:00.000Z",
  });
  // A period given the wrong way round is read in order, never sent reversed.
  const reversed = disruptionQuery({ from: "2026-12-11", to: "2026-12-10" });
  assert.equal(reversed.periodFrom, "2026-12-10T00:00:00.000Z");
  assert.equal(reversed.periodTo, "2026-12-12T00:00:00.000Z");
  assert.deepEqual(Object.keys(disruptionQuery({ from: "2026-12-10" })).sort(), ["limit", "match", "periodFrom", "status"]);
});

test("FR-014: a filtered disruptions view has an address that round-trips; bad values are dropped", () => {
  const view = { name: "disruptions", filters: { status: "PLANNED", line: LINE, stop: STOP, from: "2026-12-10", to: "2026-12-11" } } as const;
  assert.deepEqual(parseView(viewHash(view)), view);
  assert.deepEqual(parseView("#/disruptions"), { name: "disruptions" });
  assert.deepEqual(parseView("#/disruptions?line=nope&from=10-12-2026&status=NOW&x=1"), { name: "disruptions" });
});

test("FR-008: lines and stops come back as one typed, labelled list", () => {
  const results = searchResults(
    [{ id: LINE, code: "L1", name: "Central" }],
    [{ id: STOP, code: "S-CEN", name: "Central Station" }],
  );
  assert.deepEqual(results, [
    { type: "line", id: LINE, code: "L1", name: "Central", href: `#/lines/${LINE}` },
    { type: "stop", id: STOP, code: "S-CEN", name: "Central Station", href: `#/stops/${STOP}` },
  ]);
  assert.deepEqual(searchResults([], []), []);
});
