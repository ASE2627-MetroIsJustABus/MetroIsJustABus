# NFR-060: responsive passenger web application

NFR-060 (Must): "The passenger application shall be a web application usable on current desktop and mobile browsers,
with a responsive layout."

- **Ticket:** MET-121, 2026-12-10, base `02a7dc1`.
- **Evidence:** [`nfr-060-responsive/`](nfr-060-responsive/) holds:
  - `summary.json`: flow × project results;
  - `checks.json`: every check per page and project;
  - 12 screenshots, downscaled to at most 800 px wide and reduced to 24 colours.

## Scope: what the web application has today

The passenger web app (`apps/web`) has three flows: account (register and sign in), purchase (ticket catalogue, buy,
confirmation), and the notification inbox.

It has **no consultation screen** (lines, stops, schedule, disruptions) and **no notification-preferences screen**.
The generated API client does not cover those endpoints, and no spec has tasks for those screens. As agreed for
MET-121, the matrix runs on the three existing flows. Consultation and preferences are recorded as **not tested
because not built** (see Limitations); acceptance criterion 3 therefore stays partly open until those screens exist.

## Browser and viewport matrix

Playwright projects in [`apps/web/playwright.config.ts`](../../apps/web/playwright.config.ts), run with
`npm run test:responsive`:

| Project | Engine | Viewport (CSS px) | Device emulation | Touch (44 px check) |
|---|---|---|---|---|
| `desktop-chromium` | Chromium | 1366 × 768 | Desktop Chrome | no |
| `tablet-chromium` | Chromium | 768 × 1024 | mobile viewport, touch | yes |
| `mobile-chromium` | Chromium | 412 × 839 | Playwright "Pixel 7" | yes |
| `mobile-webkit` | WebKit | 390 × 664 | Playwright "iPhone 13" | yes |

WebKit runs in the test container: the browser stage of `apps/web/Dockerfile` now installs `chromium webkit`.

The existing NFR-001 purchase test keeps its own project, `nfr001-purchase` (Chromium, 1200 × 900).
`npm run test:browser` runs only that project, so the MET-83 runner still sees exactly one browser purchase.

## Checks

On every page of each flow:

1. **No horizontal page scroll:** `document.scrollingElement.scrollWidth <= innerWidth`.
2. **Every listed control is usable:** each is visible, inside the viewport once scrolled into view, and not covered
   by another element (`elementFromPoint` at its centre is the control or inside it).
3. **Touch targets:** on touch projects, every interactive control is at least 44 × 44 CSS px. Headings and
   confirmation text are checked by rules 1 and 2 only.
4. **No text cut off:** no element that clips its overflow (`overflow: hidden/clip`, `text-overflow: ellipsis`)
   has content larger than its box.
5. **One full-page screenshot.**

What each flow checks:

| Flow | Pages | Items checked |
|---|---|---|
| Account | Register form | Full name, Email, Password, Create account, Already registered? Also switching to sign-in mode and back, then registering. |
| Purchase | Catalogue after buying | Sign out, Buy ticket, the "Purchase completed" heading, the ticket id |
| Notifications | Inbox after the confirmation arrives | Inbox heading, Refresh inbox, the "Purchase confirmed" item, Sign out. Then signing out. |

Each flow registers its own passenger (a generated address at `example.invalid` and a random password, never
stored). Purchases go through the real stack: ticketing → payment-sim → outbox → RabbitMQ → notification inbox.

## How it was run

`uv run tests/system/run_responsive_web.py --out docs/testing/nfr-060-responsive --stack-evidence <tmp>/met83.json`

This new runner calls `run_distributed_architecture.demonstrate(on_stack=...)` unchanged. That function:
1. builds the images from a snapshot of the working tree;
2. starts the MET-83 stack and runs the NFR-001 browser purchase (it passed);
3. on the healthy stack, before teardown, runs `npm run test:responsive -- --reporter=list,json` in the same browser
   image against the same `web` container.

No existing `tests/system` file was changed. The runner restarts itself in Python's UTF-8 mode, because
Playwright's output cannot be decoded with the Windows console code page.

Also run in `apps/web`: `npm run lint` (clean), `npm run build` (clean), `npm run test:unit` (7 of 7 passed).

## Results: flow × project

