import { test, expect } from "@playwright/test";
import { api, login, navigate } from "./helpers";
test("login, inventory, Arabic RTL and mobile navigation", async ({
  page,
}, info) => {
  await api(page);
  await login(page);
  await navigate(page, "Inventory");
  await expect(
    page.getByText("GI1234567890ABCDEF", { exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "View", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Piece details" }),
  ).toBeVisible();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Close", exact: true })
    .click();
  await page.getByRole("button", { name: "العربية", exact: true }).click();
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  await expect(
    page.getByRole("heading", { name: "المخزون", exact: true }),
  ).toBeVisible();
  const layout = await page.evaluate(() => ({
    width: document.documentElement.scrollWidth,
    viewport: visualViewport?.width ?? innerWidth,
    inner: innerWidth,
    x: scrollX,
  }));
  expect(layout.width, JSON.stringify(layout)).toBeLessThanOrEqual(
    layout.viewport + 1,
  );
  await page.screenshot({
    path: `test-results/${info.project.name}-arabic-inventory.png`,
    fullPage: info.project.name === "desktop",
  });
});
test("desktop sign out stays visible while sidebar links scroll", async ({
  page,
}, info) => {
  test.skip(info.project.name !== "desktop", "Desktop sidebar only");
  await page.setViewportSize({ width: 1280, height: 720 });
  await api(page);
  await login(page);

  const signOut = page.getByRole("button", { name: "Sign out", exact: true });
  await expect(signOut).toBeInViewport({ ratio: 1 });
  const lastLink = page
    .getByRole("navigation")
    .getByRole("link", { name: "Unassigned history", exact: true });
  await lastLink.scrollIntoViewIfNeeded();
  await expect(lastLink).toBeInViewport({ ratio: 1 });
  await expect(signOut).toBeInViewport({ ratio: 1 });
  await signOut.click();
  await expect(
    page.getByRole("button", { name: "Sign in", exact: true }),
  ).toBeVisible();
});
test("saving an unchanged staged image URL keeps the photo", async ({
  page,
}) => {
  await api(page);
  const imageUrl = "/api/v1/media/items/0123456789abcdef0123456789abcdef.jpg";
  const item = {
    id: 1,
    barcode: "GI1234567890ABCDEF",
    product_name: "Classic gold ring",
    base_cost_usd: "165.00",
    status: "in_stock",
    image_url: imageUrl,
  };
  const patches: unknown[] = [];
  await page.route("**/api/v1/inventory/items?**", (route) =>
    route.fulfill({ json: [item] }),
  );
  await page.route("**/api/v1/inventory/items/1/image", async (route) => {
    expect(route.request().method()).toBe("PATCH");
    const body = route.request().postDataJSON();
    patches.push(body);
    if (body.image_url === imageUrl)
      return route.fulfill({
        status: 422,
        json: { detail: "Invalid image URL" },
      });
    return route.fulfill({ json: { ...item, image_url: body.image_url } });
  });

  await login(page);
  await navigate(page, "Inventory");
  await page.getByRole("button", { name: "View", exact: true }).click();
  await page.getByRole("button", { name: "Image URL", exact: true }).click();
  const editor = page.getByRole("dialog", { name: "Update photo" });
  await expect(editor.getByLabel("Image URL")).toHaveValue(imageUrl);
  await editor.getByRole("button", { name: "Save", exact: true }).click();
  await expect(editor).toHaveCount(0);
  expect(patches).toEqual([]);

  await page.getByRole("button", { name: "View", exact: true }).click();
  await page.getByRole("button", { name: "Image URL", exact: true }).click();
  await editor.getByLabel("Image URL").fill("");
  await editor.getByRole("button", { name: "Save", exact: true }).click();
  await expect(editor).toHaveCount(0);
  expect(patches).toEqual([{ image_url: null }]);
});
test("cashier navigation does not expose admin or inventory write controls", async ({
  page,
}) => {
  await api(page, "cashier");
  await page.addInitScript(() =>
    sessionStorage.setItem("gold-workspace", "factory"),
  );
  const overview = page.waitForRequest((req) =>
    req.url().endsWith("/api/v1/operations/overview"),
  );
  await login(page);
  expect((await overview).headers()["x-business-unit"]).toBe("showroom");
  await expect(page.getByLabel("Workspace", { exact: true })).toHaveCount(0);
  await expect(
    page.getByRole("heading", { name: "Monthly profit", exact: true }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("button", {
      name: "Clear all development data",
      exact: true,
    }),
  ).toHaveCount(0);
  await navigate(page, "Inventory");
  await expect(
    page.getByRole("button", { name: "Bulk transfer", exact: true }),
  ).toHaveCount(0);
  const menu = page.getByRole("button", { name: "Menu", exact: true });
  if (await menu.isVisible()) await menu.click();
  await expect(
    page.locator("nav").getByRole("link", { name: "Staff accounts" }),
  ).toHaveCount(0);
  await page.goto("/staff");
  await expect(
    page.getByRole("heading", { name: "Overview", exact: true }),
  ).toBeVisible();
});

test("employees enter Factory and can open only Production and Servicing", async ({
  page,
}) => {
  await api(page, "employee");
  await page.addInitScript(() =>
    sessionStorage.setItem("gold-workspace", "showroom"),
  );
  const production = page.waitForRequest((req) =>
    req.url().includes("/api/v1/operations/production?"),
  );
  await login(page, "Production");
  expect((await production).headers()["x-business-unit"]).toBe("factory");
  await expect(page.getByLabel("Workspace", { exact: true })).toHaveCount(0);
  const menu = page.getByRole("button", { name: "Menu", exact: true });
  if (await menu.isVisible()) await menu.click();
  await expect(page.locator("nav").getByRole("link")).toHaveText([
    "Servicing",
    "Production",
  ]);

  await page.goto("/inventory");
  await expect(page).toHaveURL(/\/production$/);
  await navigate(page, "Servicing");
  await page.reload();
  await expect(
    page.getByRole("heading", { name: "Servicing", exact: true }),
  ).toBeVisible();
});

test("supplier balances, shortage warning and full settlement", async ({
  page,
}, info) => {
  await api(page);
  let settled = false;
  let cash = "20.00";
  let submitted: Record<string, unknown> | undefined;
  const balance = () => ({
    supplier_id: 1,
    making_usd: settled ? "0.00" : "30.00",
    gold_24k: settled ? "0.000" : "2.000",
    gold_grams_by_purity: { "1": settled ? "0.000" : "2.000" },
    is_settled: settled,
  });
  await page.route("**/api/v1/suppliers/1/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    let body: unknown = [];
    if (path.endsWith("/balance")) body = balance();
    else if (path.endsWith("/availability"))
      body = { cash_usd: cash, gold_grams_by_purity: { "1": "2.000" } };
    else if (path.endsWith("/settlements")) {
      submitted = route.request().postDataJSON();
      settled = true;
      body = balance();
    }
    await route.fulfill({ json: body, headers: { "X-Total-Count": "0" } });
  });
  await login(page);
  await navigate(page, "Suppliers");
  await page.getByRole("button", { name: "View", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "We owe the supplier", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "The supplier owes us", exact: true }),
  ).toBeVisible();
  await page
    .getByRole("button", { name: "Record settlement", exact: true })
    .click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Location", { exact: true }).selectOption("1");
  await dialog.getByLabel("Payment purity", { exact: true }).selectOption("1");
  await dialog.getByLabel("Physical gold (g)", { exact: true }).fill("1");
  await dialog.getByLabel("Making charge (USD)", { exact: true }).fill("5");
  await expect(
    dialog.getByLabel("Settle account in full", { exact: true }),
  ).toBeDisabled();
  await expect(
    dialog.getByRole("button", { name: "Record settlement", exact: true }),
  ).toBeEnabled();
  await dialog.getByLabel("Physical gold (g)", { exact: true }).fill("2");
  await dialog.getByLabel("Making charge (USD)", { exact: true }).fill("30");
  await expect(dialog.getByRole("alert")).toHaveText(
    "Not enough cash or bulk gold at this location.",
  );
  await expect(
    dialog.getByRole("button", { name: "Record settlement", exact: true }),
  ).toBeDisabled();
  cash = "100.00";
  // Changing the bucket refreshes the availability rather than using an old quote.
  await dialog.getByLabel("Placement", { exact: true }).selectOption("factory");
  await expect(
    dialog.getByLabel("Settle account in full", { exact: true }),
  ).toBeEnabled();
  await dialog.getByLabel("Settle account in full", { exact: true }).check();
  await page.screenshot({
    path: `test-results/${info.project.name}-supplier-settlement.png`,
  });
  await dialog
    .getByRole("button", { name: "Record settlement", exact: true })
    .click();
  await expect(page.getByRole("status")).toHaveText("Fully settled");
  expect(submitted).toMatchObject({
    direction: "sent",
    location_id: 1,
    purity_id: 1,
    placement: "factory",
    making_usd: "30",
    gold_grams: "2",
    close_account: true,
  });
  await page.getByRole("button", { name: "العربية", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "مستحقات المورد علينا", exact: true }),
  ).toBeVisible();
});

