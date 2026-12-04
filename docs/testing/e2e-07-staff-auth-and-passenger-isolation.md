# E2E-07: Verification of Staff Authorisation and Passenger Data Isolation

- **Scenario ID:** E2E-07
- **Linear Issue:** [MET-184](https://linear.app/metroisjustabus-ase/issue/MET-184)
- **Component Scope:** `apps/core-backend`, `apps/notification-service`, `apps/ticketing-service`
- **Related Requirements & Baseline Keys:** FR-100, FR-101, FR-102, NFR-050, NFR-055, NFR-056

---

## 1. Purpose and Scope

This end-to-end verification scenario exercises direct API access across all backend services to validate role-based access control and cross-passenger data isolation:
1. **Role Boundaries (FR-100, FR-101, NFR-050):** Visitor, passenger, and staff identities are tested against representative public, passenger-private, and staff-only operations.
2. **Two-Passenger Resource Isolation (FR-102):** Two distinct passenger accounts (`A` and `B`) are used to verify that altering resource UUIDs or `passengerId` parameters for tickets, purchases, subscriptions, preferences, and inbox notifications is rejected or strictly scoped to the caller.
3. **Non-Disclosure & State Integrity:** Rejected operations leave persisted records unchanged and do not disclose protected content or identifiers.
4. **Safe Test Configuration:** Tests use ephemeral in-memory RS256 keypairs and throw-away test fixtures/credentials; no real secrets are stored in code or evidence.

---

## 2. Verification Matrix

| Subject | Target Resource / Operation | Expected Result |
| :--- | :--- | :--- |
| **Visitor** | Public network & JWKS endpoints | `200 OK` |
| **Visitor** | Session, staff endpoints, private passenger endpoints | `401 NOT_AUTHENTICATED` (no data disclosed) |
| **Passenger** | Own session, tickets, purchases, subscriptions, preferences, inbox | `200 OK` / `201 Created` |
| **Passenger** | Staff endpoints (`stops`, `lines`, `disruptions`) | `403 PERMISSION_DENIED` (state unchanged) |
| **Passenger B** | Passenger A's ticket/purchase/subscription/notification IDs or spoofed `passengerId` | `404 *_NOT_FOUND` or empty/caller-scoped result (A's data unchanged) |
| **Staff** | Staff network & disruption endpoints | `200 OK` / `201 Created` |
| **Staff** | Private passenger endpoints (tickets, purchases, subscriptions, preferences, inbox) | `403 PERMISSION_DENIED` |

---

## 3. Test Evidence & Traceability

- **Core Backend:** `apps/core-backend/common/tests/test_e2e_auth_isolation.py`
- **Notification Service:** `apps/notification-service/common/tests/test_e2e_auth_isolation.py`
- **Ticketing Service:** `apps/ticketing-service/tickets/tests/test_e2e_auth_isolation.py`
- **Requirement Markers:** `@pytest.mark.req("E2E-07", "FR-100", "FR-101", "FR-102", "NFR-050")`