Final run, 2026-12-10 01:52 UTC: **12 of 12 passed**, 0 flaky.

| Flow | desktop-chromium | tablet-chromium | mobile-chromium | mobile-webkit |
|---|---|---|---|---|
| Account (register, sign-in mode) | pass | pass | pass | pass |
| Purchase | pass | pass | pass | pass |
| Notifications (inbox) | pass | pass | pass | pass |
| Consultation | not built | not built | not built | not built |
| Notification preferences | not built | not built | not built | not built |

On every page and project:
- **Page width equals the viewport:** 1366, 768, 412 and 390 px;
- **0 clipped elements;**
- **smallest interactive control 44 px high.**

### Baseline before the CSS change

Same matrix, same day. The checks found no page overflow, no clipped text and no covered control, and every
interactive control was at least 44 px. The 6 failures it reported came from a defect in the first version of the
test (the touch-size rule was applied to headings), which was then corrected.

The screenshots and measurements did show weak spots on narrow screens:
- **"Sign out" wrapped onto two lines** (89 × 69 px on iPhone 13), because the session bar squeezed it.
- **Header and cards used too much of a phone screen:** 1.75 rem card padding, a 2 rem minimum heading, and a usable
  content width of 292 px on iPhone 13.
- **No explicit touch-target or input font-size rules:** the 44 px came from browser defaults (line height and
  padding), so another font could shrink it. Inputs relied on the inherited 16 px, which is what stops Safari zooming
  in on focus.
- **The two-column grid used `1fr`,** which can grow past the viewport when a line holds long unbreakable text.

## What was changed

Only `apps/web/src/style.css` changed. `main.tsx` and `en.json` were not changed: no new markup or text was needed.
The rules are now mobile-first:

- **Base rules are for phones:**
  - card padding 1.1 rem, `main` padding 1 rem;
  - heading `clamp(1.75rem, 1.1rem + 3.5vw, 3.25rem)`;
  - one column, `minmax(0, 1fr)`.
- **Two breakpoints:** at **640 px**, more padding and the desktop card style; at **760 px**, two columns,
  `repeat(2, minmax(0, 1fr))`.
- **Explicit sizes:**
  - buttons: `min-height: 44px; min-width: 44px`;
  - inputs: `min-height: 44px`, `font-size: 1rem`;
  - `text-size-adjust: 100%`.
- **Session bar:** wraps, the name shrinks and wraps, and buttons keep a one-line label
  (`white-space: nowrap`). On iPhone 13, "Sign out" is now 90 × 44 px.
- **Long identifiers:** `overflow-wrap: anywhere` on paragraphs, headings and status text, so ticket and purchase
  ids wrap inside their card instead of widening the page. There are no tables or long lists; inbox items are
  stacked cards.
- **Navigation:** the app has no navigation menu. The only navigation control, Sign out, is in the session bar and
  stays reachable at every width.

On iPhone 13 the content width went from 292 to 321 px.

## Screenshots

In [`nfr-060-responsive/`](nfr-060-responsive/), one per page per project (12):
- `desktop-chromium-account.png`, `desktop-chromium-purchase.png`, `desktop-chromium-notifications.png`;
- `tablet-chromium-account.png`, `tablet-chromium-purchase.png`, `tablet-chromium-notifications.png`;
- `mobile-chromium-account.png`, `mobile-chromium-purchase.png`, `mobile-chromium-notifications.png`;
- `mobile-webkit-account.png`, `mobile-webkit-purchase.png`, `mobile-webkit-notifications.png`.

## Limitations

- **Consultation and notification preferences are not tested** because the web app does not have them. Acceptance
  criterion 3 is open for those two flows until the screens exist.
- **Emulation only, no real devices.** "Pixel 7" and "iPhone 13" are Playwright's viewport, scale, touch and
  user-agent profiles. WebKit here is Playwright's Linux WebKit build, not Safari on iOS.
- **No Firefox and no desktop Safari or Edge.** Edge uses the Chromium engine, but was not run.
- **Portrait only; no landscape, no zoom or text-scaling test** (for example 200 % zoom, WCAG 1.4.4).
- **Not a full accessibility audit.** The checks cover layout and touch targets; screen readers and contrast were
  not tested.
- **Not part of CI.** Like the other stack checks, the matrix runs with the runner on a disposable local stack.
