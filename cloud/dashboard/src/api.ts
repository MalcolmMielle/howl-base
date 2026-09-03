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

export interface Integrity {
  verified: boolean;
  event_count: number;
  head_hash: string | null;
}

export interface SessionToken {
  token: string;
  email: string;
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
  const response = await fetch(path, { ...options, headers });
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

export const days = (deviceId: number): Promise<DaysResponse> =>
  request(`/api/days?device_id=${deviceId}`);

export const activities = (deviceId: number, limit?: number): Promise<Activity[]> =>
  request(
    `/api/activities?device_id=${deviceId}${limit !== undefined ? `&limit=${limit}` : ""}`
  );

export const integrity = (deviceId: number): Promise<Integrity> =>
  request(`/api/integrity?device_id=${deviceId}`);
