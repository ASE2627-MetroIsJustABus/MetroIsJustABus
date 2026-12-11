# Accessibility of the passenger web app: tasks (NFR-061)

NFR-061 (Should): the passenger web app should meet WCAG 2.1 AA. The team uses AA as its own requirement; there is
no certification claim. Linear: MET-122. Status: proposed with the implementation in the same pull request.

| ID | Task | Done when |
|---|---|---|
| AX-T1 | `@axe-core/playwright` as a dev dependency; `tests/a11y.spec.ts` with projects `a11y-desktop` and `a11y-mobile`; every API mocked with `page.route` against the built web (no backend), like `degraded.spec.ts` | spec runs with `PW_CHANNEL=msedge` |
| AX-T2 | Automated: axe with `wcag2a`, `wcag2aa`, `wcag21a`, `wcag21aa` on Network (lines and search), line, stop departure board, trip with crowding, disruptions with filters, register and sign-in (with an error), ticket types and purchase confirmation, My tickets, Profile, inbox, degraded banner. Fails on serious or critical; minor and moderate go to the report | axe summary in `docs/testing/nfr-061-accessibility/axe-summary.txt` (before and after fixes) |
| AX-T3 | Checks by test: keyboard reach and order (2.1.1, 2.4.3) and visible focus (2.4.7) on the main screens; keyboard-only flows (search → line → trip, sign in, buy); accessible names (1.3.1, 4.1.2, 3.3.2); errors announced and linked to fields; `lang` (3.1.1); a title per screen (2.4.2); reflow at 320 px (1.4.10); 200 % text and WCAG text spacing (1.4.4, 1.4.12) | tests pass |
| AX-T4 | Small, local fixes for serious or critical findings (labels, ARIA, colour tokens, focus styles, title); anything larger becomes an open finding with its criterion and screen | fixes in; open findings listed |
| AX-T5 | `docs/testing/nfr-061-accessibility.md` (scope, automated vs tested vs not checked, results, fixes, open findings, not a certification) and the evidence row | written |
