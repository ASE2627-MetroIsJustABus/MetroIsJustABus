// NFR-012: run with `npm run test:unit` (node --test). Not a Playwright spec (the browser image runs *.spec.ts).
import { test } from "node:test";
import assert from "node:assert/strict";
import { fetchWithTimeout, REQUEST_TIMEOUT_MS } from "../../src/api/timeout.ts";

// A dependency that never answers: settles only when the request is aborted.
function hangingFetch(calls: RequestInit[]) {
  return (_input: Request, init?: RequestInit) => {
    if (init) calls.push(init);
    return new Promise<Response>((_resolve, reject) => {
      init?.signal?.addEventListener("abort", () => reject(init.signal?.reason));
    });
  };
}

test("the default timeout is 15 s, above nginx's 10 s proxy read timeout", () => {
  assert.equal(REQUEST_TIMEOUT_MS, 15_000);
});

test("a request that gets no answer is aborted with a TimeoutError after the timeout", async () => {
  const calls: RequestInit[] = [];
  const started = Date.now();
  await assert.rejects(
    fetchWithTimeout(50, hangingFetch(calls))(new Request("http://web.test/api/core/v1/lines")),
    (error: unknown) => error instanceof DOMException && error.name === "TimeoutError",
  );
  assert.ok(Date.now() - started < 2_000);
  assert.equal(calls.length, 1);
});

test("the caller's own signal still cancels the request before the timeout", async () => {
  const caller = new AbortController();
  const pending = fetchWithTimeout(60_000, hangingFetch([]))(
    new Request("http://web.test/api/notifications/v1/inbox", { signal: caller.signal }),
  );
  caller.abort();
  await assert.rejects(pending, (error: unknown) => error instanceof DOMException && error.name === "AbortError");
});

test("a fast answer is returned unchanged", async () => {
  const ok = new Response("{}", { status: 200 });
  const response = await fetchWithTimeout(50, async () => ok)(new Request("http://web.test/api/ticketing/v1/ticket-types"));
  assert.equal(response, ok);
});
