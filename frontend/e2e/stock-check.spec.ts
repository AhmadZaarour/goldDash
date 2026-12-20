import { expect, test } from "@playwright/test";
import { api, login, navigate } from "./helpers";

test("stock check removes counted pieces and flags duplicate or ambiguous barcodes", async ({
  page,
}) => {
  await api(page);
  await page.route("**/api/v1/operations/overview", (route) =>
    route.fulfill({
      json: {
        cash_usd: "100",
        available_pieces: 2,
        bulk: [],
        gold_replacement: {
          sold_24k: "-2.261",
          purchased_24k: "1.000",
          balance_24k: "-1.261",
        },
      },
    }),
  );
  await page.route("**/api/v1/inventory/stock-check*", (route) =>
    route.fulfill({
      json: {
        items: [
          {
            id: 1,
            barcode: "GI00000001",
            product_name: "Ring",
            weight: "2.500",
            location_id: 1,
          },
          {
            id: 2,
            barcode: "GI00000002",
            product_name: "Bracelet",
            weight: "3.125",
            location_id: 1,
          },
        ],
        other_numeric_barcodes: ["000017"],
      },
    }),
  );
  await login(page);
  await expect(page.getByText("-1.261", { exact: true })).toBeVisible();
  await navigate(page, "Inventory");
  await page.getByRole("button", { name: "Check inventory" }).click();
  const dialog = page.getByRole("dialog", { name: "Check inventory" });
  const barcode = dialog.getByLabel("Scan or enter barcode");
  const scan = async (code: string) => {
    await barcode.fill(code);
    await barcode.press("Enter");
  };
  await expect(
    dialog.getByRole("row").filter({ hasText: "Ring" }),
  ).toBeVisible();
  await scan("000017");
  await expect(dialog.getByRole("status")).toContainText(
    "matches more than one piece",
  );
  await scan("GI00000001");
  await expect(dialog.getByRole("row").filter({ hasText: "Ring" })).toHaveCount(
    0,
  );
  await scan("GI00000001");
  await expect(dialog.getByRole("status")).toContainText("already checked");
  await scan("OUTSIDE-THE-CHECK");
  await expect(dialog.getByRole("status")).toContainText(
    "outside this stock check",
  );
  await scan("000024");
  await expect(dialog.getByRole("status")).toHaveText(
    "All in-stock pieces are accounted for.",
  );
});