test("monthly profit filters, breakdown and Arabic layout", async ({
  page,
}, info) => {
  await page.clock.setFixedTime(new Date("2026-05-31T21:30:00Z"));
  await api(page);
  const initialReport = page.waitForRequest((request) => {
    const url = new URL(request.url());
    return url.pathname.endsWith("/insights/monthly-profit");
  });
  await login(page);
  expect(new URL((await initialReport).url()).searchParams.has("month")).toBe(
    false,
  );
  await expect(
    page.getByRole("heading", { name: "Monthly profit", exact: true }),
  ).toBeVisible();
  await expect(page.getByLabel("Month", { exact: true })).toHaveValue(
    "2026-06",
  );
  await expect(page.getByText("$140.00", { exact: true })).toBeVisible();
  const request = page.waitForRequest((r) =>
    r.url().includes("/insights/monthly-profit?month=2026-04"),
  );
  await page.getByLabel("Month", { exact: true }).fill("2026-04");
  await request;
  const next = page.waitForRequest((r) =>
    r.url().includes("/insights/monthly-profit?month=2026-04&location_id=1"),
  );
  // The dashboard's cash selector and the report selector intentionally use separate locations.
  const panel = page.locator("section.panel").filter({
    has: page.getByRole("heading", { name: "Monthly profit", exact: true }),
  });
  await panel.getByLabel("Location", { exact: true }).selectOption("1");
  await next;
  await expect(
    panel.getByText("Supplier trades — separate from profit", { exact: true }),
  ).toBeVisible();
  await expect(panel.getByText("$285.00", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "العربية", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "الربح الشهري", exact: true }),
  ).toBeVisible();
  await page.screenshot({
    path: `test-results/${info.project.name}-monthly-profit-arabic.png`,
    fullPage: info.project.name === "desktop",
  });
  const layout = await page.evaluate(() => ({
    width: document.documentElement.scrollWidth,
    viewport: visualViewport?.width ?? innerWidth,
  }));
  expect(layout.width).toBeLessThanOrEqual(layout.viewport + 1);
});

