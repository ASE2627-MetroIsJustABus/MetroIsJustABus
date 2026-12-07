import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./tests",
  workers: 1,
  timeout: 120000,
  expect: { timeout: 90000 },
  reporter: "list",
  outputDir: "/tmp/met83-playwright",
  use: { baseURL: process.env.WEB_URL ?? "http://web:8080", headless: true, viewport: { width: 1200, height: 900 }, trace: "off", screenshot: "off" },
});
