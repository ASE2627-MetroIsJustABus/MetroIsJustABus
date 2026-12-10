// FR-024 (MET-23): pure helpers of the public consultation screens. No React, so `node --test` can import them.

// NFR-033: storage and the API use UTC; the network is shown in its operating time zone (tech-stack.md).
export const OPERATING_ZONE = "Europe/Lisbon";

function parts(now: Date, options: Intl.DateTimeFormatOptions): Record<string, string> {
  const formatted = new Intl.DateTimeFormat("en-GB", { timeZone: OPERATING_ZONE, hourCycle: "h23", ...options }).formatToParts(now);
  return Object.fromEntries(formatted.map(({ type, value }) => [type, value]));
}

// The calendar date in the operating time zone, as the API's serviceDate (YYYY-MM-DD).
export function localDate(now: Date): string {
  const p = parts(now, { year: "numeric", month: "2-digit", day: "2-digit" });
  return `${p.year}-${p.month}-${p.day}`;
}

// The wall-clock time in the operating time zone, as the API's fromTime/toTime (HH:MM).
export function localTime(now: Date): string {
  const p = parts(now, { hour: "2-digit", minute: "2-digit" });
  return `${p.hour}:${p.minute}`;
}

export type DepartureWindow = { serviceDate: string; fromTime: string; toTime: string };

// FR-005/FR-007: today, from now, for two hours; a window never crosses midnight (the API filters one service day).
export function defaultWindow(now: Date): DepartureWindow {
  const from = localTime(now);
  const [hours, minutes] = from.split(":").map(Number) as [number, number];
  const end = Math.min(hours * 60 + minutes + 120, 23 * 60 + 59);
  const to = `${String(Math.floor(end / 60)).padStart(2, "0")}:${String(end % 60).padStart(2, "0")}`;
  return { serviceDate: localDate(now), fromTime: from, toTime: to };
}

export type OperationalStatus = "ON_TIME" | "DELAYED" | "CANCELLED" | "DIVERTED";

// FR-011/FR-013: the departure board shows the operational status and delay exactly as the API reports them.
export function departureState(item: { operationalStatus: OperationalStatus; delayMinutes: number | null; disruptions: unknown[] }) {
  return {
    key: `trip_${item.operationalStatus}` as const,
    count: item.operationalStatus === "DELAYED" ? (item.delayMinutes ?? 0) : 0,
    disrupted: item.disruptions.length > 0,
  };
}

// FR-014: disruption filters. Dates are calendar days in the operating time zone (YYYY-MM-DD).
export type DisruptionFilters = { status?: "ACTIVE" | "PLANNED"; line?: string; stop?: string; from?: string; to?: string };

// Views have a hash address so a visitor can share or reload any screen (no account, no server routing).
export type View =
  | { name: "lines" }
  | { name: "line"; id: string }
  | { name: "stops" }
  | { name: "stop"; id: string }
  | { name: "disruptions"; filters?: DisruptionFilters }
  | { name: "trip"; id: string; date?: string }
  | { name: "account" };

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const DAY = /^\d{4}-\d{2}-\d{2}$/;
const FILTER_KEYS = ["status", "line", "stop", "from", "to"] as const;

export function viewHash(view: View): string {
  if (view.name === "line") return `#/lines/${view.id}`;
  if (view.name === "stop") return `#/stops/${view.id}`;
  if (view.name === "trip") return view.date ? `#/trips/${view.id}?date=${view.date}` : `#/trips/${view.id}`;
  if (view.name === "disruptions" && view.filters) {
    const query = new URLSearchParams();
    for (const key of FILTER_KEYS) { const value = view.filters[key]; if (value) query.set(key, value); }
    const text = query.toString();
    return text ? `#/disruptions?${text}` : "#/disruptions";
  }
  return `#/${view.name}`;
}