test("development reset requires exact confirmation and refreshes dashboard", async ({
  page,
}) => {
  await api(page);
  let cleared = false,
    resetCalls = 0;
  await page.route("**/api/v1/development/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("reset-status"))
      await route.fulfill({ json: { enabled: true } });
    else {
      expect(route.request().method()).toBe("POST");
      expect(route.request().postDataJSON()).toEqual({
        confirmation: "CLEAR DEVELOPMENT DATA",
      });
      cleared = true;
      resetCalls++;
      await route.fulfill({
        json: {
          cleared: true,
          photos_removed: 0,
          photo_cleanup_complete: true,
        },
      });
    }
  });
  await page.route("**/api/v1/operations/overview", (route) =>
    route.fulfill({
      json: { cash_usd: "0", available_pieces: cleared ? 0 : 1, bulk: [] },
    }),
  );
  await page.route("**/api/v1/inventory/items?**", async (route) => {
    if (cleared)
      await route.fulfill({ json: [], headers: { "X-Total-Count": "0" } });
    else await route.fallback();
  });
  await login(page);
  await page
    .getByRole("button", { name: "Clear all development data", exact: true })
    .click();
  const dialog = page.getByRole("dialog");
  await expect(
    dialog.getByRole("button", {
      name: "Delete development data",
      exact: true,
    }),
  ).toBeDisabled();
  await dialog
    .getByLabel("Confirmation phrase", { exact: true })
    .fill("clear development data");
  await expect(
    dialog.getByRole("button", {
      name: "Delete development data",
      exact: true,
    }),
  ).toBeDisabled();
  await dialog.getByRole("button", { name: "Cancel", exact: true }).click();
  expect(resetCalls).toBe(0);
  await page
    .getByRole("button", { name: "Clear all development data", exact: true })
    .click();
  await dialog
    .getByLabel("Confirmation phrase", { exact: true })
    .fill("CLEAR DEVELOPMENT DATA");
  await dialog
    .getByRole("button", { name: "Delete development data", exact: true })
    .click();
  await expect(
    page.getByRole("status").filter({ hasText: "Development data cleared." }),
  ).toHaveText("Development data cleared. Staff accounts are preserved.");
  await expect(
    page
      .locator(".stat")
      .filter({ has: page.getByText("Available pieces", { exact: true }) })
      .locator("strong"),
  ).toHaveText("0");
  expect(resetCalls).toBe(1);
  await page.getByRole("button", { name: "العربية", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "مسح جميع بيانات التطوير", exact: true }),
  ).toBeVisible();
});

