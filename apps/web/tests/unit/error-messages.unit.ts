// NFR-063: run with `npm run test:unit` (node --test). The UI maps API errors to its own plain-language texts.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { errorKey, messageKey } from "../../src/api/errors.ts";

const catalogue: Record<string, string> = JSON.parse(readFileSync(new URL("../../src/en.json", import.meta.url), "utf8"));

test("HTTP statuses map to plain-language keys that exist in the catalogue", () => {
  assert.equal(errorKey(401), "unauthorized");
  assert.equal(errorKey(409), "duplicateAccount");
  for (const status of [400, 403, 404, 422, 429, 500, 502, 503, 504]) assert.equal(errorKey(status), "error");
  for (const key of ["error", "unauthorized", "duplicateAccount", "stale"]) {
    assert.ok(Object.hasOwn(catalogue, key), key);
    assert.doesNotMatch(catalogue[key]!, /Traceback|Exception|HTTP\/|\d{3} |stack/i);
  }
});

test("a known key thrown by the app is shown as its text key", () => {
  assert.equal(messageKey(new Error(errorKey(401)), catalogue), "unauthorized");
});

test("raw technical messages are never shown: they fall back to the generic text", () => {
  for (const raw of [
    "Failed to fetch",
    "The operation was aborted due to timeout",
    '{"error":{"code":"INTERNAL_ERROR"}}',
    "TypeError: Cannot read properties of undefined",
    "constructor",
    "toString",
    "__proto__",
  ]) {
    assert.equal(messageKey(new Error(raw), catalogue), "error", raw);
  }
  assert.equal(messageKey("not an Error", catalogue), "error");
  assert.equal(messageKey(new DOMException("signal timed out", "TimeoutError"), catalogue), "error");
});
