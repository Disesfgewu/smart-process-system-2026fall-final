import { ZH_TW } from "../i18n/zh-TW";

export class ApiClientError extends Error {
  readonly code: string;
  readonly hint: string;
  readonly status: number;

  constructor(code: string, message: string, hint = "", status = 0) {
    super(message);
    this.code = code;
    this.hint = hint;
    this.status = status;
  }
}

export interface HealthStatus {
  status: string;
  db_connected: boolean;
  class_count: number;
  pending_candidates: number;
  updated_at: string;
  active_dataset?: { dataset_id: number; name: string } | null;
}

export async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      ...init,
      headers: {
        ...(init?.body instanceof FormData ? {} : { "Content-Type": "application/json" }),
        ...(init?.headers ?? {}),
      },
    });
  } catch {
    throw new ApiClientError(
      "network_error",
      ZH_TW.status.disconnected,
      ZH_TW.status.disconnectedHint,
      0
    );
  }

  if (!response.ok) {
    try {
      const payload = (await response.json()) as {
        code?: string;
        message?: string;
        hint?: string;
      };
      throw new ApiClientError(
        payload.code ?? "http_error",
        payload.message ?? ZH_TW.errors.networkMessage,
        payload.hint ?? "",
        response.status
      );
    } catch (err) {
      if (err instanceof ApiClientError) {
        throw err;
      }
      throw new ApiClientError(
        "http_error",
        ZH_TW.errors.networkMessage,
        "",
        response.status
      );
    }
  }

  return (await response.json()) as T;
}

export function getHealth(poll = false): Promise<HealthStatus> {
  const query = poll ? "?poll=1" : "";
  return apiFetch<HealthStatus>(`/api/health${query}`);
}
