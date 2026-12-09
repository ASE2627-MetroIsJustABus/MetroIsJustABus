# Staff Aggregated Usage & Sales Indicators — Requirements

**Status:** aligned with confirmed `(A)` refinement for `MET-68`, `A-03` (`MET-156`), `A-07` (`MET-160`), `A-13` (`MET-166`), and `DES-01` (`MET-169`).
**Components:** `apps/occupancy-service` (boarding aggregates) and `apps/ticketing-service` (ticket-sales aggregates)
**Sources:** Requirements Specification v0.2 (`FR-083`, `FR-081`, `FR-101`, `FR-103`, `FR-056`, `NFR-004`, `NFR-006`, `NFR-032`, `NFR-033`, `NFR-050`, `NFR-055`, `NFR-063`, `NFR-087`), steering files in `.ai/steering/`.

## 1. Feature description

> As an **operational staff member**, I need aggregated usage and sales indicators — specifically entrance boardings grouped by stop and local operating hour, and completed ticket sales grouped by ticket type and currency — that reconcile deterministically with underlying activity datasets and explicitly identify their period, grouping, and estimation boundaries.

### Confirmed `(A)` assumption & scope boundaries (`MET-68`, `Principle 11`, `Principle 12`)
- **Single-owner component split (`NFR-004`, `NFR-032`):**
  - `apps/occupancy-service` owns entrance boarding observations (`BoardingObservation`) and exposes `GET /api/occupancy/v1/staff/usage/stop-hours`.
  - `apps/ticketing-service` owns `TicketType`, `Purchase`, and `Ticket` and exposes `GET /api/ticketing/v1/staff/usage/sales`.
  - Neither service reads the other's database; no cross-service tables or synthetic events are introduced.
- **No fabricated line/trip validation facts (`A-13`, `FR-056`):** Stop-by-hour boarding aggregates count anonymized stop-entrance observations (`TicketValidated`) and break down attributed vs. unattributed observations while marking figures as estimates (`isEstimated: true`, `alightingTracked: false`). They never invent per-line or per-trip validation facts on stop-level entrance counts.
- **Immutable historical sales terms (`FR-081`, `FR-103`):** Ticket-sales aggregates count issued `Ticket` rows backed by `Purchase.Status.COMPLETED` (`PENDING` and `FAILED` purchases are excluded) within an optional inclusive `[from, to]` `Ticket.issued_at` window. Revenue sums the frozen minor-unit `Ticket.price_cents` grouped by `Ticket.currency` so later `TicketType` price/currency edits or retirement never alter historical revenue. `ACTIVE` and `RETIRED` ticket types with zero sales in the selected window are included with `ticketsSold = 0` and `grossRevenueCents = 0`.
- **Deferred UI boundary:** Matching `MET-43` (`FR-052`) and `MET-65` (`FR-080`), this slice delivers the backend APIs, OpenAPI v1 contracts, and automated reconciliation tests; staff UI views in `apps/web` remain deferred.

## 2. Functional requirements & rules

| ID | Requirement | Source | Pri | Linear |
|---|---|---|---|---|
| SUI-REQ-01 | Expose `GET /api/occupancy/v1/staff/usage/stop-hours` (`IsStaff`) returning accepted entrance boardings grouped in SQL by `(stop_id, local_hour)` in `OPERATING_TIMEZONE` (`Europe/Lisbon`, `0..23`), optionally filtered by inclusive `[from, to]` (`validated_at`) and `stopId`, with `boardings`, `attributedBoardings`, `unattributedBoardings`, dataset `totals`, `grouping: ["stopId", "hour"]`, `period`, and `FR-056` estimation metadata | FR-083, FR-056, FR-101, NFR-033, A-03, A-13 | S | MET-68 |
| SUI-REQ-02 | Expose `GET /api/ticketing/v1/staff/usage/sales` (`IsStaff`) returning completed ticket sales grouped in SQL by `(ticket_type_id, currency)`, optionally filtered by inclusive `[from, to]` (`Ticket.issued_at`), `ticketTypeId`, and `ticketTypeStatus` (`ACTIVE` \| `RETIRED`), summing frozen `Ticket.price_cents` (`FR-081`), excluding `PENDING`/`FAILED` purchases, and including `0`-sale matching ticket types | FR-083, FR-081, FR-101, FR-103, NFR-004 | S | MET-68 |
| SUI-REQ-03 | Every response clearly identifies its `grouping` keys and `period` (`basis: "ALL_TIME" \| "PERIOD"`, UTC ISO-8601 `from` and `to`) and returns `totals` (`totalBoardings` / `attributedBoardings` / `unattributedBoardings`, or `totalTicketsSold` / `revenueByCurrency`) that reconcile exactly with the returned `items` and known fixture datasets | FR-083, NFR-033, NFR-087 | S | MET-68 |
| SUI-REQ-04 | Enforce `IsStaff` before business logic (`401 NOT_AUTHENTICATED` without valid JWT, `403 PERMISSION_DENIED` for non-staff roles) and reject malformed query inputs (`to < from`, invalid UUIDs/enums/timestamps, naive or out-of-range years `< 1900` or `> 9998`) with `400 VALIDATION_ERROR` in the standard error envelope without exposing internals | FR-101, NFR-050, NFR-055, NFR-063 | M/S | MET-68 |

## 3. Acceptance scenarios

| ID | Given | When | Then | Covers |
|---|---|---|---|---|
| SUI-AC-01 | Accepted entrance boardings across multiple stops in winter (`UTC+0`) and summer DST (`Europe/Lisbon` `UTC+1`), including an unattributed stop observation and a replayed duplicate event | Staff calls `GET /api/occupancy/v1/staff/usage/stop-hours` (all-time and narrow `[from, to]` / `stopId`) | `200`; summer `07:30Z` groups into Lisbon hour `8`; duplicate replay adds nothing; `grouping == ["stopId", "hour"]`; `period` matches query; item sums equal `totals` | SUI-REQ-01, SUI-REQ-03 |
| SUI-AC-02 | Active and retired ticket types, `COMPLETED` purchases before and after a staff price/currency edit, plus `PENDING`, `FAILED`, and `0`-sale ticket types | Staff calls `GET /api/ticketing/v1/staff/usage/sales` (all-time, `[from, to]`, `ticketTypeId`, `ticketTypeStatus`) | `200`; `PENDING`/`FAILED` excluded; `grossRevenueCents` reflects frozen `Ticket.price_cents` per currency; `0`-sale types appear with `0`; `totals.revenueByCurrency` reconciles with `items` | SUI-REQ-02, SUI-REQ-03 |
| SUI-AC-03 | Anonymous, passenger, or validator callers, or staff supplying `to < from`, malformed UUID/timestamp, or year `< 1900` / `> 9998` | Caller requests either endpoint | `401`, `403`, or `400 VALIDATION_ERROR` with `{error: {code, message, correlationId}}` and no internal details | SUI-REQ-04 |
