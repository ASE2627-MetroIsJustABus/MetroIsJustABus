// NFR-023 / NFR-024 (MET-99, MET-100): consultation while core is unreachable. Core is mocked with page.route, so the
// spec needs only the built web (vite preview or the web image), no backend:
//   WEB_URL=http://127.0.0.1:4173 npx playwright test --project=degraded-desktop --project=degraded-mobile
import { expect, test, type Page } from "@playwright/test";

const LINES = { count: 1, next: null, previous: null, results: [{ id: "0f1e2d3c-4b5a-4968-8776-655443322110", code: "H1", name: "Harbour line", status: "ACTIVE", disruptions: [] }] };
const OUTAGE = { error: { code: "DEPENDENCY_UNAVAILABLE", message: "A required service is unavailable. Please try again later.", correlationId: "nfr024" } };

async function mockCore(page: Page, state: { up: boolean }) {
  await page.route("**/api/core/v1/**", (route) =>
    state.up ? route.fulfill({ json: LINES }) : route.fulfill({ status: 503, json: OUTAGE }));
}

test("saved lines with a degraded banner while core is down, and the banner goes when core is back", async ({ page }) => {
  const core = { up: true };
  await mockCore(page, core);
  await page.goto("/#/lines");
  const lines = page.getByRole("region", { name: "Lines" });
  await expect(lines.getByText("Harbour line")).toBeVisible();
  await expect(page.getByTestId("degraded-notice")).toHaveCount(0);

  core.up = false;
  await page.reload();
  await expect(lines.getByText("Harbour line")).toBeVisible(); // the saved copy
  const notice = lines.getByTestId("degraded-notice");
  await expect(notice).toBeVisible();
  await expect(notice).toHaveAttribute("role", "status");
  await expect(notice).toHaveAttribute("data-kind", "saved");
  await expect(notice).toContainText(/Showing saved information from .+\. Live information is unavailable right now\./);
  await expect(notice.locator(".degraded-icon")).toBeVisible();

  core.up = true;
  await notice.getByRole("button", { name: "Retry" }).click();
  await expect(page.getByTestId("degraded-notice")).toHaveCount(0);
  await expect(lines.getByText("Harbour line")).toBeVisible();
});

test("a first visit during a core outage shows the error behind the same indicator", async ({ page }) => {
  await mockCore(page, { up: false });
  await page.goto("/#/lines");
  const notice = page.getByRole("region", { name: "Lines" }).getByTestId("degraded-notice");
  await expect(notice).toBeVisible();
  await expect(notice).toHaveAttribute("data-kind", "unavailable");
  await expect(notice).toContainText("Network information could not be loaded. Please try again.");
});
