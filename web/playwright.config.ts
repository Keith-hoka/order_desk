import { defineConfig } from "@playwright/test";

/**
 * The smoke test runs the real thing: the API on a throwaway SQLite database
 * holding the demo data, and the production build of this app in front of it.
 * Its own ports, so a dev server on 3000/8000 is left alone.
 */
// made up here for the test servers alone; long enough to sign with
const SECRET = "e2e-".repeat(12);
const API = "http://127.0.0.1:8200";
const WEB = "http://localhost:3200";

export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  retries: process.env.CI ? 1 : 0,
  workers: 1,
  use: { baseURL: WEB, trace: "retain-on-failure" },
  webServer: [
    {
      command:
        "rm -f e2e/.tmp/e2e.db && mkdir -p e2e/.tmp && cd .. && " +
        "uv run python scripts/reset_review_queue.py && " +
        "uv run uvicorn order_desk.api.app:app --port 8200",
      url: `${API}/health`,
      timeout: 120_000,
      reuseExistingServer: false,
      env: {
        JWT_SECRET: SECRET,
        DATABASE_URL: "sqlite:///web/e2e/.tmp/e2e.db",
        OPENAI_API_KEY: "",
        EXTRACTION_BACKEND: "",
      },
    },
    {
      command: "npm run build && npm run start -- --port 3200",
      url: `${WEB}/login`,
      timeout: 240_000,
      reuseExistingServer: false,
      env: {
        API_BASE: API,
        JWT_SECRET: SECRET,
        AUTH_SECRET: SECRET,
        AUTH_URL: WEB,
        AUTH_TRUST_HOST: "true",
      },
    },
  ],
});
