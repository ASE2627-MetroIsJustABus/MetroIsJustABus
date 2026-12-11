import { defineConfig, devices } from "@playwright/test";

// NFR-060 browser/viewport matrix (docs/testing/nfr-060-responsive.md). The NFR-001 purchase test keeps its own
// project: the MET-83 runner coordinates with exactly one browser purchase, so `npm run test:browser` runs only it,
// and `npm run test:responsive` runs the matrix.
const responsive = /responsive\.spec\.ts/;

export default defineConfig({
  testDir: "./tests",
  workers: 1,
  timeout: 120000,
  expect: { timeout: 90000 },
  reporter: "list",
  outputDir: "/tmp/met83-playwright",
  use: { baseURL: process.env.WEB_URL ?? "http://web:8080", headless: true, trace: "off", screenshot: "off" },
  projects: [
    { name: "nfr001-purchase", testMatch: /purchase\.spec\.ts/, use: { ...devices["Desktop Chrome"], viewport: { width: 1200, height: 900 } } },
    // E2E-02 (MET-179): run by tests/system/run_e2e02_account_tickets.py through `npm run test:e2e02`.
    { name: "e2e02-account-tickets", testMatch: /e2e02-account-tickets\.spec\.ts/, use: { ...devices["Desktop Chrome"], viewport: { width: 1200, height: 900 } } },
    // FR-024 (MET-23): public consultation as a visitor, run by tests/system/run_public_consultation.py.
    { name: "consultation-desktop", testMatch: /consultation\.spec\.ts/, use: { ...devices["Desktop Chrome"], viewport: { width: 1366, height: 768 } } },
    { name: "consultation-mobile", testMatch: /consultation\.spec\.ts/, use: { ...devices["Pixel 7"] } },
    // NFR-023/NFR-024 (MET-99/100): core mocked with page.route, no backend. PW_CHANNEL=msedge uses an installed Edge
    // instead of the bundled Chromium (local runs without downloaded browsers).
    { name: "degraded-desktop", testMatch: /degraded\.spec\.ts/, use: { ...devices["Desktop Chrome"], viewport: { width: 1366, height: 768 }, channel: process.env.PW_CHANNEL } },
    { name: "degraded-mobile", testMatch: /degraded\.spec\.ts/, use: { ...devices["Pixel 7"], channel: process.env.PW_CHANNEL } },
    // NFR-061 (MET-122): WCAG 2.1 AA with axe; every API mocked with page.route, no backend.
    { name: "a11y-desktop", testMatch: /a11y\.spec\.ts/, use: { ...devices["Desktop Chrome"], viewport: { width: 1366, height: 768 }, channel: process.env.PW_CHANNEL } },
    { name: "a11y-mobile", testMatch: /a11y\.spec\.ts/, use: { ...devices["Pixel 7"], channel: process.env.PW_CHANNEL } },
    { name: "desktop-chromium", testMatch: responsive, use: { ...devices["Desktop Chrome"], viewport: { width: 1366, height: 768 } } },
    // A tablet is a touch device: hasTouch makes the 44x44 px touch-target check apply.
    { name: "tablet-chromium", testMatch: responsive, use: { ...devices["Desktop Chrome"], viewport: { width: 768, height: 1024 }, hasTouch: true, isMobile: true } },
    { name: "mobile-chromium", testMatch: responsive, use: { ...devices["Pixel 7"] } },
    { name: "mobile-webkit", testMatch: responsive, use: { ...devices["iPhone 13"] } },
  ],
});
