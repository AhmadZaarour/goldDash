import { expect, test } from "@playwright/test";
import { api, login, navigate } from "./helpers";

test("a saved showroom receipt retries only its exact inventory label reads", async ({
  page,
}) => {
  await api(page);
  const pieces = [
    { id: 81, barcode: "GI01ABCD89", product_name: "Gold ring", weight: "4" },
    { id: 78, barcode: "GI02WXYZ34", product_name: "Gold ring", weight: "6" },
  ];
  let pending = [
    { id: 1, invoice_id: 17, purity_id: 1, remaining_weight: "10" },
  ];
  await page.route("**/api/v1/operations/pending-receipts", (route) =>
    route.fulfill({ json: pending }),
  );
  const writeKeys: (string | undefined)[] = [];
  await page.route(
    "**/api/v1/operations/weight-internal-invoices/17/receive",
    (route) => {
      expect(route.request().method()).toBe("POST");
      writeKeys.push(route.request().headers()["idempotency-key"]);
      if (writeKeys.length === 1) return route.abort("failed");
      pending = [];
      return route.fulfill({
        status: 201,
        json: { id: 17, inventory_item_ids: pieces.map(({ id }) => id) },
      });
    },
  );
  const readIds: number[] = [];
  let readsUnavailable = true;
  await page.route(/\/api\/v1\/inventory\/items\/\d+$/, (route) => {
    expect(route.request().method()).toBe("GET");
    const id = Number(
      new URL(route.request().url()).pathname.split("/").at(-1),
    );
    readIds.push(id);
    const item = pieces.find((piece) => piece.id === id);
    expect(item).toBeDefined();
    if (readsUnavailable && id === pieces[0].id) {
      return route.fulfill({
        status: 503,
        json: { detail: "Label records unavailable" },
      });
    }
    return route.fulfill({ json: item });
  });

  await login(page);
  await navigate(page, "Inventory");
  const register = "Register received pieces";
  await page.getByRole("button", { name: register, exact: true }).click();
  const receipt = page.getByRole("dialog", { name: register, exact: true });
  await receipt.getByRole("button", { name: "Add piece", exact: true }).click();
  for (const [index, piece] of pieces.entries()) {
    await receipt
      .getByLabel("Product", { exact: true })
      .nth(index)
      .selectOption("1");
    await receipt
      .getByLabel("Weight (g)", { exact: true })
      .nth(index)
      .fill(piece.weight);
  }
  const submit = receipt.getByRole("button", { name: register, exact: true });
  await submit.click();
  await expect(receipt.getByRole("alert")).toBeVisible();
  expect(readIds).toHaveLength(0);
  await submit.click();

  const saved = page.getByRole("dialog", {
    name: "Showroom pieces registered",
    exact: true,
  });
  await expect(receipt).toHaveCount(0);
  await expect(saved.getByRole("alert")).toContainText(
    "Label records unavailable",
  );
  const print = saved.getByRole("button", {
    name: "Print labels",
    exact: true,
  });
  await expect(print).toHaveCount(0);
  await expect.poll(() => new Set(readIds).size).toBe(2);
  const readsBeforeRetry = readIds.length;
  readsUnavailable = false;
  await saved.getByRole("button", { name: "Try again", exact: true }).click();
  for (const [index, piece] of pieces.entries())
    await expect(saved.getByRole("listitem").nth(index)).toContainText(
      piece.barcode,
    );
  await expect(print).toBeVisible();
  expect(writeKeys[0]).toBeTruthy();
  expect(writeKeys).toEqual([writeKeys[0], writeKeys[0]]);
  expect(readIds.slice(readsBeforeRetry).sort()).toEqual([78, 81]);
  await saved.getByRole("button", { name: "Close", exact: true }).click();
  await expect(saved).toHaveCount(0);
});