test("inventory table omits base cost and checkout updates it live", async ({
  page,
}) => {
  await api(page, "cashier");
  await page.clock.install();
  let gramPrice = "100";
  await page.route("**/api/v1/gold-price", async (route) => {
    const quote = {
      ounce_usd: "3047.8",
      gram_24k_usd: "98",
      gram_21k_usd: "86.18",
      gram_18k_usd: "73.87",
      fetched_at: await page.evaluate(() => new Date().toISOString()),
      stale: false,
    };
    await route.fulfill({
      json: {
        ...quote,
        customer_sell: {
          ...quote,
          ounce_usd: String(Number(gramPrice) * 31.1),
          gram_24k_usd: gramPrice,
          available: true,
        },
      },
    });
  });
  await login(page);
  await navigate(page, "Inventory");
  const inventory = page.getByRole("table");
  await expect(
    inventory.getByText("Classic gold ring", { exact: true }),
  ).toBeVisible();
  await expect(
    inventory.getByText("Base cost (USD)", { exact: true }),
  ).toHaveCount(0);
  await expect(inventory.getByText("$165.00", { exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "View", exact: true }).click();
  let dialog = page.getByRole("dialog");
  let reference = dialog.getByRole("region", {
    name: "Piece cost reference",
    exact: true,
  });
  await expect(reference.getByText("2.500 g", { exact: true })).toBeVisible();
  await expect(reference.getByText("$165.00", { exact: true })).toBeVisible();
  await dialog.getByRole("button", { name: "Close", exact: true }).click();
  await navigate(page, "Sales");
  await page
    .getByRole("button", { name: "Customer sale", exact: true })
    .click();
  dialog = page.getByRole("dialog");
  await dialog.getByLabel("Location", { exact: true }).selectOption("1");
  await dialog.getByLabel("Product", { exact: true }).selectOption("1");
  reference = dialog.getByRole("region", {
    name: "Piece cost reference",
    exact: true,
  });
  await expect(reference.getByText("$265.00", { exact: true })).toBeVisible();
  await expect(reference.getByText("2.500 g", { exact: true })).toBeVisible();
  await expect(
    dialog.getByLabel("Gold price / gram", { exact: true }),
  ).toHaveCount(0);
  await expect(
    dialog.getByLabel("Calculated gold price / gram", { exact: true }),
  ).toHaveText("100.0000");
  const finalPrice = dialog.getByLabel("Final price (USD)", { exact: true });
  await expect(finalPrice).toHaveValue("");
  await finalPrice.fill("400");
  gramPrice = "120";
  await page.clock.fastForward(30_000);
  await expect(reference.getByText("$315.00", { exact: true })).toBeVisible();
  await expect(finalPrice).toHaveValue("400");
  await dialog.getByRole("button", { name: "Close", exact: true }).click();
  await page.getByRole("button", { name: "العربية", exact: true }).click();
  // Return to inventory to verify the bilingual label without submitting a sale.
  await navigate(page, "المخزون");
  await page.getByRole("button", { name: "عرض", exact: true }).click();
  await expect(
    page.getByText("التكلفة الأساسية (دولار)", { exact: true }).last(),
  ).toBeVisible();
});

test("live gold dashboard and cashier walk-in bulk purchase", async ({
  page,
}) => {
  await api(page, "cashier");
  await page.route("**/api/v1/products?**", (route) =>
    route.fulfill({
      json: [
        {
          id: 2,
          name: "Bulk gold",
          sku: "BULK",
          inventory_type: "bulk",
          purity_id: 1,
        },
      ],
      headers: { "X-Total-Count": "1" },
    }),
  );
  let submitted: Record<string, unknown> | undefined;
  await page.route("**/api/v1/purchases/customer-stock", async (route) => {
    submitted = route.request().postDataJSON();
    expect(route.request().headers()["idempotency-key"]).toBeTruthy();
    await route.fulfill({
      status: 201,
      json: { id: 7, source: "customer", paid_usd: "250", location_id: 1 },
    });
  });
  await login(page);
  const gold = page.locator("section.panel").filter({
    has: page.getByRole("heading", { name: "Live gold price", exact: true }),
  });
  await expect(gold.getByText("$3110.00", { exact: true })).toBeVisible();
  await expect(gold.getByText("$100.00", { exact: true })).toBeVisible();
  await navigate(page, "Purchases");
  await page
    .getByRole("button", { name: "Customer bulk purchase", exact: true })
    .click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByLabel("Supplier", { exact: true })).toHaveCount(0);
  await expect(dialog.getByLabel("Customer", { exact: true })).toHaveCount(0);
  await dialog.getByLabel("Location", { exact: true }).selectOption("1");
  await dialog.getByLabel("Product", { exact: true }).selectOption("2");
  await dialog.getByLabel("Weight (g)", { exact: true }).fill("5");
  await expect(
    dialog.getByLabel("Calculated gold price / gram", { exact: true }),
  ).toHaveText("100.0000");
  await dialog.getByLabel("Total paid (USD)", { exact: true }).fill("250");
  await dialog.getByRole("button", { name: "Confirm", exact: true }).click();
  await expect(dialog).toHaveCount(0);
  expect(submitted).toMatchObject({
    location_id: 1,
    product_id: 2,
    weight: "5",
    paid_usd: "250",
    placement: "showroom",
  });
  expect(submitted).not.toHaveProperty("supplier_id");
  expect(submitted).not.toHaveProperty("customer_id");
});

