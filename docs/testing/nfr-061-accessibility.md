# NFR-061: WCAG 2.1 AA evaluation of the passenger web app (MET-122)

NFR-061 (Should): the passenger web app should meet WCAG 2.1 AA. AA is the team's own requirement. **This is not an
accessibility certification or a conformance claim**: it records what was checked, how, and what remains open. Tasks:
AX-T1 to AX-T5 in [accessibility/tasks.md](../../.ai/sdd/specs/accessibility/tasks.md). Recorded 2026-12-11.

## Scope

**Screens.** Every screen ran with mocked data, at desktop (1366 × 768) and mobile (Pixel 7):
- Network (lines list and search results);
- line detail (stops and today's trips);
- stop departure board;
- trip detail with expected crowding;
- disruptions list with filters;
- the register form, the register form with an error, and the sign-in form;
- the signed-in account: ticket types, My tickets, profile and inbox;
- purchase confirmation with the new ticket;
- the degraded banner (saved data while core is down).

**How it ran:** [`apps/web/tests/a11y.spec.ts`](../../apps/web/tests/a11y.spec.ts), projects `a11y-desktop` and
`a11y-mobile`.
- The build is served by `vite preview`, with every API (core, ticketing, notification, occupancy) mocked by
  `page.route`; there is no backend.
- Command:
  `npm run build && npx vite preview --port 4174`, then
  `WEB_URL=http://127.0.0.1:4174 PW_CHANNEL=msedge npm run test:a11y`.
  `PW_CHANNEL=msedge` uses an installed Edge.
- `A11Y_REPORT=<file>` writes the axe results per screen.

## Criteria and how each was checked

| Criterion | How | Result |
|---|---|---|
| All axe rules tagged `wcag2a`, `wcag2aa`, `wcag21a`, `wcag21aa`, incl. 1.1.1, 1.3.1, 1.4.3 colour contrast, 2.4.2, 2.4.4 link names, 3.1.1, 4.1.1, 4.1.2 | Automated: axe on every screen; the test fails on serious or critical | 0 violations of any impact on all 22 screen runs ([axe-summary.txt](nfr-061-accessibility/axe-summary.txt)) |
| 2.1.1 Keyboard, 2.4.3 Focus order | Test: on Network, stop board, trip, disruptions and account, every visible link, button, input and select is reached by Tab, in reading order. Keyboard only: search → open the line → open a trip; switch to sign-in, sign in; buy a ticket | pass |
| 2.4.7 Focus visible | Test: the computed outline or box-shadow of a keyboard-focused link, button, input and select differs from its unfocused look | pass |
| 1.3.1, 4.1.2 Name, role, value; 3.3.2 Labels | Test: every input, select and textarea has an accessible name; every button and link has discernible text | pass |
| 3.3.1 Error identification | Test: a register error and an invalid contact e-mail are announced (`role="alert"`). The fields in error have `aria-invalid="true"` and `aria-describedby` pointing to the message | **failed before, fixed** |
| 2.4.2 Page titled | Test: each of 7 screens has its own title | **failed before, fixed** |
| 3.1.1 Language of page | Test: `<html lang="en">` | pass |
| 1.4.10 Reflow | Test: no horizontal scrolling at 320 px on Network, stop board and trip | pass |
| 1.4.4 Resize text, 1.4.12 Text spacing | Test: at 200 % root font size plus WCAG spacing (line height 1.5, letter .12em, word .16em, paragraph 2em) on the same three screens, no clipped text and no horizontal scrolling at 1280 px | pass |
| 1.4.11 Non-text contrast | Manual, computed from `style.css` (axe does not check it) | Focus outline 5.09:1 on white and 4.57:1 on the page; primary buttons 7.49:1; input borders 3.15:1; degraded banner border 3.18:1. Secondary buttons and unselected nav pills: 1.15:1 and 1.03:1 (see open findings) |

**Not checked:**
- **Screen readers:** no NVDA, JAWS or VoiceOver testing. Names, roles and live regions were checked
  programmatically only.
- **Real 200 % browser zoom and Windows high-contrast mode:** text resize was emulated with CSS instead.
- **Timing (2.2.x):** none by test. The app has no time limits; the inbox refresh is not a time limit.
- **N/A:** media (1.2.x captions and audio description) and 2.3.1 flashes. The app has no media, animation or
  flashing content.
- **Out of scope:** staff and validator interfaces. They are API-only; there are no staff web screens.

## Fixes made

- **2.4.2:** each screen sets its own document title, "<screen> · MetroIsJustABus". The screens are Network, Line
  details, Departures, Stop departures, Trip details, Disruptions and Account (`src/main.tsx`, three new texts in
  `en.json`).
- **3.3.1:** fields in error now carry `aria-invalid="true"` and `aria-describedby`, pointing to the message's `id`
  (`src/main.tsx`). This covers:
  - register and sign-in: name, e-mail and password → the form error;
  - profile: contact e-mail and phone → their own validation message;
  - delete account: password → its required or wrong-password message, and the confirmation box → its message.

axe found no serious or critical issue to fix. Colours and focus styles already passed.

## Open findings (not fixed: not serious, or larger than a local fix)

| # | Criterion | Screen | Finding |
|---|---|---|---|
| 1 | 2.4.1 Bypass blocks, 1.3.1 | all | The header and nav sit inside `<main>`, and there is no skip link. Landmarks exist (main, nav) and the nav has four links, so the risk is low; moving the header out of `<main>` changes the layout CSS |
| 2 | 1.4.11 Non-text contrast (review) | all | Secondary buttons (`#e8f1ec` on white, 1.15:1) and unselected nav pills (`#e8f1ec` on `#eef4f1`, 1.03:1) have no visible boundary. They are identified by their text, which the WCAG guidance accepts, but the team may want a border |
| 3 | 2.4.6 Headings and labels (advisory) | ticket types | Every ticket type has a "Buy" button with the same accessible name. Each sits in an article under its ticket name; naming it "Buy <ticket>" would remove the ambiguity out of context |
| 4 | not tested | all | No screen-reader session (NVDA or VoiceOver) |

## Limitations

- **Mocked data:** real data (long names, many departures) may expose issues the mocks do not.
- **axe finds only part of the failures automatically;** the checks by test cover selected criteria, not all of AA.
- **One run locally on Edge (Chromium).** WebKit (Safari) was not run for these checks, and the spec is not in CI.
