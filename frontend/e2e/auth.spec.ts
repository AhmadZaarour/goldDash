import { expect, test } from "@playwright/test";
import { api } from "./helpers";

test("a username can sign in through the same field as an email", async ({
  page,
}) => {
  await api(page);
  await page.route("**/api/v1/auth/login", async (route) => {
    const payload = route.request().postDataJSON();
    expect(payload.identifier).toBe("Ahmad");
    expect(payload).not.toHaveProperty("email");
    if (payload.password !== "TestPassword123!") {
      return route.fulfill({
        status: 401,
        json: { detail: "Invalid username, email or password" },
      });
    }
    return route.fallback();
  });

  await page.goto("/");
  await page.getByLabel("Username or email", { exact: true }).fill("Ahmad");
  const password = page.getByLabel("Password", { exact: true });
  const signIn = page.getByRole("button", { name: "Sign in", exact: true });
  await password.fill("wrong-password");
  await signIn.click();
  await expect(page.getByRole("alert")).toContainText(
    "Invalid username, email or password",
  );
  await password.fill("TestPassword123!");
  await signIn.click();
  await expect(
    page.getByRole("heading", { name: "Overview", exact: true }),
  ).toBeVisible();
});

test("refresh outage at startup keeps the saved session and can be retried", async ({
  page,
}) => {
  await api(page);
  await page.addInitScript(() =>
    sessionStorage.setItem("gold-refresh", "saved-refresh"),
  );
  let attempts = 0;
  await page.route("**/api/v1/auth/refresh", async (route) => {
    expect(route.request().postDataJSON()).toEqual({
      refresh_token: "saved-refresh",
    });
    ++attempts;
    if (attempts === 1) return route.fulfill({ status: 503, json: {} });
    return route.fallback();
  });

  await page.goto("/");
  await expect(page.getByRole("alert")).toHaveText(
    "Could not restore your session.",
  );
  expect(
    await page.evaluate(() => sessionStorage.getItem("gold-refresh")),
  ).toBe("saved-refresh");
  await page.getByRole("button", { name: "Try again", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Overview", exact: true }),
  ).toBeVisible();
  expect(attempts).toBe(2);
});

test("confirmed invalid refresh goes to sign-in and clears credentials", async ({
  page,
}) => {
  await api(page);
  await page.addInitScript(() =>
    sessionStorage.setItem("gold-refresh", "revoked"),
  );
  await page.route("**/api/v1/auth/refresh", (route) =>
    route.fulfill({ status: 401, json: {} }),
  );

  await page.goto("/");
  await expect(
    page.getByRole("button", { name: "Sign in", exact: true }),
  ).toBeVisible();
  expect(
    await page.evaluate(() => sessionStorage.getItem("gold-refresh")),
  ).toBeNull();
});