test("cashier can seed opening bulk inventory at zero USD", async ({
  page,
}) => {
  await api(page, "cashier");
  await page.route("**/api/v1/products?**", (route) =>
    route.fulfill({
      json: [
        {
          id: 2,
          name: "Bulk gold",
          sku: "BULK",
          inventory_type: "bulk",
          purity_id: 1,
        },
      ],
      headers: { "X-Total-Count": "1" },
    }),
  );
  let submitted: Record<string, unknown> | undefined;
  await page.route("**/api/v1/purchases/customer-stock", async (route) => {
    submitted = route.request().postDataJSON();
    expect(route.request().headers()["idempotency-key"]).toBeTruthy();
    await route.fulfill({
      status: 201,
      json: { id: 7, source: "opening", paid_usd: "0", location_id: 1 },
    });
  });
  await login(page);
  const gold = page.locator("section.panel").filter({
    has: page.getByRole("heading", { name: "Live gold price", exact: true }),
  });
  await expect(gold.getByText("$3110.00", { exact: true })).toBeVisible();
  await expect(gold.getByText("$100.00", { exact: true })).toBeVisible();
  await navigate(page, "Purchases");
  await page
    .getByRole("button", { name: "Customer bulk purchase", exact: true })
    .click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByLabel("Supplier", { exact: true })).toHaveCount(0);
  await expect(dialog.getByLabel("Customer", { exact: true })).toHaveCount(0);
  await dialog.getByLabel("Location", { exact: true }).selectOption("1");
  await dialog.getByLabel("Product", { exact: true }).selectOption("2");
  await dialog.getByLabel("Weight (g)", { exact: true }).fill("5");
  await dialog.getByLabel("Total paid (USD)", { exact: true }).fill("0");
  await expect(
    dialog.getByText(
      "Enter 0 USD for opening stock. No cash payment or supplier debt is recorded.",
      { exact: true },
    ),
  ).toBeVisible();
  await dialog.getByRole("button", { name: "Confirm", exact: true }).click();
  await expect(dialog).toHaveCount(0);
  expect(submitted).toMatchObject({
    location_id: 1,
    product_id: 2,
    weight: "5",
    paid_usd: "0",
    placement: "showroom",
  });
  expect(submitted).not.toHaveProperty("supplier_id");
  expect(submitted).not.toHaveProperty("customer_id");
});

