export interface DaysResponse {
  [day: string]: number;
}

export interface Activity {
  timestamp: string;
  label: string;
  seconds: number;
  audio_path: string;
}

export interface DeviceOut {
  id: number;
  name: string;
  pairing_code: string | null;
  acked_event_id: number;
  audio_consent: boolean;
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

export const createDevice = (name: string): Promise<DeviceOut> =>
  request<DeviceOut>("/devices", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name }),
  });

export const deleteDevice = (id: number): Promise<void> =>
  request<void>(`/devices/${id}`, { method: "DELETE" });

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
