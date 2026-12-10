// Access token lives in memory only. The refresh token is an httpOnly cookie the
// browser sends to /api/auth/refresh; JS never sees it.

export type Role = "owner" | "accountant" | "sales" | "viewer";

export interface Tenant {
  id: string;
  name: string;
  ntn: string | null;
  strn: string | null;
  province: string | null;
  address: string | null;
  further_tax_rate: string;
  is_demo?: boolean;
  demo_expires_at?: string | null;
}
export interface DashboardSummary {
  sales_this_month: string;
  sales_last_month_to_date: string;
  invoices_this_month: number;
  receivables: string;
  overdue: string;
  overdue_count: number;
  payables: string;
  open_orders: number;
  low_stock: { product_id: string; sku: string; name: string; on_hand: string; reorder_level: string }[];
  fbr: Record<string, number>;
  whatsapp_open_suggestions: number;
  whatsapp_unread: number;
  trend: { day: string; sales: string; invoices: number }[];
  top_customers: { name: string; sales: string }[];
}
export interface User {
  id: string;
  email: string;
  full_name: string;
}
export interface Me {
  user: User;
  tenant: Tenant;
  role: Role;
  tenants: { tenant: Tenant; role: Role }[];
}
export interface TokenOut {
  access_token: string;
  expires_in: number;
  tenant_id: string;
  role: Role;
}
export interface Member {
  id: string;
  role: Role;
  is_active: boolean;
  user: User;
  created_at: string;
}
export interface Invite {
  id: string;
  email: string;
  role: Role;
  expires_at: string;
  accepted_at: string | null;
  revoked_at: string | null;
  invite_url?: string;
}
export interface AuditEntry {
  id: number;
  actor_user_id: string | null;
  action: string;
  entity_type: string;
  entity_id: string | null;
  changes: Record<string, unknown>;
  ip: string | null;
  created_at: string;
}

export type SaleType = "standard" | "reduced" | "third_schedule" | "exempt" | "zero_rated";
export type MovementKind = "opening" | "receipt" | "issue" | "adjustment" | "transfer_in" | "transfer_out";

export interface Listing<T> {
  items: T[];
  total: number;
}
export interface Product {
  id: string;
  sku: string;
  name: string;
  description: string | null;
  hs_code: string | null;
  uom: string;
  sale_type: SaleType;
  tax_rate: string;
  sale_price: string;
  purchase_price: string | null;
  retail_price: string | null;
  track_inventory: boolean;
  reorder_level: string | null;
  is_active: boolean;
  on_hand: string;
}
export interface Party {
  id: string;
  code: string;
  name: string;
  is_customer: boolean;
  is_supplier: boolean;
  registration_type: "registered" | "unregistered";
  ntn: string | null;
  cnic: string | null;
  strn: string | null;
  province: string | null;
  address: string | null;
  phone: string | null;
  whatsapp: string | null;
  email: string | null;
  credit_limit: string | null;
  payment_terms_days: number;
  is_active: boolean;
}
export interface Warehouse {
  id: string;
  code: string;
  name: string;
  address: string | null;
  is_default: boolean;
  is_active: boolean;
}
export interface StockLevel {
  product_id: string;
  sku: string;
  name: string;
  uom: string;
  warehouse_id: string;
  warehouse_code: string;
  qty: string;
  avg_cost: string | null;
  value: string | null;
  reorder_level: string | null;
  low: boolean;
}
export interface Movement {
  id: number;
  batch_id: string;
  sku: string;
  product_name: string;
  warehouse_code: string;
  kind: MovementKind;
  qty: string;
  unit_cost: string | null;
  note: string | null;
  created_at: string;
}
export interface ImportResult {
  dry_run: boolean;
  created: number;
  updated: number;
  errors: { row: number; key: string | null; errors: string[] }[];
}
export interface Meta {
  uoms: string[];
  provinces: string[];
  sale_types: SaleType[];
  standard_tax_rate: string;
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

let accessToken: string | null = null;
let refreshing: Promise<boolean> | null = null;

export function setAccessToken(t: string | null) {
  accessToken = t;
}

export function currentToken(): string | null {
  return accessToken;
}

async function parseError(res: Response): Promise<ApiError> {
  let msg = res.statusText;
  try {
    const body = await res.json();
    if (typeof body.detail === "string") msg = body.detail;
    else if (Array.isArray(body.detail))
      msg = body.detail
        .map((d: { msg: string; loc?: (string | number)[] }) => {
          const field = d.loc?.filter((p) => p !== "body").join(".");
          const text = d.msg.replace(/^Value error, /, "");
          return field ? `${field}: ${text}` : text;
        })
        .join("; ");
  } catch {
    /* non-JSON error */
  }
  return new ApiError(res.status, msg);
}

/** Try to get a new access token from the refresh cookie. De-duplicated across callers. */
export function refreshSession(): Promise<boolean> {
  refreshing ??= fetch("/api/auth/refresh", { method: "POST", credentials: "include" })
    .then(async (res) => {
      if (!res.ok) {
        setAccessToken(null);
        return false;
      }
      setAccessToken(((await res.json()) as TokenOut).access_token);
      return true;
    })
    .catch(() => false)
    .finally(() => {
      refreshing = null;
    });
  return refreshing;
}

export async function api<T>(path: string, init: RequestInit = {}, retry = true): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body && !(init.body instanceof FormData) && !headers.has("Content-Type"))
    headers.set("Content-Type", "application/json");
  if (accessToken) headers.set("Authorization", `Bearer ${accessToken}`);

  const res = await fetch(`/api${path}`, { ...init, headers, credentials: "include" });
  if (res.status === 401 && retry && !path.startsWith("/auth/")) {
    if (await refreshSession()) return api<T>(path, init, false);
  }
  if (!res.ok) throw await parseError(res);
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export const post = <T>(path: string, body?: unknown) =>
  api<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });
export const patch = <T>(path: string, body: unknown) =>
  api<T>(path, { method: "PATCH", body: JSON.stringify(body) });
export const del = (path: string) => api<void>(path, { method: "DELETE" });

export const upload = <T>(path: string, file: File) => {
  const form = new FormData();
  form.append("file", file);
  return api<T>(path, { method: "POST", body: form });
};

/** Drop empty strings so optional fields are sent as "not provided". */
export function compact(o: Record<string, unknown>): Record<string, unknown> {
  return Object.fromEntries(Object.entries(o).filter(([, v]) => v !== "" && v !== undefined));
}

export const fmt = {
  money: (v: string | null | undefined) =>
    v == null ? "—" : Number(v).toLocaleString("en-PK", { minimumFractionDigits: 2, maximumFractionDigits: 2 }),
  qty: (v: string | null | undefined) =>
    v == null ? "—" : Number(v).toLocaleString("en-PK", { maximumFractionDigits: 3 }),
};

/** For PATCH: an emptied field means "clear it". */
export function blankToNull(o: Record<string, unknown>): Record<string, unknown> {
  return Object.fromEntries(Object.entries(o).map(([k, v]) => [k, v === "" ? null : v]));
}
