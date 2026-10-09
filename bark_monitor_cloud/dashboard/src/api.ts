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
  /**
   * The machine's current state, from the device's command poller:
   * recording | paused | stopped | offline (poller not heard from
   * recently, commands cannot be delivered) | unknown (online but
   * its recorder predates state reporting).
   */
  state: "recording" | "paused" | "stopped" | "offline" | "unknown";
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
  role: "user" | "owner";
  /** Days of cloud history visible to this account; null = unlimited. */
  history_days: number | null;
  /** Devices this account may pair; null = unlimited. */
  max_devices: number | null;
  audio_allowed: boolean;
  reports_allowed: boolean;
  /**
   * Where "join the waitlist" points: the operator's external signup
   * page when configured (absolute http URL), otherwise this app's
   * own waitlist page ("/#/waitlist" — a relative SPA route).
   */
  waitlist_url: string;
}

export class ApiError extends Error {
  status: number;
  /** Structured error code when the server sent one (e.g. limit_exceeded). */
  code: string | null;
  /** Which limit was hit, when the code is limit_exceeded. */
  limit: string | null;


  constructor(status: number, message: string, code: string | null = null, limit: string | null = null) {
    super(message);
    this.status = status;
    this.code = code;
    this.limit = limit;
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

// The server's error bodies are {"detail": "…"} — or, for free-tier
// limits, {"detail": {"error": "limit_exceeded", "limit": "…",
// "message": "…human-friendly waitlist text…"}}. Extract the human
// message, keep the structured code/limit for callers that want them.
function apiErrorFrom(status: number, body: unknown): ApiError {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string") {
    return new ApiError(status, detail);
  }
  if (
    typeof detail === "object" &&
    detail !== null &&
    "error" in detail
  ) {
    const structured = detail as { error: string; limit?: string; message?: string };
    return new ApiError(
      status,
      typeof structured.message === "string" ? structured.message : `${status}`,
      structured.error,
      typeof structured.limit === "string" ? structured.limit : null,
    );
  }
  return new ApiError(status, `${status}`);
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
    let body: unknown = null;
    try {
      body = await response.json();
    } catch {
      // non-JSON error body: keep the status
    }
    throw apiErrorFrom(response.status, body);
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

// Recorder control: queued server-side, applied by the device on its
// next long-poll (the same queue the Matrix bot writes to).
export type DeviceCommand = "start" | "stop" | "pause" | "unpause";

export const sendDeviceCommand = (
  id: number,
  command: DeviceCommand
): Promise<{ queued: string }> =>
  request<{ queued: string }>(`/devices/${id}/command`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ command }),
  });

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

// Join the mailing waitlist — public: no account or session needed,
// which is the whole point (an email form beats an issue tracker).
export const waitlistSubscribe = (
  email: string
): Promise<{ status: string; message: string }> =>
  request("/waitlist", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email }),
  });

// Evidence PDFs download as a blob so the Bearer session travels with the
// request (a plain navigation would carry no header). A non-200 - a 403
// limit_exceeded for a free-tier account - surfaces as an ApiError whose
// message is the human-friendly waitlist text.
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
    let body: unknown = null;
    try {
      body = await response.json();
    } catch {
      // non-JSON error body: keep the status
    }
    throw apiErrorFrom(response.status, body);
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
