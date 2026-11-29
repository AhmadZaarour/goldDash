import { expect, test, type Page } from "@playwright/test";
import { api, login, navigate } from "./helpers";

function checkoutButton(page: Page) {
  return page.getByRole("button", { name: "Customer sale", exact: true });
}

async function fillCheckout(page: Page) {
  await checkoutButton(page).click();
  const sale = page.getByRole("dialog", { name: "Customer sale", exact: true });
  await sale.getByLabel("Location", { exact: true }).selectOption("1");
  await sale.getByLabel("Product", { exact: true }).selectOption("1");
  await sale.getByLabel("Discount (USD)").fill("0");
  await sale.getByLabel("Final price (USD)").fill("225.00");
  return sale;
}

for (const failure of ["lost response", "gateway error"] as const) {
  test(`sale retries the original request after ${failure}, stale quote, and sold item refresh`, async ({
    page,
  }) => {
    await page.clock.install();
    await api(page, "cashier");
    let stale = false;
    await page.route("**/api/v1/gold-price", async (route) => {
      await route.fulfill({
        json: {
          ounce_usd: "3110",
          gram_24k_usd: "100",
          gram_21k_usd: "87.94",
          gram_18k_usd: "75.38",
          fetched_at: await page.evaluate(() => new Date().toISOString()),
          stale,
        },
      });
    });

    const submissions: { key: string; body: string | null }[] = [];
    await page.route("**/api/v1/inventory/items?**", async (route) => {
      await route.fulfill({
        json: [
          {
            id: 1,
            status: submissions.length ? "sold" : "in_stock",
            location_id: 1,
          },
        ],
      });
    });
    await page.route("**/api/v1/sales/item", async (route) => {
      const request = route.request();
      submissions.push({
        key: request.headers()["idempotency-key"],
        body: request.postData(),
      });
      if (submissions.length === 1) {
        if (failure === "lost response") return route.abort("failed");
        return route.fulfill({
          status: 503,
          json: { detail: "Service unavailable" },
        });
      }
      expect(submissions[1]).toEqual(submissions[0]);
      return route.fulfill({ status: 201, json: { id: 12 } });
    });

    await login(page);
    await navigate(page, "Sales");
    const sale = await fillCheckout(page);
    await sale.getByRole("button", { name: "Confirm", exact: true }).click();
    const retry = sale.getByRole("button", { name: "Retry sale", exact: true });
    await expect(retry).toBeEnabled();
    expect(submissions[0].key).toBeTruthy();
    await expect(sale.getByLabel("Final price (USD)")).toBeDisabled();

    stale = true;
    await page.evaluate(() => window.dispatchEvent(new Event("offline")));
    await page.clock.fastForward(31_000);
    await page.evaluate(() => window.dispatchEvent(new Event("online")));
    await expect(sale.getByText(/Stale quote/)).toBeVisible();
    await expect(sale.getByLabel("Product", { exact: true })).toHaveValue("");
    await retry.click();
    await expect(sale).toHaveCount(0);
    expect(submissions).toHaveLength(2);
  });
}

test("a rejected refresh leaves checkout editable and retry renews the session", async ({
  page,
}) => {
  await api(page, "cashier");
  let refreshes = 0;
  await page.route("**/api/v1/auth/refresh", (route) => {
    expect(route.request().postDataJSON()).toEqual({
      refresh_token: "test-refresh",
    });
    return ++refreshes === 1
      ? route.fulfill({ status: 503, json: {} })
      : route.fulfill({
          json: { access_token: "renewed", refresh_token: "next" },
        });
  });
  const keys: string[] = [];
  await page.route("**/api/v1/sales/item", (route) => {
    const headers = route.request().headers();
    keys.push(headers["idempotency-key"]);
    return headers.authorization === "Bearer renewed"
      ? route.fulfill({ status: 201, json: { id: 12 } })
      : route.fulfill({ status: 401, json: {} });
  });

  await login(page);
  await navigate(page, "Sales");
  const sale = await fillCheckout(page);
  const confirm = sale.getByRole("button", { name: "Confirm", exact: true });
  await confirm.click();
  await expect(sale.getByRole("alert")).toContainText(
    "Could not refresh your session",
  );
  expect(
    await page.evaluate(() => sessionStorage.getItem("gold-refresh")),
  ).toBe("test-refresh");
  await expect(sale.getByLabel("Final price (USD)")).toBeEditable();
  await confirm.click();
  await expect(sale).toHaveCount(0);
  expect(refreshes).toBe(2);
  expect(keys).toEqual([keys[0], keys[0], keys[0]]);
  expect(
    await page.evaluate(() => sessionStorage.getItem("gold-refresh")),
  ).toBe("next");
});

test("a rejected sale permits corrections and a new confirmation", async ({
  page,
}) => {
  await api(page, "cashier");
  const keys: string[] = [];
  await page.route("**/api/v1/sales/item", (route) => {
    const request = route.request();
    keys.push(request.headers()["idempotency-key"]);
    if (keys.length === 1) {
      return route.fulfill({
        status: 422,
        json: { detail: "Check the final price" },
      });
    }
    expect(request.postDataJSON().items[0].sell_price).toBe("225.01");
    return route.fulfill({ status: 201, json: { id: 12 } });
  });
  await login(page);
  await navigate(page, "Sales");
  const sale = await fillCheckout(page);
  const confirm = sale.getByRole("button", { name: "Confirm", exact: true });
  await confirm.click();
  await expect(sale.getByRole("alert")).toContainText("Check the final price");
  await sale.getByLabel("Final price (USD)").fill("225.01");
  await confirm.click();
  await expect(sale).toHaveCount(0);
  expect(keys[0]).not.toBe(keys[1]);
});

test("a delayed response to a closed sale leaves the next checkout open", async ({
  page,
}) => {
  await api(page, "cashier");
  const submitted = Promise.withResolvers<void>();
  const respond = Promise.withResolvers<void>();
  await page.route("**/api/v1/sales/item", async (route) => {
    submitted.resolve();
    await respond.promise;
    await route.fulfill({ status: 201, json: { id: 12 } });
  });

  await login(page);
  await navigate(page, "Sales");
  const sale = await fillCheckout(page);
  await sale.getByRole("button", { name: "Confirm", exact: true }).click();
  await submitted.promise;
  try {
    await sale.getByRole("button", { name: "Close", exact: true }).click();
    await checkoutButton(page).click();
    await sale.getByLabel("Invoice number").fill("NEXT-CUSTOMER");
    const refreshed = page.waitForRequest(
      (request) => new URL(request.url()).pathname === "/api/v1/sales",
    );
    respond.resolve();
    await refreshed;
    await expect(sale.getByLabel("Invoice number")).toHaveValue(
      "NEXT-CUSTOMER",
    );
  } finally {
    respond.resolve();
  }
});
