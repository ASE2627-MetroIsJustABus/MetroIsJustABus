// FR-022 (MET-21): run with `npm run test:unit` (node --test). Profile form helpers.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { contactChanges, contactErrors, deletionProblems, deletionResultKey } from "../../src/profile.ts";

const catalogue: Record<string, string> = JSON.parse(readFileSync(new URL("../../src/en.json", import.meta.url), "utf8"));

test("FR-022: contact email and phone are checked with the API's rules before sending", () => {
  assert.deepEqual(contactErrors({ contactEmail: "alerts@example.com", phone: "+351 912 345-678" }), []);
  assert.deepEqual(contactErrors({ contactEmail: "alerts@example.com", phone: "" }), []);
  assert.deepEqual(contactErrors({ contactEmail: "not-an-email", phone: "call me" }), ["profileEmailInvalid", "profilePhoneInvalid"]);
  assert.deepEqual(contactErrors({ contactEmail: "", phone: "1".repeat(33) }), ["profileEmailInvalid", "profilePhoneInvalid"]);
  for (const key of ["profileEmailInvalid", "profilePhoneInvalid"]) assert.ok(catalogue[key], `missing text ${key}`);
});

test("A-14: only changed contact fields are sent, trimmed; identity is never in the request", () => {
  const saved = { contactEmail: "a@example.com", phone: "" };
  assert.deepEqual(contactChanges(saved, { contactEmail: " b@example.com ", phone: "" }), { contactEmail: "b@example.com" });
  assert.deepEqual(contactChanges(saved, { contactEmail: "a@example.com", phone: "123" }), { phone: "123" });
  assert.deepEqual(contactChanges(saved, saved), {});
  const body = contactChanges(saved, { contactEmail: "c@example.com", phone: "9" });
  assert.deepEqual(Object.keys(body).sort(), ["contactEmail", "phone"]);
});

test("FR-023: deletion needs the password and an explicit confirmation", () => {
  assert.deepEqual(deletionProblems("", false), ["deletePasswordRequired", "deleteConfirmRequired"]);
  assert.deepEqual(deletionProblems("secret", false), ["deleteConfirmRequired"]);
  assert.deepEqual(deletionProblems("secret", true), []);
});

test("FR-023: each answer of DELETE /me/account maps to a catalogue text, and the warning says what is kept", () => {
  assert.equal(deletionResultKey(204), "accountDeleted");
  assert.equal(deletionResultKey(400), "deletePasswordRequired");
  assert.equal(deletionResultKey(401), "deleteWrongPassword");
  assert.equal(deletionResultKey(503), "deleteFailed");
  for (const key of ["accountDeleted", "deletePasswordRequired", "deleteConfirmRequired", "deleteWrongPassword", "deleteFailed", "deleteRemoved", "deleteKept"]) {
    assert.ok(catalogue[key], `missing text ${key}`);
  }
  assert.match(catalogue.deleteKept!, /ticket/i);
  assert.match(catalogue.deleteRemoved!, /contact email/i);
});
