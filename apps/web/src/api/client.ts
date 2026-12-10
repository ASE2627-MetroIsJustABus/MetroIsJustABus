import createClient, { type Middleware } from "openapi-fetch";
import type { paths as CorePaths, components as CoreComponents } from "./generated/core";
import type { paths as TicketPaths } from "./generated/ticketing";
import type { paths as NotificationPaths } from "./generated/notification";
import type { paths as OccupancyPaths } from "./generated/occupancy";
import { fetchWithTimeout } from "./timeout";

export type Session = CoreComponents["schemas"]["LoginResponse"];

// randomUUID requires a secure context; getRandomValues is also available on
// the isolated HTTP demo origin. Preserve RFC 9562 v4 version/variant bits.
export function requestId(): string {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6]! & 15) | 64;
  bytes[8] = (bytes[8]! & 63) | 128;
  const hex = [...bytes].map((byte) => byte.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

// The same typed transport is used for every application. Credentials remain
// in this closure/React memory; no token or private response is persisted.
export function clients(token?: string) {
  const middleware: Middleware = {
    onRequest({ request }) {
      request.headers.set("X-Correlation-Id", requestId());
      if (token) request.headers.set("Authorization", `Bearer ${token}`);
      return request;
    },
  };
  const fetch = fetchWithTimeout();
  const core = createClient<CorePaths>({ fetch });
  const ticketing = createClient<TicketPaths>({ fetch });
  const notification = createClient<NotificationPaths>({ fetch });
  const occupancy = createClient<OccupancyPaths>({ fetch });
  core.use(middleware); ticketing.use(middleware); notification.use(middleware); occupancy.use(middleware);
  return { core, ticketing, notification, occupancy };
}

export { errorKey } from "./errors";
