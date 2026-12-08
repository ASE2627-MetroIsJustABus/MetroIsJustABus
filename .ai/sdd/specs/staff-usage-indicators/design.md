# Staff Aggregated Usage & Sales Indicators — Design

**Status:** aligned with `.ai/steering/conventions.md`, `principles.md`, `DES-01` (`MET-169`), and `NFR-005` (`MET-87`).

## 1. Architectural Ownership & Data Boundaries

Per Principle 4 (`NFR-004`, `NFR-032`), each aggregated indicator is served directly by the component that owns its authoritative records:

1. **Stop-by-hour entrance boarding indicators (`apps/occupancy-service`)**
   - **Route:** `GET /api/occupancy/v1/staff/usage/stop-hours`
   - **Source table:** `boarding_observations` (`BoardingObservation`: `stop_id`, `validated_at` UTC, `attributed` boolean).
   - **SQL aggregation:** Single PostgreSQL query grouping by `(stop_id, ExtractHour("validated_at", tzinfo=ZoneInfo(OPERATING_TIMEZONE)))` with `Count("id")` and conditional `Count("id", filter=Q(attributed=...))`. No observation rows are loaded into Python memory.
   - **Timezone & DST (`NFR-033`):** `ExtractHour` evaluates in `OPERATING_TIMEZONE` (`Europe/Lisbon`), mapping both winter `08:15Z` (`WET`, `UTC+0`) and summer `07:30Z` (`WEST`, `UTC+1`) to local hour `8`.
   - **Estimation honesty (`FR-056`, `A-13`):** Includes `isEstimated: true`, `alightingTracked: false`, and `estimationNote`, and omits line/trip fields because stop-entrance validations carry no line or trip identifier.

2. **Ticket-sales indicators per ticket type (`apps/ticketing-service`)**
   - **Route:** `GET /api/ticketing/v1/staff/usage/sales`
   - **Source tables:** `ticket_types` (`TicketType`) and `tickets` (`Ticket`) joined to `purchases` (`Purchase.Status.COMPLETED`).
   - **SQL aggregation:**
     1. Load matching `TicketType` catalogue rows (`ORDER BY code, id`), optionally filtered by `ticketTypeId` and `ticketTypeStatus` (`ACTIVE` | `RETIRED`).
     2. Run a single SQL `GROUP BY (ticket_type_id, currency)` over `Ticket.objects.filter(ticket_type_id__in=type_ids, purchase__status=Purchase.Status.COMPLETED)` (with optional `issued_at__gte=start`, `issued_at__lte=end`) computing `Count("id")` and `Sum("price_cents")`.
   - **Preservation of issued terms & multi-currency safety (`FR-081`, `FR-103`):**
     - `Ticket.price_cents` (integer minor units) and `Ticket.currency` are immutable snapshots copied at purchase creation/issuance. Editing `TicketType.price_cents` or `TicketType.currency` later, or retiring the `TicketType`, never alters historical revenue.
     - Grouping by `(ticket_type_id, Ticket.currency)` ensures that if a `TicketType`'s currency was ever changed across historical sales, minor units of different currencies are emitted as distinct rows (`currentPriceCents` set to `ticket_type.price_cents` only when `row.currency == ticket_type.currency`, else `null`) and summed separately in `totals.revenueByCurrency`.
     - `TicketType` rows with zero matching sales in the requested period emit a single zero-sale entry (`ticketsSold: 0`, `grossRevenueCents: 0`, `currency: ticket_type.currency`, `currentPriceCents: ticket_type.price_cents`).

## 2. Query Validation & Period Metadata

Both endpoints enforce `permission_classes = [IsStaff]` and validate query parameters through dedicated DRF serializers:

- **`from` / `to`:** Optional ISO-8601 timestamps. Naive timestamps (if supplied without offset) are rejected or normalized only when timezone-aware; explicit validation requires timezone awareness, `1900 <= year <= 9998` (preventing timezone-shift `OverflowError` near `datetime.min`/`datetime.max`), and `to >= from` when both bounds are given (`400 VALIDATION_ERROR` otherwise).
- **Explicit grouping & period envelope (`FR-083` criterion 2):**
  - Stop-hours response declares `"grouping": ["stopId", "hour"]` and `"period": {"basis": "ALL_TIME" | "PERIOD", "from": "<UTC Z>" | null, "to": "<UTC Z>" | null}`.
  - Sales response declares `"grouping": ["ticketTypeId", "currency"]` and `"period": {"basis": "ALL_TIME" | "PERIOD", "from": "<UTC Z>" | null, "to": "<UTC Z>" | null}`.

## 3. Database, Contract & Deployment Impact

- **Migrations:** None. Both queries read existing indexed/constrained columns on `boarding_observations`, `ticket_types`, `tickets`, and `purchases`.
- **Contracts (`NFR-006`):** Purely additive `GET` paths in `contracts/openapi/occupancy.v1.json` and `contracts/openapi/ticketing.v1.json`, regenerated via `contracts/generate_openapi.py`. Existing v1 consumers remain unaffected.
