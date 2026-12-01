import { expect, test, type Page } from "@playwright/test";

// the demo accounts the reset script creates; the password is public by design
const PASSWORD = "demo1234";

/** Fail on anything the browser itself reports as broken. */
function watch(page: Page): string[] {
  const problems: string[] = [];
  page.on("pageerror", (error) => problems.push(`page error: ${error.message}`));
  page.on("console", (message) => {
    if (message.type() === "error") problems.push(`console: ${message.text()}`);
  });
  page.on("response", (response) => {
    if (response.status() >= 500) problems.push(`${response.status()} ${response.url()}`);
  });
  return problems;
}

async function signIn(page: Page, email: string, password = PASSWORD) {
  await page.goto("/login");
  await page.locator('input[type="email"]').fill(email);
  await page.locator('input[type="password"]').fill(password);
  await page.locator('button[type="submit"]').first().click();
}

test("an admin signs in, opens an order with attachments, and every page renders", async ({ page }) => {
  const problems = watch(page);
  await signIn(page, "demo-electrical@order-desk.test");
  await expect(page).toHaveURL("/");
  await expect(page.getByText("org-demo-electrical")).toBeVisible();

  // the first order in the queue opens with its message and its lines
  const first = page.getByText(/^EXC-[0-9A-F]{12}$/).first();
  await first.click();
  await expect(page.locator("h2").first()).toBeVisible();

  for (const path of ["/settings", "/export", "/audit", "/members", "/quality"]) {
    await page.goto(path);
    await expect(page.locator("h1")).toBeVisible();
  }
  await page.goto("/settings");
  await expect(page.getByPlaceholder("API key")).toBeVisible();

  expect(problems).toEqual([]);
});

test("a reviewer is kept out of the admin pages", async ({ page }) => {
  await signIn(page, "demo-reviewer@order-desk.test");
  await expect(page).toHaveURL("/");
  await page.goto("/export");
  await expect(page).toHaveURL("/");
});

test("five wrong passwords close the door, and the page says so", async ({ page }) => {
  // a fresh address each run: the count outlives a retry of this test
  const nobody = `nobody-${Date.now()}@order-desk.test`;
  for (let attempt = 0; attempt < 5; attempt++) {
    await signIn(page, nobody, "not-the-password");
    await expect(page).toHaveURL(/error=1/);
  }
  await signIn(page, nobody, "not-the-password");
  await expect(page).toHaveURL(/error=locked/);
});

test("without a session every page leads to sign-in", async ({ page }) => {
  await page.goto("/settings");
  await expect(page).toHaveURL(/\/login/);
});

test("one source guessing at many addresses is stopped as well", async ({ page }) => {
  // the proxy in front of the app sets this header; here the test stands in for it
  await page.setExtraHTTPHeaders({ "x-forwarded-for": "203.0.113.9" });
  for (let n = 0; n < 20; n++) {
    await signIn(page, `guess-${Date.now()}-${n}@order-desk.test`, "not-the-password");
    await expect(page).toHaveURL(/error=1/);
  }
  await signIn(page, "demo-reviewer@order-desk.test");
  await expect(page).toHaveURL(/error=locked/);

  // someone else, somewhere else, is not affected
  await page.setExtraHTTPHeaders({ "x-forwarded-for": "198.51.100.7" });
  await signIn(page, "demo-reviewer@order-desk.test");
  await expect(page).toHaveURL("/");
});