test("item purchase uses one invoice gold charge and offers camera upload", async ({
  page,
}) => {
  await api(page);
  let submitted: Record<string, unknown> | undefined;
  await page.route("**/api/v1/purchases/item", async (route) => {
    submitted = route.request().postDataJSON();
    await route.fulfill({ status: 201, json: { id: 8, location_id: 1 } });
  });
  await login(page);
  await navigate(page, "Purchases");
  await expect(
    page.getByRole("button", { name: "Bulk purchase", exact: true }),
  ).toHaveCount(0);
  await page
    .getByRole("button", { name: "Item purchase", exact: true })
    .click();
  const dialog = page.getByRole("dialog", {
    name: "Item purchase",
    exact: true,
  });
  await expect(
    dialog.getByLabel("Gold charge (g)", { exact: true }),
  ).toHaveCount(0);
  await expect(dialog.getByLabel("Take / choose photo")).toHaveAttribute(
    "capture",
    "environment",
  );
  await dialog.getByLabel("Location", { exact: true }).selectOption("1");
  await dialog.getByLabel("Supplier", { exact: true }).selectOption("1");
  await dialog.getByLabel("Product", { exact: true }).selectOption("1");
  await dialog.getByLabel("Weight (g)", { exact: true }).fill("2.5");
  await expect(
    dialog.getByLabel("Gold price / gram", { exact: true }),
  ).toHaveCount(0);
  await expect(
    dialog.getByLabel("Calculated gold price / gram", { exact: true }),
  ).toHaveText("100.0000");
  await dialog.getByLabel("Making charge (USD/g)", { exact: true }).fill(".");
  await expect(
    dialog.getByLabel("Total making charge (USD)", { exact: true }),
  ).toHaveText("—");
  await dialog.getByLabel("Making charge (USD/g)", { exact: true }).fill("5");
  await expect(
    dialog.getByLabel("Invoice making charge (USD)", { exact: true }),
  ).toHaveText("12.50");
  await expect(
    dialog.getByLabel("Total making charge (USD)", { exact: true }),
  ).toHaveText("12.50");
  await dialog.getByRole("button", { name: "Confirm", exact: true }).click();
  await expect(dialog).toHaveCount(0);
  expect(submitted?.total_gold_charge_grams).toBe("2.5");
  expect((submitted?.items as Record<string, unknown>[])[0]).not.toHaveProperty(
    "gold_price_per_gram",
  );
  expect((submitted?.items as Record<string, unknown>[])[0]).not.toHaveProperty(
    "gold_charge_in_grams",
  );
});

test("factory sells gold by purity and weight with per-gram making charges", async ({
  page,
}) => {
  await api(page);
  await login(page);
  await page.getByLabel("Workspace", { exact: true }).selectOption("factory");
  await navigate(page, "Sales");
  await expect(
    page.getByRole("heading", { name: "Supplier sales", exact: true }),
  ).toBeVisible();
  await page
    .getByRole("button", { name: "Sell to supplier", exact: true })
    .click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByLabel("Supplier", { exact: true })).toBeVisible();
  await expect(
    dialog.getByLabel("Making charge / gram (USD)", { exact: true }),
  ).toBeVisible();
});

