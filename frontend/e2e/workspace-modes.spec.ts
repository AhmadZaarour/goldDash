import { expect, test } from "@playwright/test";
import { api, login, navigate } from "./helpers";

for (const mode of ["showroom", "factory"] as const) {
  test(`${mode} alone constrains navigation, sessions and staff roles`, async ({
    page,
  }) => {
    const factory = mode === "factory";
    const other = factory ? "showroom" : "factory";
    await api(page);
    await page.addInitScript(
      (saved) => sessionStorage.setItem("gold-workspace", saved),
      other,
    );
    await page.route("**/api/v1/auth/me", async (route) => {
      expect(route.request().headers()["x-business-unit"]).toBeUndefined();
      await route.fulfill({
        json: {
          id: 1,
          username: "Owner",
          role: "admin",
          workspace_mode: mode,
          workspace_access: mode,
        },
      });
    });
    const requests: string[] = [];
    const wrongWorkspace: string[] = [];
    page.on("request", (req) => {
      const path = new URL(req.url()).pathname;
      if (path.startsWith("/api/v1/") && !path.startsWith("/api/v1/auth/")) {
        requests.push(path);
        if (req.headers()["x-business-unit"] !== mode)
          wrongWorkspace.push(path);
      }
    });
    await login(page);
    await expect(page.locator(".workspace-banner")).toHaveText(
      factory ? "Factory" : "Showroom",
    );
    await expect(page.locator(".workspace-picker")).toHaveCount(0);
    await expect(
      page.locator('nav a[href="/internal"], nav a[href="/legacy"]'),
    ).toHaveCount(0);
    await expect(page.locator('nav a[href="/production"]')).toHaveCount(
      factory ? 1 : 0,
    );
    await expect(
      page.getByText("Available pieces", { exact: true }),
    ).toHaveCount(factory ? 0 : 1);

    await navigate(page, "Inventory");
    if (factory) {
      await expect(
        page.getByRole("heading", { name: "Factory gold inventory" }),
      ).toBeVisible();
      await navigate(page, "Production");
      await expect(
        page.getByRole("heading", { name: "Production", exact: true }),
      ).toBeVisible();
    } else {
      await page
        .getByRole("button", { name: "Bulk transfer", exact: true })
        .click();
      await expect(
        page.getByRole("dialog").getByLabel("Placement"),
      ).toHaveCount(0);
      await page
        .getByRole("dialog")
        .getByRole("button", { name: "Close", exact: true })
        .click();
    }

    await navigate(page, "Purchases");
    await expect(
      page.getByRole("button", { name: "Customer bulk purchase" }),
    ).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Item purchase" }),
    ).toHaveCount(factory ? 0 : 1);
    await navigate(page, "Opening balances");
    await expect(
      page.getByRole("button", { name: /Transfer cash|Transfer gold/ }),
    ).toHaveCount(0);
    await navigate(page, "Workspace reports");
    await expect(page.getByText("Combined business")).toHaveCount(0);
    await navigate(page, "Staff accounts");
    const role = page.getByLabel("Role", { exact: true });
    await expect(role).toHaveValue(factory ? "employee" : "cashier");
    await expect(
      role.locator(`option[value="${factory ? "cashier" : "employee"}"]`),
    ).toHaveCount(0);

    // A saved link and the workspace from a previous deployment must not override the profile.
    await page.goto(factory ? "/internal" : "/production");
    await expect(
      page.getByRole("heading", { name: "Overview", exact: true }),
    ).toBeVisible();
    await expect(page).toHaveURL("/");
    expect(
      await page.evaluate(() => sessionStorage.getItem("gold-workspace")),
    ).toBe(mode);
    expect(wrongWorkspace).toEqual([]);
    expect(requests).toContain("/api/v1/operations/overview");
    expect(requests).not.toContain("/api/v1/operations/pending-receipts");
    expect(requests).not.toContain(
      factory ? "/api/v1/inventory/items" : "/api/v1/operations/production",
    );
  });
}
