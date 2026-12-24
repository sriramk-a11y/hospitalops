import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "e2e",
  timeout: 90_000,
  expect: { timeout: 45_000 }, // a run starts three MCP servers and loads the search model
  use: { baseURL: "http://127.0.0.1:8123", screenshot: "only-on-failure" },
  webServer: {
    command: "uv run python -m tests.browser_api",
    cwd: "..",
    url: "http://127.0.0.1:8123/",
    timeout: 60_000,
    gracefulShutdown: { signal: "SIGTERM", timeout: 10_000 }, // so it drops its database
  },
});