test("purchase details distinguish 5g physical weight from 4.397g 24K charge", async ({
  page,
}) => {
  await api(page);
  await page.route("**/api/v1/purchases?**", (route) =>
    route.fulfill({
      json: [
        {
          id: 9,
          invoice_number: "MIXED",
          location_id: 1,
          created_at: new Date().toISOString(),
        },
      ],
      headers: { "X-Total-Count": "1" },
    }),
  );
  await page.route("**/api/v1/purchases/items/9", (route) =>
    route.fulfill({
      json: [
        {
          id: 31,
          product_id: 1,
          weight: "5.000",
          gold_charge_in_grams: "5.250",
          gold_charge_24k: "4.397",
          making_charge: "0.00",
        },
      ],
    }),
  );
  await login(page);
  await navigate(page, "Purchases");
  await page.getByRole("button", { name: "View", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByText("Weight (g)", { exact: true })).toBeVisible();
  await expect(dialog.getByText("5.000", { exact: true })).toBeVisible();
  await expect(
    dialog.getByText("Gold charge (24K equivalent g)", { exact: true }),
  ).toBeVisible();
  await expect(dialog.getByText("4.397", { exact: true })).toBeVisible();
  await expect(dialog.getByText("5.250", { exact: true })).toHaveCount(0);
});

test("workspace switch scopes requests and exposes factory production and seeding", async ({
  page,
}) => {
  await api(page);
  await login(page);
  const request = page.waitForRequest(
    (r) =>
      r.url().includes("/operations/overview") &&
      r.headers()["x-business-unit"] === "factory",
  );
  await page.getByLabel("Workspace", { exact: true }).selectOption("factory");
  await request;
  await navigate(page, "Production");
  await expect(
    page.getByRole("heading", { name: "Production", exact: true }),
  ).toBeVisible();
  await navigate(page, "Opening balances");
  await expect(
    page.getByRole("heading", { name: "Opening balances", exact: true }),
  ).toBeVisible();
  await page.getByLabel("Workspace", { exact: true }).selectOption("showroom");
  const menu = page.getByRole("button", { name: "Menu", exact: true });
  if (await menu.isVisible()) await menu.click();
  await expect(
    page.locator("nav").getByRole("link", { name: "Production", exact: true }),
  ).toHaveCount(0);
});

test("admin seeds factory cash and gold then records production", async ({
  page,
}) => {
  await api(page);
  const writes: Record<string, unknown>[] = [];
  await page.route("**/api/v1/operations/**", async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    expect(route.request().headers()["x-business-unit"]).toBe("factory");
    expect(route.request().headers()["idempotency-key"]).toBeTruthy();
    writes.push(route.request().postDataJSON());
    await route.fulfill({
      status: 201,
      json: { id: 1, kind: "recorded", message: "Recorded" },
    });
  });
  await login(page);
  await page.getByLabel("Workspace", { exact: true }).selectOption("factory");
  await navigate(page, "Opening balances");
  await page
    .getByRole("button", { name: "Set opening balances", exact: true })
    .click();
  let dialog = page.getByRole("dialog");
  await dialog.getByLabel("Location", { exact: true }).selectOption("1");
  await dialog.getByLabel("Cash (USD)", { exact: true }).fill("1000");
  await dialog
    .getByLabel("Reason / notes", { exact: true })
    .fill("Starting capital");
  await dialog
    .getByRole("button", { name: "Add gold line", exact: true })
    .click();
  await dialog.getByLabel("Purity", { exact: true }).selectOption("1");
  await dialog.getByLabel("Weight (g)", { exact: true }).fill("100");
  await dialog
    .getByLabel("Recorded gold value (USD)", { exact: true })
    .fill("5000");
  await dialog.getByRole("button", { name: "Confirm", exact: true }).click();
  await expect(dialog).toHaveCount(0);
  expect(writes[0]).toMatchObject({
    cash_usd: "1000",
    gold: [{ purity_id: 1, weight: "100", value_usd: "5000" }],
  });
  await navigate(page, "Production");
  await page
    .getByRole("button", { name: "Start production", exact: true })
    .click();
  dialog = page.getByRole("dialog");
  await dialog.getByLabel("Location", { exact: true }).selectOption("1");
  await dialog
    .getByLabel("Production costs paid (USD)", { exact: true })
    .fill("20");
  await dialog.getByLabel("Purity", { exact: true }).selectOption("1");
  await dialog.getByLabel("Weight (g)", { exact: true }).nth(0).fill("5");
  await expect(dialog.getByLabel("Product", { exact: true })).toHaveCount(0);
  await dialog
    .getByRole("button", { name: "Start production", exact: true })
    .click();
  await expect(
    page.getByRole("dialog", { name: "Production batch", exact: true }),
  ).toBeVisible();
  expect(writes[1]).toMatchObject({
    direct_cost_usd: "20",
    inputs: [{ purity_id: 1, weight: "5" }],
  });
  expect(writes[1]).not.toHaveProperty("pieces");
});
