import { expect, test } from "@playwright/test";
import { api, login, navigate } from "./helpers";

test("search finds a sold piece or purchase by item details", async ({
  page,
}) => {
  await api(page);
  const piece = {
    id: 3,
    barcode: "GI123456",
    product_name: "Wedding ring",
    sku: "RING-01",
    weight: "2.125",
    karat: 18,
  };
  for (const book of ["sales", "purchases"]) {
    await page.route(`**/api/v1/${book}?**`, (route) => {
      const query = new URL(route.request().url()).searchParams.get("q");
      const matched = query === (book === "sales" ? piece.barcode : "2.125 g");
      return route.fulfill({
        json: matched ? [{ id: 7, invoice_number: "INVOICE-007" }] : [],
        headers: { "X-Total-Count": matched ? "1" : "0" },
      });
    });
  }
  await page.route("**/api/v1/sales/item/7", (route) =>
    route.fulfill({
      json: [{ ...piece, inventory_item_id: 5, sell_price: "550" }],
    }),
  );
  await page.route("**/api/v1/purchases/items/7", (route) =>
    route.fulfill({ json: [piece] }),
  );
  await login(page);
  for (const [pageName, term] of [
    ["Sales", piece.barcode],
    ["Purchases", "2.125 g"],
  ]) {
    await navigate(page, pageName);
    await page
      .getByPlaceholder("Invoice, barcode, product, weight or karat")
      .fill(term);
    const invoice = page.getByRole("row").filter({ hasText: "INVOICE-007" });
    await invoice.getByRole("button", { name: "View", exact: true }).click();
    const dialog = page.getByRole("dialog");
    for (const detail of [
      piece.barcode,
      piece.product_name,
      piece.weight,
      "18K",
    ])
      await expect(dialog.getByText(detail, { exact: true })).toBeVisible();
    await dialog.getByRole("button", { name: "Close", exact: true }).click();
  }
});

test("profit reports can switch between month and day", async ({ page }) => {
  await api(page);
  await login(page);
  const period = page.getByRole("combobox", { name: "Period", exact: true });
  await period.selectOption("day");
  await expect(
    page.getByRole("heading", { name: "Daily profit", exact: true }),
  ).toBeVisible();
  const day = page.getByLabel("Day", { exact: true });
  await expect(day).toHaveValue("2026-06-01");
  const showroomReport = page.waitForRequest((request) =>
    request.url().includes("/insights/daily-profit?day=2026-04-02"),
  );
  await day.fill("2026-04-02");
  await showroomReport;
  await expect(page.getByText("$140.00", { exact: true })).toBeVisible();
  await period.selectOption("month");
  await expect(
    page.getByRole("heading", { name: "Monthly profit", exact: true }),
  ).toBeVisible();

  await navigate(page, "Workspace reports");
  await period.selectOption("day");
  const workspaceReport = page.waitForRequest((request) =>
    request
      .url()
      .includes("/operations/daily-profit?day=2026-04-02&company=false"),
  );
  await page.getByLabel("Day", { exact: true }).fill("2026-04-02");
  await workspaceReport;
  await expect(page.getByText("$240.00", { exact: true })).toBeVisible();
});
