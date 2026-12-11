// NFR-023 / NFR-024 (MET-99, MET-100): run with `npm run test:unit` (node --test). Saved public consultation data and
// the degraded notices, without a browser.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  ConsultationUnavailable, MAX_AGE_MS, MAX_ENTRIES, STORAGE_NAME, cacheKey, consult, degradedKey, isOutage,
  isPublicConsultation, readSaved, save, type Live, type StorageLike,
} from "../../src/degraded.ts";

const catalogue: Record<string, string> = JSON.parse(readFileSync(new URL("../../src/en.json", import.meta.url), "utf8"));
const LINE = "0f1e2d3c-4b5a-4968-8776-655443322110";
const T0 = Date.UTC(2026, 11, 11, 9, 0);

function memory(): StorageLike & { raw: () => string | null } {
  const items = new Map<string, string>();
  return { getItem: (k) => items.get(k) ?? null, setItem: (k, v) => void items.set(k, v), raw: () => items.get(STORAGE_NAME) ?? null };
}
const ok = <T,>(data: T) => async (): Promise<Live<T>> => ({ data, status: 200 });
const fails = (status: number) => async (): Promise<Live<never>> => ({ status });
const unreachable = async (): Promise<Live<never>> => { throw new TypeError("Failed to fetch"); };

test("only allow-listed public consultation routes are saved", () => {
  for (const path of ["/api/core/v1/lines", `/api/core/v1/lines/${LINE}/stops`, `/api/core/v1/lines/${LINE}/schedule`, "/api/core/v1/stops",
    `/api/core/v1/stops/${LINE}/lines`, `/api/core/v1/stops/${LINE}/departures`, `/api/core/v1/trips/${LINE}`, "/api/core/v1/disruptions"]) {
    assert.ok(isPublicConsultation(path), path);
  }
  for (const path of ["/api/core/v1/auth/login", "/api/core/v1/me/profile", "/api/core/v1/me/account", "/api/core/v1/staff/disruptions",
    "/api/ticketing/v1/tickets", "/api/notifications/v1/inbox", "/api/occupancy/v1/trips/x/expected-crowding", `/api/core/v1/lines/${LINE}/stops/extra`]) {
    assert.equal(isPublicConsultation(path), false, path);
  }
});

test("private routes are never written to storage, even when asked", async () => {
  const storage = memory();
  assert.equal(save(storage, "/api/ticketing/v1/tickets", [{ id: "t" }], T0), false);
  await consult("/api/core/v1/me/profile", ok({ email: "a@example.invalid" }), { storage, now: () => T0 });
  assert.equal(storage.raw(), null);
});

test("the cache key keeps the query in a stable order and drops empty values", () => {
  assert.equal(cacheKey("/api/core/v1/lines", { limit: 200 }), "/api/core/v1/lines?limit=200");
  assert.equal(cacheKey("/x", { b: "2", a: "1", c: undefined, d: "" }), "/x?a=1&b=2");
});

test("at most 50 entries are kept, the oldest evicted, and nothing older than 24 h is returned", () => {
  const storage = memory();
  for (let i = 0; i < MAX_ENTRIES + 5; i++) save(storage, cacheKey("/api/core/v1/lines", { page: i }), i, T0 + i);
  assert.equal(Object.keys(JSON.parse(storage.raw()!)).length, MAX_ENTRIES);
  assert.equal(readSaved(storage, cacheKey("/api/core/v1/lines", { page: 0 }), T0 + 100), undefined); // evicted
  assert.equal(readSaved(storage, cacheKey("/api/core/v1/lines", { page: 54 }), T0 + 100)?.data, 54);
  assert.equal(readSaved(storage, cacheKey("/api/core/v1/lines", { page: 54 }), T0 + 54 + MAX_AGE_MS + 1), undefined);
});

test("a failure with a saved copy returns the copy and when it was saved (banner)", async () => {
  const storage = memory();
  const key = cacheKey("/api/core/v1/lines", { limit: 200 });
  assert.deepEqual(await consult(key, ok(["L1"]), { storage, now: () => T0 }), { data: ["L1"] });
  for (const load of [fails(503), fails(500), fails(504), unreachable]) {
    assert.deepEqual(await consult(key, load, { storage, now: () => T0 + 60_000 }), { data: ["L1"], savedAt: T0 });
  }
});

test("a failure without a saved copy is the existing error behind the degraded indicator", async () => {
  await assert.rejects(consult("/api/core/v1/lines", fails(503), { storage: memory() }), ConsultationUnavailable);
  await assert.rejects(consult("/api/core/v1/lines", unreachable, { storage: null }), (e: Error) => e.message === "consultError");
});

test("a success after a failure replaces the saved copy and removes the banner", async () => {
  const storage = memory();
  const key = "/api/core/v1/disruptions";
  await consult(key, ok(["old"]), { storage, now: () => T0 });
  assert.equal((await consult(key, fails(503), { storage, now: () => T0 + 1 })).savedAt, T0);
  const recovered = await consult(key, ok(["new"]), { storage, now: () => T0 + 2 });
  assert.deepEqual(recovered, { data: ["new"] }); // no savedAt: no banner
  assert.equal(readSaved(storage, key, T0 + 3)?.savedAt, T0 + 2);
});

test("a 4xx is an answer, not an outage: no saved copy, its own error", async () => {
  const storage = memory();
  const key = `/api/core/v1/trips/${LINE}?serviceDate=2026-12-11`;
  await consult(key, ok({ id: LINE }), { storage, now: () => T0 });
  await assert.rejects(consult(key, fails(404), { storage, failure: (s) => (s === 404 ? "tripNotFound" : "consultError") }),
    (e: Error) => e.message === "tripNotFound" && !(e instanceof ConsultationUnavailable));
  await assert.rejects(consult(key, fails(400), { storage }), (e: Error) => e.message === "consultError" && !(e instanceof ConsultationUnavailable));
  assert.equal(isOutage(404), false);
  assert.equal(isOutage(undefined), true);
});

test("every degraded notice has its text in the catalogue, the saved one with its time", () => {
  for (const kind of ["saved", "unavailable", "crowding", "inbox"] as const) assert.ok(catalogue[degradedKey(kind)], kind);
  assert.match(catalogue.degradedSaved!, /\{\{date/);
  assert.match(catalogue.degradedSaved!, /unavailable/i);
  assert.ok(catalogue.retry);
});
