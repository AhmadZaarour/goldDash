import { expect, test, type Page } from "@playwright/test";
import { api, login, navigate } from "./helpers";

const quote = (fetchedAt: string, stale = false) => ({
  ounce_usd: "3110",
  gram_24k_usd: "100",
  gram_21k_usd: "87.939698",
  gram_18k_usd: "75.376884",
  fetched_at: fetchedAt,
  stale,
  quote_mode: "live",
});

test("a delayed quote leaves an entered internal invoice rate intact", async ({
  page,
}) => {
  await api(page);
  let releaseQuote!: () => void;
  const pendingQuote = new Promise<void>((resolve) => {
    releaseQuote = resolve;
  });
  await page.route("**/api/v1/gold-price", async (route) => {
    if (route.request().headers()["x-business-unit"] !== "factory")
      return route.fallback();
    await pendingQuote;
    return route.fulfill({ json: quote(new Date().toISOString()) });
  });
  let submitted: Record<string, unknown> | undefined;
  await page.route("**/api/v1/operations/weight-internal-invoices", (route) => {
    submitted = route.request().postDataJSON();
    return route.fulfill({ status: 201, json: { id: 1 } });
  });
  await login(page);
  await page.getByLabel("Workspace", { exact: true }).selectOption("factory");
  await navigate(page, "Factory / Showroom account");
  await page
    .getByRole("button", { name: "Supply Showroom", exact: true })
    .click();
  const dialog = page.getByRole("dialog", {
    name: "Supply Showroom",
    exact: true,
  });
  const rate = dialog.getByLabel("Agreed USD per 24K gram", { exact: true });
  await rate.fill("75.1250");
  const quoteResponse = page.waitForResponse((response) =>
    response.url().endsWith("/api/v1/gold-price"),
  );
  releaseQuote();
  await quoteResponse;
  await dialog.getByLabel("Location", { exact: true }).selectOption("1");
  await dialog
    .getByLabel("Showroom location", { exact: true })
    .selectOption("1");
  await dialog.getByLabel("Purity", { exact: true }).selectOption("1");
  await dialog.getByLabel("Weight (g)", { exact: true }).fill("5");
  await expect(rate).toHaveValue("75.1250");
  await dialog.getByRole("button", { name: "Confirm", exact: true }).click();
  await expect(dialog).toHaveCount(0);
  expect(submitted?.gold_price_usd).toBe("75.1250");

  await page
    .getByRole("button", { name: "Supply Showroom", exact: true })
    .click();
  await expect(rate).toHaveValue("100.0000");
});

test("a stale Factory supplier quote is labelled without posting a client rate", async ({
  page,
}) => {
  await api(page);
  await page.route("**/api/v1/gold-price", (route) =>
    route.fulfill({
      json: quote(new Date(Date.now() - 120_000).toISOString(), true),
    }),
  );
  let submitted: Record<string, unknown> | undefined;
  await page.route("**/api/v1/operations/supplier-weight-sales", (route) => {
    submitted = route.request().postDataJSON();
    return route.fulfill({
      status: 503,
      json: { detail: "A fresh gold quote is required to price this trade." },
    });
  });
  await login(page);
  await page.getByLabel("Workspace", { exact: true }).selectOption("factory");
  await navigate(page, "Sales");
  await page
    .getByRole("button", { name: "Sell to supplier", exact: true })
    .click();
  const dialog = page.getByRole("dialog", {
    name: "Sell to supplier",
    exact: true,
  });
  await dialog.getByLabel("Location", { exact: true }).selectOption("1");
  await dialog.getByLabel("Supplier", { exact: true }).selectOption("1");
  await dialog.getByLabel("Purity", { exact: true }).selectOption("1");
  await dialog.getByLabel("Weight (g)", { exact: true }).fill("5");
  await expect(dialog.getByText("Stale quote", { exact: true })).toBeVisible();
  await expect(dialog.locator("output")).toHaveText("—");
  await dialog.getByRole("button", { name: "Confirm", exact: true }).click();
  await expect(dialog.getByRole("alert")).toContainText(
    "A fresh gold quote is required",
  );
  expect(submitted).toBeDefined();
  expect(submitted).not.toHaveProperty("gold_price_usd");
});

function cashSummaryResponse(page: Page, location: string) {
  return page.waitForResponse((response) => {
    const url = new URL(response.url());
    return (
      response.request().method() === "GET" &&
      url.pathname === "/api/v1/cash/summary" &&
      url.searchParams.get("location_id") === location
    );
  });
}

async function openCashDrawer(page: Page) {
  await navigate(page, "Cash drawer");
  await expect(
    page.getByRole("heading", { name: "Cash drawer", exact: true }),
  ).toBeVisible();
}

