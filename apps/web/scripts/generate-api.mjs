// Generate only the passenger slice from actual annotated APIs, never handwritten wire types.
import { spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, writeFileSync, mkdirSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import openapiTS, { astToString } from "openapi-typescript";

const web = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const root = resolve(web, "../..");
const scratch = mkdtempSync(join(tmpdir(), "met83-api-"));
const slices = {
  core: [
    "/api/core/v1/auth/register", "/api/core/v1/auth/login", "/api/core/v1/auth/logout",
    // FR-022: the passenger's own profile (A-14: identity read-only, contact data editable).
    "/api/core/v1/me/profile",
    // FR-023 / NFR-056: the passenger deletes their own account (password-confirmed).
    "/api/core/v1/me/account",
    // FR-024: public consultation, no account (FR-001/002/003/005/007/010/011/012/013).
    "/api/core/v1/lines", "/api/core/v1/lines/{line_id}/stops", "/api/core/v1/stops", "/api/core/v1/stops/{stop_id}/lines",
    "/api/core/v1/stops/{stop_id}/departures", "/api/core/v1/disruptions",
    // FR-009: one scheduled trip on a service date.
    "/api/core/v1/trips/{trip_id}", "/api/core/v1/lines/{line_id}/schedule",
  ],
  ticketing: ["/api/ticketing/v1/ticket-types", "/api/ticketing/v1/purchases", "/api/ticketing/v1/tickets"],
  notification: ["/api/notifications/v1/inbox"],
  // FR-009 / A-11: the public, coarse expected crowding of a trip (the only occupancy route the web uses).
  occupancy: ["/api/occupancy/v1/trips/{trip_id}/expected-crowding"],
};
try {
  for (const [service, paths] of Object.entries(slices)) {
    const schemaFile = join(scratch, `${service}.json`);
    const project = { core: "apps/core-backend", ticketing: "apps/ticketing-service", notification: "apps/notification-service", occupancy: "apps/occupancy-service" }[service];
    const result = spawnSync("uv", ["run", "--project", join(root, project), "python", join(root, "contracts/generate_openapi.py"), "--service", service, "--output", schemaFile, ...paths.flatMap((path) => ["--path", path])], { cwd: scratch, encoding: "utf8" });
    if (result.status !== 0) throw new Error(result.stderr || "OpenAPI generation failed");
    const schema = JSON.parse(readFileSync(schemaFile, "utf8"));
    schema.paths = Object.fromEntries(paths.map((path) => {
      if (!schema.paths[path]) throw new Error(`Missing actual API path: ${path}`);
      return [path, schema.paths[path]];
    }));
    const needed = new Set();
    function refs(value) {
      if (!value || typeof value !== "object") return;
      if (typeof value.$ref === "string" && value.$ref.startsWith("#/components/schemas/")) needed.add(value.$ref.split("/").at(-1));
      Object.values(value).forEach(refs);
    }
    refs(schema.paths);
    for (const name of needed) refs(schema.components.schemas[name]);
    schema.components.schemas = Object.fromEntries([...needed].sort().map((name) => [name, schema.components.schemas[name]]));
    const target = join(web, "src/api/generated", `${service}.d.ts`);
    const generated = astToString(await openapiTS(schema));
    if (process.argv.includes("--check")) {
      if (readFileSync(target, "utf8") !== generated) throw new Error(`Generated API types are stale: ${service}`);
    } else {
      mkdirSync(dirname(target), { recursive: true });
      writeFileSync(target, generated);
    }
    console.log(`Validated passenger API types: ${service}`);
  }
} finally {
  // scratch is an exact, freshly generated child of the system temp directory.
  rmSync(scratch, { recursive: true, force: true });
}
