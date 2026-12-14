// FR-034 / E2E-02 (MET-179): pure helpers of the My tickets view. No React, so `node --test` can import them.

// Money arrives as an integer in minor units (conventions: never float). Two decimals, no rounding.
export function formatAmount(cents: number): string {
  const sign = cents < 0 ? "-" : "";
  const minor = Math.abs(Math.trunc(cents));
  return `${sign}${Math.trunc(minor / 100)}.${String(minor % 100).padStart(2, "0")}`;
}

// The issued terms snapshot (FR-081) is a JSON object whose keys belong to the ticket-type feature. Show each key and
// value as given, sorted, so the view never hides or reinterprets a term. Anything that is not an object shows nothing.
export function termEntries(terms: unknown): [string, string][] {
  if (!terms || typeof terms !== "object" || Array.isArray(terms)) return [];
  return Object.entries(terms as Record<string, unknown>)
    .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))
    .map(([key, value]) => [key, typeof value === "string" ? value : JSON.stringify(value)]);
}

export type Fact = ["remainingJourneys", { count: number }] | ["validUntil", { date: string }];

// Optional entitlement facts, only when the API returns them (null means "not applicable").
export function ticketFacts(ticket: { remainingJourneys: number | null; validUntil: string | null }): Fact[] {
  const facts: Fact[] = [];
  if (ticket.remainingJourneys !== null) facts.push(["remainingJourneys", { count: ticket.remainingJourneys }]);
  if (ticket.validUntil !== null) facts.push(["validUntil", { date: ticket.validUntil }]);
  return facts;
}

// FR-034: My tickets shows usable tickets first (they can still be validated), each group newest first.
const USABLE = new Set(["ISSUED", "ACTIVE"]);

export function orderTickets<T extends { status: string; issuedAt: string }>(tickets: readonly T[]): T[] {
  const time = (ticket: T) => Date.parse(ticket.issuedAt) || 0;
  // Array.prototype.sort is stable, so tickets with the same group and time keep the API's order.
  return [...tickets].sort((a, b) => Number(USABLE.has(b.status)) - Number(USABLE.has(a.status)) || time(b) - time(a));
}