test("cash summaries distinguish unavailable data from a genuine zero", async ({
  page,
}) => {
  await api(page);
  await page.route("**/api/v1/locations/default", (route) =>
    route.fulfill({ json: { location_id: 1 } }),
  );
  await page.route("**/api/v1/locations?**", (route) =>
    route.fulfill({
      json: [
        { id: 1, name: "Main showroom", is_active: true },
        { id: 2, name: "Second showroom", is_active: true },
      ],
    }),
  );
  await page.route("**/api/v1/cash/summary?**", (route) => {
    const location = new URL(route.request().url()).searchParams.get(
      "location_id",
    );
    return location === "1"
      ? route.fulfill({
          status: 503,
          json: { detail: "Cash temporarily unavailable" },
        })
      : route.fulfill({ json: { net_usd: "0.00" } });
  });
  const [overviewUnavailable] = await Promise.all([
    cashSummaryResponse(page, "1"),
    login(page),
  ]);
  expect(overviewUnavailable.status()).toBe(503);
  const current = page.locator(".stat").filter({ hasText: "Current location" });
  const overviewLocation = current.getByLabel("Location", { exact: true });
  await expect(overviewLocation).toHaveValue("1");
  await expect(page.getByRole("alert")).toContainText(
    "Cash temporarily unavailable",
  );
  await expect(current.locator("strong")).toHaveText("—");
  const [overviewZero] = await Promise.all([
    cashSummaryResponse(page, "2"),
    overviewLocation.selectOption("2"),
  ]);
  expect(overviewZero.status()).toBe(200);
  await expect(current.locator("strong")).toHaveText("$0.00");

  const [cashUnavailable] = await Promise.all([
    cashSummaryResponse(page, "1"),
    openCashDrawer(page),
  ]);
  expect(cashUnavailable.status()).toBe(503);
  const cashLocation = page
    .locator(".filters")
    .getByLabel("Location", { exact: true });
  const net = page.locator(".stat").filter({ hasText: "Net movement" });
  await expect(cashLocation).toHaveValue("1");
  await expect(page.getByRole("alert")).toContainText(
    "Cash temporarily unavailable",
  );
  await expect(net.locator("strong")).toHaveText("—");
  const [cashZero] = await Promise.all([
    cashSummaryResponse(page, "2"),
    cashLocation.selectOption("2"),
  ]);
  expect(cashZero.status()).toBe(200);
  await expect(net.locator("strong")).toHaveText("$0.00");
});

test("the first Cash drawer location selection loads its summary", async ({
  page,
}) => {
  await api(page);
  await login(page);
  await openCashDrawer(page);

  const cashLocation = page
    .locator(".filters")
    .getByLabel("Location", { exact: true });
  await expect(cashLocation).toHaveValue("");
  const [response] = await Promise.all([
    cashSummaryResponse(page, "1"),
    cashLocation.selectOption("1"),
  ]);

  expect(response.status()).toBe(200);
  await expect(cashLocation).toHaveValue("1");
  await expect(
    page.locator(".stat").filter({ hasText: "Net movement" }).locator("strong"),
  ).toHaveText("$125.00");
});

test("the open Overview rolls over the current report and keeps a manual month", async ({
  page,
}) => {
  const before = new Date("2026-05-31T20:58:00Z");
  await page.clock.install({ time: before });
  await api(page);
  await page.route("**/api/v1/insights/monthly-profit**", (route) => {
    const requestedMonth = new URL(route.request().url()).searchParams.get(
      "month",
    );
    requestedMonths.push(requestedMonth);
    return route.fulfill({
      json: {
        month: requestedMonth ?? reportMonth,
        timezone: "Asia/Beirut",
        net_profit_usd: requestedMonth ? "25" : "123",
        supplier_sales: [],
        supplier_purchases: [],
      },
    });
  });
  let reportMonth = "2026-05";
  let quoteRequests = 0;
  const requestedMonths: (string | null)[] = [];
  await page.route("**/api/v1/gold-price", (route) => {
    quoteRequests++;
    return route.fulfill({ json: quote(before.toISOString()) });
  });
  await login(page);
  const month = page.getByLabel("Month", { exact: true });
  await expect(month).toHaveValue("2026-05");
  reportMonth = "2026-06";
  await page.clock.fastForward(3 * 60_000);
  await expect(month).toHaveValue("2026-06");

  await month.fill("2026-04");
  await expect(page.getByText("$25.00", { exact: true })).toBeVisible();
  const recordedRequests = requestedMonths.length;
  const recordedQuotes = quoteRequests;
  await page.clock.fastForward(2 * 60_000);
  await expect.poll(() => quoteRequests).toBeGreaterThan(recordedQuotes);
  await expect(month).toHaveValue("2026-04");
  expect(requestedMonths).toHaveLength(recordedRequests);
});
