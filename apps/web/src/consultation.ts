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

// Views have a hash address so a visitor can share or reload any screen (no account, no server routing).
export type View =
  | { name: "lines" }
  | { name: "line"; id: string }
  | { name: "stops" }
  | { name: "stop"; id: string }
  | { name: "disruptions" }
  | { name: "account" };

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

export function viewHash(view: View): string {
  if (view.name === "line") return `#/lines/${view.id}`;
  if (view.name === "stop") return `#/stops/${view.id}`;
  return `#/${view.name}`;
}

export function parseView(hash: string): View {
  const [section, id] = hash.replace(/^#\/?/, "").split("/");
  if (section === "lines" && id && UUID.test(id)) return { name: "line", id };
  if (section === "stops" && id && UUID.test(id)) return { name: "stop", id };
  if (!id && (section === "stops" || section === "disruptions" || section === "account")) return { name: section };
  return { name: "lines" };
}
