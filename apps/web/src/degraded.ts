// NFR-023 / NFR-024 (MET-99, MET-100): keep consultation usable while core is unreachable. Pure (no React, no DOM),
// so `node --test` imports it. Only public consultation answers are ever saved; nothing private is.

export const STORAGE_NAME = "metro.consultation.v1";
export const MAX_ENTRIES = 50;
export const MAX_AGE_MS = 24 * 60 * 60 * 1000;
// While saved data is shown, the query tries the live source again at this interval (and on the Retry button).
export const RECOVERY_POLL_MS = 30_000;

const UUID = "[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}";
// FR-024 public consultation routes of core. Anything else (auth, me/*, tickets, notifications, staff) is never saved.
const PUBLIC_ROUTES = [
  "/api/core/v1/lines",
  `/api/core/v1/lines/${UUID}/stops`,
  `/api/core/v1/lines/${UUID}/schedule`,
  "/api/core/v1/stops",
  `/api/core/v1/stops/${UUID}/lines`,
  `/api/core/v1/stops/${UUID}/departures`,
  `/api/core/v1/trips/${UUID}`,
  "/api/core/v1/disruptions",
].map((route) => new RegExp(`^${route}$`));

export function isPublicConsultation(path: string): boolean {
  return PUBLIC_ROUTES.some((route) => route.test(path));
}

// The cache key: the route plus its query, with the query in a stable order.
export function cacheKey(path: string, query: Record<string, unknown> = {}): string {
  const params = Object.entries(query)
    .filter(([, value]) => value !== undefined && value !== null && value !== "")
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([name, value]) => `${encodeURIComponent(name)}=${encodeURIComponent(String(value))}`);
  return params.length ? `${path}?${params.join("&")}` : path;
}

export type StorageLike = Pick<Storage, "getItem" | "setItem">;
export type Saved<T> = { data: T; savedAt: number };
type Entries = Record<string, Saved<unknown>>;

function read(storage: StorageLike): Entries {
  try {
    const parsed: unknown = JSON.parse(storage.getItem(STORAGE_NAME) ?? "{}");
    return parsed && typeof parsed === "object" ? (parsed as Entries) : {};
  } catch {
    return {}; // unreadable or foreign content: start again
  }
}

export function readSaved<T>(storage: StorageLike, key: string, now: number): Saved<T> | undefined {
  const entry = read(storage)[key];
  if (!entry || typeof entry.savedAt !== "number" || now - entry.savedAt > MAX_AGE_MS) return undefined;
  return entry as Saved<T>;
}

// Saves one answer when its route is public; drops entries older than 24 h and keeps the newest 50.
export function save(storage: StorageLike, key: string, data: unknown, now: number): boolean {
  if (!isPublicConsultation(key.split("?", 1)[0]!)) return false;
  const entries = read(storage);
  entries[key] = { data, savedAt: now };
  const kept = Object.entries(entries)
    .filter(([, entry]) => typeof entry?.savedAt === "number" && now - entry.savedAt <= MAX_AGE_MS)
    .sort(([, a], [, b]) => b.savedAt - a.savedAt)
    .slice(0, MAX_ENTRIES);
  try {
    storage.setItem(STORAGE_NAME, JSON.stringify(Object.fromEntries(kept)));
    return true;
  } catch {
    return false; // storage full or blocked: live data still shows, it is just not saved
  }
}

// A failure that means "the source is unreachable": a network error or timeout (no status) or a 5xx. A 4xx is an
// answer about the request (not found, invalid) and is shown as such, never replaced by saved data.
export function isOutage(status: number | undefined): boolean {
  return status === undefined || status === 0 || status >= 500;
}

// Thrown when the source is unreachable and nothing is saved: the screen shows the error behind the degraded icon.
export class ConsultationUnavailable extends Error {
  constructor() {
    super("consultError");
    this.name = "ConsultationUnavailable";
  }
}

export type Live<T> = { data?: T; status: number };
export type Consulted<T> = { data: T; savedAt?: number }; // savedAt is set only when the data is a saved copy

export type ConsultOptions = {
  storage?: StorageLike | null;
  now?: () => number;
  failure?: (status: number) => string; // error key for a non-outage failure (4xx)
};

function defaultStorage(): StorageLike | null {
  try {
    return typeof localStorage === "undefined" ? null : localStorage;
  } catch {
    return null;
  }
}

export async function consult<T>(key: string, load: () => Promise<Live<T>>, options: ConsultOptions = {}): Promise<Consulted<T>> {
  const storage = options.storage === undefined ? defaultStorage() : options.storage;
  const now = options.now ?? Date.now;
  let status: number | undefined;
  try {
    const live = await load();
    if (live.data !== undefined) {
      if (storage) save(storage, key, live.data, now());
      return { data: live.data };
    }
    status = live.status;
  } catch {
    status = undefined; // network error, abort or timeout
  }
  if (!isOutage(status)) throw new Error(options.failure?.(status!) ?? "consultError");
  const saved = storage ? readSaved<T>(storage, key, now()) : undefined;
  if (saved) return { data: saved.data, savedAt: saved.savedAt };
  throw new ConsultationUnavailable();
}

// NFR-024: the text key of each degraded notice.
export type DegradedKind = "saved" | "unavailable" | "crowding" | "inbox";
export function degradedKey(kind: DegradedKind): string {
  return { saved: "degradedSaved", unavailable: "consultError", crowding: "crowdingUnavailable", inbox: "stale" }[kind];
}
