// NFR-012 (.ai/sdd/specs/call-timeouts/design.md, call #7): every API request from the browser is aborted after
// 15 s. This is longer than nginx's 10 s proxy timeout, so a slow backend normally ends as nginx's JSON 504 first.
export const REQUEST_TIMEOUT_MS = 15_000;

// Returns a fetch for openapi-fetch that aborts on the caller's signal (React Query cancellation) or the timeout.
export function fetchWithTimeout(
  timeoutMs: number = REQUEST_TIMEOUT_MS,
  baseFetch: (input: Request, init?: RequestInit) => Promise<Response> = (input, init) => globalThis.fetch(input, init),
): (request: Request) => Promise<Response> {
  return (request) => baseFetch(request, { signal: AbortSignal.any([request.signal, AbortSignal.timeout(timeoutMs)]) });
}
