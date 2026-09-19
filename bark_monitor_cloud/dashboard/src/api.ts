export interface DaysResponse {
  [day: string]: number;
}

export interface Activity {
  timestamp: string;
  label: string;
  seconds: number;
  audio_path: string;
  hash: string;
  device_id: number;
}

export interface DeviceOut {
  id: number;
  name: string;
  pairing_code: string | null;
  acked_event_id: number;
  audio_consent: boolean;
  location: string;
}

export type DeviceIds = number[];

export interface SessionToken {
  token: string;
  email: string;
}

export interface Integrity {
  verified: boolean;
  event_count: number;
  head_hash: string | null;
}

export interface Me {
  email: string;
  tier: "free" | "pro";
  max_devices: number;
  history_days: number;
  pdfs_per_month: number;
  pdfs_used_this_month: number;
}

export interface Subscription {
  provider: string;
  provider_ref: string;
  status: string;
  current_period_end: string;
}

export interface BillingMe {
  tier: "free" | "pro";
  max_devices: number;
  history_days: number;
  pdfs_per_month: number;
  price: { amount: string; currency: string };
  subscription: Subscription | null;
  pending: PendingCheckout | null;
}

export class ApiError extends Error {
  status: number;


  constructor(status: number, message: string) {
    super(message);
    this.status = status;
    this.name = "ApiError";
  }
}

const TOKEN_KEY = "bark-cloud-session";

export function storedToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function storeToken(token: string | null): void {
  if (token === null) {
    localStorage.removeItem(TOKEN_KEY);
  } else {
    localStorage.setItem(TOKEN_KEY, token);
  }
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const token = storedToken();
  const headers = new Headers(options.headers);
  if (token !== null && !headers.has("Authorization")) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  // Hard timeout: a hung request must never leave the UI stuck on
  // "Loading…" — after 10s we surface a retryable error instead.
  const response = await fetch(path, {
    ...options,
    headers,
    signal: AbortSignal.timeout(10_000),
  });
  if (!response.ok) {
    let detail = `${response.status}`;
    try {
      const body = await response.json();
      if (body.detail !== undefined) {
        detail = String(body.detail);
      }
    } catch {
      // non-JSON error body: keep the status
    }
    throw new ApiError(response.status, detail);
  }
  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}

export interface MagicLinkResponse {
  status: string;
  delivery: string;
}

export const requestMagicLink = (email: string): Promise<MagicLinkResponse> =>
  request("/auth/magic", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email }),
  });

export const verifyMagicLink = (token: string): Promise<SessionToken> =>
  request<SessionToken>(`/auth/verify?token=${encodeURIComponent(token)}`);

export const listDevices = (): Promise<DeviceOut[]> => request("/devices");

export const createDevice = (
  name: string,
  recordAudio = false,
  location = ""
): Promise<DeviceOut> =>
  request<DeviceOut>("/devices", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, record_audio: recordAudio, location }),
  });

export const deleteDevice = (id: number): Promise<void> =>
  request<void>(`/devices/${id}`, { method: "DELETE" });

export const newPairingCode = (id: number): Promise<DeviceOut> =>
  request<DeviceOut>(`/devices/${id}/pairing-code`, { method: "POST" });

export const unpairDevice = (id: number): Promise<DeviceOut> =>
  request<DeviceOut>(`/devices/${id}/unpair`, { method: "POST" });

export interface MatrixStatus {
  configured: boolean;
  bot_user_id: string;
  bot_homeserver: string;
  linked: boolean;
  matrix_id: string | null;
  last_notified_at: string | null;
}

export const matrixStatus = (): Promise<MatrixStatus> =>
  request<MatrixStatus>("/api/matrix");

export const unlinkMatrix = (): Promise<MatrixStatus> =>
  request<MatrixStatus>("/api/matrix/unlink", { method: "POST" });

export interface EmailNotifyStatus {
  configured: boolean;
  enabled: boolean;
  email: string;
  digest_time: string;
  digest_tz: string | null;
  last_notified_at: string | null;
}

export const emailStatus = (): Promise<EmailNotifyStatus> =>
  request<EmailNotifyStatus>("/api/email");

export const setEmailNotify = (
  enabled: boolean,
  digestTime?: string,
  tz?: string
): Promise<EmailNotifyStatus> =>
  request<EmailNotifyStatus>("/api/email/notify", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      enabled,
      ...(digestTime !== undefined ? { digest_time: digestTime } : {}),
      ...(tz !== undefined ? { tz } : {}),
    }),
  });

export const setAudioConsent = (
  id: number,
  granted: boolean
): Promise<{ audio_consent: boolean }> =>
  request(`/devices/${id}/audio-consent?granted=${granted ? "true" : "false"}`, {
    method: "POST",
  });

const deviceIdsQuery = (ids: DeviceIds): string =>
  ids.map((id) => `device_id=${id}`).join("&");

export const days = (deviceIds: DeviceIds): Promise<DaysResponse> =>
  request(`/api/days?${deviceIdsQuery(deviceIds)}`);

export const activities = (
  deviceIds: DeviceIds,
  limit?: number
): Promise<Activity[]> =>
  request(
    `/api/activities?${deviceIdsQuery(deviceIds)}${limit !== undefined ? `&limit=${limit}` : ""}`
  );

export const integrity = (deviceIds: DeviceIds): Promise<Integrity> =>
  request(`/api/integrity?${deviceIdsQuery(deviceIds)}`);

export const me = (): Promise<Me> => request("/api/me");

export const billingMe = (): Promise<BillingMe> => request("/billing/me");

export interface PendingCheckout {
  payment_ref: string;
  checkout_url: string;
  amount: string;
  currency: string;
}

export interface CheckoutResponse {
  checkout_url: string;
  payment_ref: string;
  amount: string;
  currency: string;
  resumed: boolean;
}

export const startCheckout = (): Promise<CheckoutResponse> =>
  request<CheckoutResponse>("/billing/checkout", { method: "POST" });

export const reconcileBilling = (): Promise<ReconcileResponse> =>
  request<ReconcileResponse>("/billing/reconcile", { method: "POST" });

export interface ReconcileResponse {
  status: string;
  checked: number;
  applied: number;
  billing: BillingMe;
  errors: string[];
}

export const cancelSubscription = (): Promise<{ status: string; tier: string }> =>
  request("/billing/cancel", { method: "POST" });

// Evidence PDFs download as a blob so the Bearer session travels with the
// request (a plain navigation would carry no header). A non-200 - a 403
// when the free-tier quota is reached - surfaces as an ApiError to show.
export const downloadEvidencePdf = async (
  url: string,
  filename: string,
): Promise<void> => {
  const headers = new Headers();
  const token = storedToken();
  if (token !== null) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  const response = await fetch(url, { headers });
  if (!response.ok) {
    let detail = `${response.status}`;
    try {
      const body = await response.json();
      if (body.detail !== undefined) {
        if (typeof body.detail === "string") {
          detail = body.detail;
        }
      }
    } catch {
      // non-JSON error body: keep the status
    }
    throw new ApiError(response.status, detail);
  }
  const blob = await response.blob();
  const href = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = href;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(href);
};
