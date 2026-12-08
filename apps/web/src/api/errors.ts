// NFR-063: the UI shows only its own plain-language texts for errors, never a raw response body, status line or
// stack. API failures are reduced to a translation key here; anything unknown becomes the generic "error" text.
export type ErrorKey = "error" | "unauthorized" | "duplicateAccount";

export function errorKey(status: number): ErrorKey {
  return status === 401 ? "unauthorized" : status === 409 ? "duplicateAccount" : "error";
}

// The translation key to show for a failed request. Only own keys of the catalogue are accepted, so an
// exception message (e.g. "Failed to fetch", "TimeoutError", or "constructor") is never shown or looked up.
export function messageKey(error: unknown, catalogue: Record<string, unknown>): string {
  const key = error instanceof Error ? error.message : "";
  return Object.hasOwn(catalogue, key) ? key : "error";
}