function parseFilters(text: string): DisruptionFilters | undefined {
  const query = new URLSearchParams(text);
  const filters: DisruptionFilters = {};
  const status = query.get("status");
  if (status === "ACTIVE" || status === "PLANNED") filters.status = status;
  for (const key of ["line", "stop"] as const) { const value = query.get(key); if (value && UUID.test(value)) filters[key] = value; }
  for (const key of ["from", "to"] as const) { const value = query.get(key); if (value && DAY.test(value)) filters[key] = value; }
  return Object.keys(filters).length ? filters : undefined;
}

export function parseView(hash: string): View {
  const [path = "", text = ""] = hash.replace(/^#\/?/, "").split("?", 2);
  const [section, id] = path.split("/");
  if (section === "lines" && id && UUID.test(id)) return { name: "line", id };
  if (section === "stops" && id && UUID.test(id)) return { name: "stop", id };
  if (section === "trips" && id && UUID.test(id)) {
    const date = new URLSearchParams(text).get("date");
    return date && DAY.test(date) ? { name: "trip", id, date } : { name: "trip", id };
  }
  if (!id && section === "disruptions") {
    const filters = parseFilters(text);
    return filters ? { name: "disruptions", filters } : { name: "disruptions" };
  }
  if (!id && (section === "stops" || section === "account")) return { name: section };
  return { name: "lines" };
}

// The UTC instant at which a calendar day starts in the operating time zone (NFR-033).
export function zonedDayStart(day: string): string {
  const [y, m, d] = day.split("-").map(Number) as [number, number, number];
  const guess = Date.UTC(y, m - 1, d);
  const offset = (at: number) => {
    const p = Object.fromEntries(new Intl.DateTimeFormat("en-GB", { timeZone: OPERATING_ZONE, hourCycle: "h23",
      year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" })
      .formatToParts(new Date(at)).map(({ type, value }) => [type, value]));
    return Date.UTC(Number(p.year), Number(p.month) - 1, Number(p.day), Number(p.hour), Number(p.minute), Number(p.second)) - at;
  };
  const first = guess - offset(guess);
  return new Date(guess - offset(first)).toISOString();
}

function nextDay(day: string): string {
  const [y, m, d] = day.split("-").map(Number) as [number, number, number];
  return new Date(Date.UTC(y, m - 1, d + 1)).toISOString().slice(0, 10);
}

// FR-014: one query. match=all makes line, stop and period narrow each other; the period covers whole local days.
export function disruptionQuery(filters: DisruptionFilters) {
  const query: { status: "ACTIVE" | "PLANNED"; match: "all"; limit: number; lineId?: string; stopId?: string; periodFrom?: string; periodTo?: string } =
    { status: filters.status ?? "ACTIVE", match: "all", limit: 200 };
  if (filters.line) query.lineId = filters.line;
  if (filters.stop) query.stopId = filters.stop;
  // Sorted, so a range typed the wrong way round is still sent in order.
  const days = [filters.from, filters.to].filter((d): d is string => !!d).sort();
  if (filters.from) query.periodFrom = zonedDayStart(days[0]!);
  if (filters.to) query.periodTo = zonedDayStart(nextDay(days[days.length - 1]!));
  return query;
}

// FR-008: lines and stops found by one search, labelled by type and linked to their screens.
export type SearchResult = { type: "line" | "stop"; id: string; code: string; name: string; href: string };

export function searchResults(lines: { id: string; code: string; name: string }[], stops: { id: string; code: string; name: string }[]): SearchResult[] {
  return [
    ...lines.map(({ id, code, name }) => ({ type: "line" as const, id, code, name, href: viewHash({ name: "line", id }) })),
    ...stops.map(({ id, code, name }) => ({ type: "stop" as const, id, code, name, href: viewHash({ name: "stop", id }) })),
  ];
}

// FR-009 / A-11: the public expected crowding is a coarse level or a status, shown as a label, never as a number.
export type Crowding = { expectedCrowding: "LOW" | "MEDIUM" | "HIGH" | "UNKNOWN" | "STALE" };

export function crowdingKey(result: Crowding | "error"): string {
  return result === "error" ? "crowdingUnavailable" : `crowding_${result.expectedCrowding}`;
}
