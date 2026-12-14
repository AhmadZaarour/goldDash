export type Workspace = "factory" | "showroom" | "legacy";
let workspace: Workspace =
  (sessionStorage.getItem("gold-workspace") as Workspace) || "showroom";
export function getWorkspace() {
  return workspace;
}
export function setWorkspace(unit: Workspace) {
  workspace = unit;
  sessionStorage.setItem("gold-workspace", unit);
}

export type WorkspaceMode = "factory" | "showroom" | "both";
export type Role = "admin" | "cashier" | "employee";
export interface User {
  id: number;
  username: string;
  email: string;
  role: Role;
  workspace_access?: WorkspaceMode;
  workspace_mode?: WorkspaceMode;
}
export interface Row {
  id: number;
  [key: string]: unknown;
}
export interface Page {
  rows: Row[];
  total: number;
}
export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}
export class SessionRefreshError extends Error {
  constructor() {
    super("Could not refresh your session. Try again.");
  }
}
const base = (import.meta.env.VITE_API_BASE_URL || "").replace(/\/$/, "");
let access = "";
let refreshFlight: Promise<boolean> | null = null;
let sessionVersion = 0;
let expired = () => {};
export function onExpired(fn: () => void) {
  expired = fn;
}
export function clearSession() {
  sessionVersion++;
  refreshFlight = null;
  access = "";
  sessionStorage.removeItem("gold-refresh");
}
function expireSession() {
  clearSession();
  expired();
}
function save(tokens: { access_token: string; refresh_token: string }) {
  access = tokens.access_token;
  sessionStorage.setItem("gold-refresh", tokens.refresh_token);
}
export async function renew(): Promise<boolean> {
  if (refreshFlight) return refreshFlight;
  const token = sessionStorage.getItem("gold-refresh");
  if (!token) return false;
  const version = sessionVersion;
  const flight = (async () => {
    try {
      const r = await fetch(base + "/api/v1/auth/refresh", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh_token: token }),
      });
      if (version !== sessionVersion) return false;
      if (r.status === 401) {
        expireSession();
        return false;
      }
      if (!r.ok) throw new Error();
      const tokens = await r.json();
      if (
        !tokens?.access_token ||
        !tokens?.refresh_token ||
        typeof tokens.access_token !== "string" ||
        typeof tokens.refresh_token !== "string"
      )
        throw new Error();
      if (version !== sessionVersion) return false;
      save(tokens);
      return true;
    } catch {
      if (version !== sessionVersion) return false;
      throw new SessionRefreshError();
    }
  })().finally(() => {
    if (refreshFlight === flight) refreshFlight = null;
  });
  refreshFlight = flight;
  return flight;
}
export async function login(identifier: string, password: string) {
  const r = await fetch(base + "/api/v1/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ identifier, password }),
  }).catch(() => {
    throw new Error("Could not reach the sign-in service. Try again.");
  });
  if (r.status === 401) throw new Error("Invalid username, email or password");
  if (r.status === 422)
    throw new Error("Check the format of your sign-in details.");
  if (r.status === 429)
    throw new Error("Too many sign-in attempts. Try again later.");
  if (!r.ok) throw new Error("Unable to sign in right now. Try again.");
  const tokens = await r.json();
  clearSession();
  save(tokens);
  return request<User>("/auth/me");
}
export async function logout() {
  try {
    await request("/auth/logout", {
      method: "POST",
      body: JSON.stringify({
        refresh_token: sessionStorage.getItem("gold-refresh"),
      }),
    });
  } finally {
    clearSession();
  }
}
export async function raw(
  path: string,
  init: RequestInit = {},
  retry = true,
): Promise<Response> {
  const version = sessionVersion;
  const sentAccess = access;
  const headers = new Headers(init.headers);
  if (sentAccess) headers.set("Authorization", `Bearer ${sentAccess}`);
  // The session profile determines the workspace, which may have changed since login.
  if (!path.startsWith("/auth/") && !headers.has("X-Business-Unit"))
    headers.set("X-Business-Unit", workspace);
  if (typeof init.body === "string")
    headers.set("Content-Type", "application/json");
  const r = await fetch(base + "/api/v1" + path, { ...init, headers });
  if (r.status === 401 && version === sessionVersion) {
    if (
      retry &&
      (sentAccess !== access || (await renew())) &&
      version === sessionVersion
    )
      return raw(path, { ...init, headers }, false);
    if (version === sessionVersion) expireSession();
  }
  if (!r.ok) {
    let detail: unknown;
    try {
      detail = (await r.json()).detail;
    } catch {
      detail = r.statusText;
    }
    const message = Array.isArray(detail)
      ? detail
          .map(
            (x: { loc?: string[]; msg?: string }) =>
              `${x.loc?.slice(1).join(".")}: ${x.msg}`,
          )
          .join(" · ")
      : String(detail || r.statusText);
    throw new ApiError(r.status, message);
  }
  return r;
}
export async function request<T = Row>(
  path: string,
  init: RequestInit = {},
): Promise<T> {
  return (await raw(path, init)).json();
}
export const get = <T = Row>(path: string) => request<T>(path);
export async function list(
  path: string,
  params: Record<string, string | number> = {},
): Promise<Page> {
  const search = new URLSearchParams(
    Object.entries(params).map(([k, v]) => [k, String(v)]),
  );
  const r = await raw(path + (path.includes("?") ? "&" : "?") + search);
  const rows: Row[] = await r.json();
  return { rows, total: Number(r.headers.get("X-Total-Count") ?? rows.length) };
}
export async function all(path: string): Promise<Row[]> {
  let rows: Row[] = [];
  for (let offset = 0; ; offset += 100) {
    const p = await list(path, { limit: 100, offset });
    rows = [...rows, ...p.rows];
    if (p.rows.length < 100 || rows.length >= p.total) return rows;
  }
}
export class Operation {
  private pending = new Map<string, string>();
  async send<T = Row>(
    path: string,
    body: unknown,
    method = "POST",
    headerKey = false,
    bodyKey = false,
  ): Promise<T> {
    const unit = workspace;
    const text = unit + path + method + JSON.stringify(body);
    let key = this.pending.get(text);
    if (!key) {
      key = Array.from(crypto.getRandomValues(new Uint8Array(16)), (n) =>
        n.toString(16).padStart(2, "0"),
      ).join("");
      this.pending.set(text, key);
    }
    const payload = bodyKey
      ? { ...(body as object), idempotency_key: key }
      : body;
    const result = await request<T>(path, {
      method,
      body: JSON.stringify(payload),
      headers: {
        "X-Business-Unit": unit,
        ...(headerKey ? { "Idempotency-Key": key } : {}),
      },
    });
    this.pending.delete(text);
    return result;
  }
}
