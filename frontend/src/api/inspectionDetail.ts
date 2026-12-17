import { apiFetch } from "./client";
import type { InspectionDetailResponse } from "./chat";

export function getInspectionDetail(inspectionId: number): Promise<InspectionDetailResponse> {
  return apiFetch(`/api/inspections/${inspectionId}`);
}
