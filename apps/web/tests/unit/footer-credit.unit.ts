// MET-200 NI-11 (NFR-062): every page credits the borrowed timetable data and says the site is not Metro Mondego's.
// Decision record: docs/decisions/met-200-external-network-data.md. Run with `npm run test:unit` (node --test).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { CREDIT_KEYS, OFFICIAL_PLANNER_URL } from "../../src/credit.ts";

const catalogue: Record<string, string> = JSON.parse(readFileSync(new URL("../../src/en.json", import.meta.url), "utf8"));
const main = readFileSync(new URL("../../src/main.tsx", import.meta.url), "utf8");
const footer = main.slice(main.indexOf("<footer"), main.indexOf("</footer>") + "</footer>".length);

test("the credit and the notice are externalised with the approved wording", () => {
  assert.deepEqual(CREDIT_KEYS, ["footerDataCredit", "footerNotAffiliated", "footerOfficialPlanner"]);
  assert.equal(catalogue.footerDataCredit, "Timetable data: Metro-Mondego, S.A.");
  assert.equal(catalogue.footerNotAffiliated, "Student project, not affiliated with Metro Mondego. Times may be out of date.");
  assert.equal(catalogue.footerOfficialPlanner, "Official Metro Mondego planner");
});

test("the link goes to the official planner over https and sends no referrer", () => {
  assert.equal(OFFICIAL_PLANNER_URL, "https://planearviagem.metromondego.pt");
  assert.match(footer, /href=\{OFFICIAL_PLANNER_URL\}/);
  assert.match(footer, /rel="noopener noreferrer"/);
});

test("the footer of the app shell renders every credit key, so it shows on every page", () => {
  assert.ok(footer.startsWith("<footer"), "main.tsx has a footer");
  for (const key of CREDIT_KEYS) assert.ok(footer.includes(`t("${key}")`), `footer renders ${key}`);
  assert.ok(main.lastIndexOf("<footer") === main.indexOf("<footer"), "one footer, in the app shell");
});

test("no borrowed branding: no Metro Mondego logo or name in the product title", () => {
  const html = readFileSync(new URL("../../index.html", import.meta.url), "utf8");
  assert.doesNotMatch(html, /metromondego|metro mondego|metro-mondego/i);
  assert.doesNotMatch(main.replace(footer, ""), /metromondego|logo_horizontal/i);
});
