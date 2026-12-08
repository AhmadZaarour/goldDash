import { expect, test } from "@playwright/test";
import { api, login, navigate } from "./helpers";

const pieces = [
  {
    id: 80,
    barcode: "GI01ABCD89",
    product_name: "Classic gold ring",
    sku: "RING-01",
    weight: "2.500",
    status: "in_stock",
    location_id: 1,
  },
  {
    id: 81,
    barcode: "GI02WXYZ34",
    product_name: "Classic gold ring",
    sku: "RING-01",
    weight: "3.000",
    status: "in_stock",
    location_id: 1,
  },
];

test("purchase replay opens the saved labels and retries only the label read", async ({
  page,
}) => {
  await api(page);
  const purchaseKeys: (string | undefined)[] = [];
  await page.route("**/api/v1/purchases/item", (route) => {
    purchaseKeys.push(route.request().headers()["idempotency-key"]);
    if (purchaseKeys.length === 1) return route.abort("failed");
    return route.fulfill({ status: 201, json: { id: 42, location_id: 1 } });
  });
  const labelReads: URL[] = [];
  await page.route("**/api/v1/inventory/items?**", (route) => {
    const url = new URL(route.request().url());
    if (!url.searchParams.has("purchase_id")) return route.fallback();
    labelReads.push(url);
    if (labelReads.length === 1)
      return route.fulfill({
        status: 503,
        json: { detail: "Label records unavailable" },
      });
    return route.fulfill({ json: pieces });
  });

  await login(page);
  await navigate(page, "Purchases");
  await page
    .getByRole("button", { name: "Item purchase", exact: true })
    .click();
  const purchase = page.getByRole("dialog", {
    name: "Item purchase",
    exact: true,
  });
  await purchase.getByLabel("Location", { exact: true }).selectOption("1");
  await purchase.getByLabel("Supplier", { exact: true }).selectOption("1");
  await purchase
    .getByRole("button", { name: "Add piece", exact: true })
    .click();
  for (const [index, piece] of pieces.entries()) {
    await purchase
      .getByLabel("Product", { exact: true })
      .nth(index)
      .selectOption("1");
    await purchase
      .getByLabel("Weight (g)", { exact: true })
      .nth(index)
      .fill(piece.weight);
    await purchase
      .getByLabel("Making charge (USD/g)", { exact: true })
      .nth(index)
      .fill("5");
  }
  const confirm = purchase.getByRole("button", {
    name: "Confirm",
    exact: true,
  });
  await confirm.click();
  await expect(purchase.getByRole("alert")).toBeVisible();
  expect(labelReads).toHaveLength(0);
  await confirm.click();

  const saved = page.getByRole("dialog", {
    name: "Purchase saved",
    exact: true,
  });
  await expect(purchase).toHaveCount(0);
  await expect(saved.getByRole("alert")).toContainText(
    "Label records unavailable",
  );
  await expect(
    saved.getByRole("button", { name: "Print labels", exact: true }),
  ).toHaveCount(0);
  await saved.getByRole("button", { name: "Try again", exact: true }).click();
  for (const piece of pieces)
    await expect(saved.getByText(piece.barcode, { exact: true })).toBeVisible();
  await expect(
    saved.getByRole("button", { name: "Print labels", exact: true }),
  ).toBeVisible();
  expect(purchaseKeys[0]).toBeTruthy();
  expect(purchaseKeys).toEqual([purchaseKeys[0], purchaseKeys[0]]);
  expect(labelReads.map((url) => url.searchParams.get("purchase_id"))).toEqual([
    "42",
    "42",
  ]);
});

test("inventory piece details offers a label reprint for its saved barcode", async ({
  page,
}) => {
  await api(page);
  await page.route("**/api/v1/inventory/items?**", (route) =>
    route.fulfill({ json: [pieces[0]] }),
  );
  await login(page);
  await navigate(page, "Inventory");
  const row = page.getByRole("row").filter({ hasText: pieces[0].barcode });
  await row.getByRole("button", { name: "View", exact: true }).click();
  const details = page.getByRole("dialog", {
    name: "Piece details",
    exact: true,
  });
  await expect(
    details.getByText(pieces[0].barcode, { exact: true }),
  ).toBeVisible();
  await expect(
    details.getByRole("button", { name: "Reprint label", exact: true }),
  ).toBeVisible();
});
