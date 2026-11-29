import { afterEach, describe, expect, it, vi } from "vitest";
import {
  Operation,
  request,
  renew,
  clearSession,
  login,
  onExpired,
  SessionRefreshError,
} from "./api";
const json = (data: unknown, status = 200) =>
  new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json" },
  });
afterEach(() => {
  clearSession();
  onExpired(() => {});
  vi.unstubAllGlobals();
});
describe("sign-in errors", () => {
  it.each([
    [401, "Invalid username, email or password"],
    [422, "Check the format of your sign-in details."],
    [429, "Too many sign-in attempts. Try again later."],
    [503, "Unable to sign in right now. Try again."],
  ])("reports HTTP %i without starting a session", async (status, message) => {
    const fetcher = vi.fn().mockResolvedValue(json({}, status));
    vi.stubGlobal("fetch", fetcher);

    await expect(login("owner", "test-password")).rejects.toThrow(message);
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(sessionStorage.getItem("gold-refresh")).toBeNull();
  });

  it("reports when the sign-in service cannot be reached", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("offline")));
    await expect(login("owner", "test-password")).rejects.toThrow(
      "Could not reach the sign-in service. Try again.",
    );
  });
});
describe("API operations", () => {
  it("retains the same retry key after an uncertain response and resets it after success", async () => {
    const fetcher = vi
      .fn()
      .mockRejectedValueOnce(new TypeError("offline"))
      .mockResolvedValue(json({ id: 1 }));
    vi.stubGlobal("fetch", fetcher);
    const op = new Operation();
    await expect(
      op.send("/purchases/item", { weight: "1" }, "POST", true),
    ).rejects.toThrow("offline");
    await op.send("/purchases/item", { weight: "1" }, "POST", true);
    const key = (n: number) =>
      (fetcher.mock.calls[n][1].headers as Headers).get("Idempotency-Key");
    expect(key(0)).toBeTruthy();
    expect(key(0)).toBe(key(1));
    fetcher.mockResolvedValue(json({ id: 2 }));
    await op.send("/purchases/item", { weight: "1" }, "POST", true);
    expect(key(2)).not.toBe(key(1));
  });
  it("rotates a refresh token only once for concurrent expired requests", async () => {
    sessionStorage.setItem("gold-refresh", "old");
    let refreshes = 0;
    const fetcher = vi.fn(async (url: string, init: RequestInit) => {
      if (url.endsWith("/auth/refresh")) {
        refreshes++;
        return json({
          access_token: "new-access",
          refresh_token: "new-refresh",
        });
      }
      return (init.headers as Headers).get("Authorization") ===
        "Bearer new-access"
        ? json({ id: 1 })
        : json({ detail: "expired" }, 401);
    });
    vi.stubGlobal("fetch", fetcher);
    const result = await Promise.all([
      request("/products"),
      request("/customers"),
    ]);
    expect(result).toEqual([{ id: 1 }, { id: 1 }]);
    expect(refreshes).toBe(1);
    expect(sessionStorage.getItem("gold-refresh")).toBe("new-refresh");
  });
  it("clears rejected refresh credentials", async () => {
    sessionStorage.setItem("gold-refresh", "expired");
    const expired = vi.fn();
    onExpired(expired);
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(json({ detail: "invalid" }, 401)),
    );
    expect(await renew()).toBe(false);
    expect(sessionStorage.getItem("gold-refresh")).toBeNull();
    expect(expired).toHaveBeenCalledOnce();
  });
  it.each([503, "network", "malformed"])(
    "preserves the session on refresh failure %s and retries with the same token",
    async (failure) => {
      sessionStorage.setItem("gold-refresh", "saved-token");
      const expired = vi.fn();
      onExpired(expired);
      let refreshes = 0;
      const fetcher = vi.fn(async (url: string, init: RequestInit) => {
        if (url.endsWith("/auth/refresh")) {
          refreshes++;
          expect(JSON.parse(String(init.body))).toEqual({
            refresh_token: "saved-token",
          });
          if (refreshes === 1) {
            if (failure === "network") throw new TypeError("offline");
            if (failure === "malformed") return json({});
            return json({}, failure as number);
          }
          return json({
            access_token: "new-access",
            refresh_token: "new-refresh",
          });
        }
        return (init.headers as Headers).get("Authorization") ===
          "Bearer new-access"
          ? json({ id: 1 })
          : json({}, 401);
      });
      vi.stubGlobal("fetch", fetcher);

      await expect(request("/products")).rejects.toBeInstanceOf(
        SessionRefreshError,
      );
      expect(sessionStorage.getItem("gold-refresh")).toBe("saved-token");
      expect(expired).not.toHaveBeenCalled();
      await expect(request("/products")).resolves.toEqual({ id: 1 });
      expect(sessionStorage.getItem("gold-refresh")).toBe("new-refresh");
      expect(refreshes).toBe(2);
    },
  );
  it("does not restore credentials after sign-out while refresh is pending", async () => {
    sessionStorage.setItem("gold-refresh", "old-token");
    let respond!: (value: Response) => void;
    const response = new Promise<Response>((resolve) => {
      respond = resolve;
    });
    vi.stubGlobal("fetch", vi.fn().mockReturnValue(response));
    const restoration = renew();
    clearSession();
    respond(
      json({ access_token: "late-access", refresh_token: "late-refresh" }),
    );
    await expect(restoration).resolves.toBe(false);
    expect(sessionStorage.getItem("gold-refresh")).toBeNull();
  });
  it("does not change a photo upload content type", async () => {
    const fetcher = vi.fn().mockResolvedValue(json({ id: 1 }));
    vi.stubGlobal("fetch", fetcher);
    await request("/inventory/items/1/photo", {
      method: "POST",
      body: new Blob(["image"]),
      headers: { "Content-Type": "image/jpeg" },
    });
    expect(
      (fetcher.mock.calls[0][1].headers as Headers).get("Content-Type"),
    ).toBe("image/jpeg");
  });
});

it("keeps an uncertain operation key when a form is edited and restored", async () => {
  const fetcher = vi.fn().mockRejectedValue(new TypeError("offline"));
  vi.stubGlobal("fetch", fetcher);
  const op = new Operation();
  await expect(
    op.send("/purchases/item", { weight: "1" }, "POST", true),
  ).rejects.toThrow();
  await expect(
    op.send("/purchases/item", { weight: "2" }, "POST", true),
  ).rejects.toThrow();
  fetcher.mockResolvedValue(json({ id: 1 }));
  await op.send("/purchases/item", { weight: "1" }, "POST", true);
  const key = (n: number) =>
    (fetcher.mock.calls[n][1].headers as Headers).get("Idempotency-Key");
  expect(key(0)).toBe(key(2));
  expect(key(1)).not.toBe(key(0));
});
