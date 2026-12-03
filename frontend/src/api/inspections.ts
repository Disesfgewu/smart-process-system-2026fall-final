import { ApiClientError, apiFetch } from "./client";
import { ZH_TW } from "../i18n/zh-TW";

export type InspectionPeriod = "today" | "week" | "month";

export interface ClassDiffCount {
  class_id: number;
  count: number;
}

export interface InspectionDetails {
  has_expected_list: boolean;
  matched_class_ids: number[];
  shortages: ClassDiffCount[];
  extras: ClassDiffCount[];
  unseen_count: number;
  uncertain_count: number;
  total_detections: number;
}

export interface InspectionConfirmation {
  confirmed_at: string | null;
  confirmed_counts: Record<string, number> | null;
  confirmed_note: string | null;
}

export interface ConfirmInspectionPayload {
  confirmed_counts?: Record<string, number> | null;
  confirmed_note?: string | null;
}

export function confirmInspection(inspectionId: number, payload: ConfirmInspectionPayload = {}): Promise<InspectionConfirmation> {
  return apiFetch(`/api/inspections/${inspectionId}/confirm`, {
    method: "POST", body: JSON.stringify(payload),
  });
}

export interface InspectionRowItem extends InspectionConfirmation {
  inspection_id: number;
  created_at: string;
  list_id: number | null;
  expected_code: string | null;
  result: "match" | "mismatch" | "undetermined";
  detection_count: number;
  unseen_count: number;
  details: InspectionDetails;
}

export interface InspectionListResponse {
  period: string;
  start_at: string;
  end_at: string;
  page: number;
  page_size: number;
  total: number;
  items: InspectionRowItem[];
}

export interface ShortageClassItem {
  class_id: number;
  shortage_count: number;
}

export interface InspectionsSummaryResponse {
  period: string;
  start_at: string;
  end_at: string;
  total_inspections: number;
  match_count: number;
  mismatch_count: number;
  undetermined_count: number;
  unseen_detected_count: number;
  most_shortaged_classes: ShortageClassItem[];
}

export function getInspectionsSummary(
  period: InspectionPeriod
): Promise<InspectionsSummaryResponse> {
  return apiFetch<InspectionsSummaryResponse>(`/api/inspections/summary?period=${period}`);
}

export function getInspections(
  period: InspectionPeriod,
  page = 1,
  pageSize = 20
): Promise<InspectionListResponse> {
  return apiFetch<InspectionListResponse>(
    `/api/inspections?period=${period}&page=${page}&page_size=${pageSize}`
  );
}

export async function downloadReport(period: InspectionPeriod): Promise<void> {
  let response: Response;
  try {
    response = await fetch(`/api/reports?period=${period}`);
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
      throw new ApiClientError("http_error", ZH_TW.errors.networkMessage, "", response.status);
    }
  }

  const blob = await response.blob();
  const url = window.URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `inspection_report_${period}.csv`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.URL.revokeObjectURL(url);
}
