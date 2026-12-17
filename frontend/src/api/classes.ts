import { apiFetch } from "./client";

export interface ClassListItem {
  class_id: number;
  sample_count: number;
  representative_image_url: string | null;
  created_at: string;
  dataset_id?: number;
  source_label?: string | null;
}

export interface ClassListResponse {
  page: number;
  page_size: number;
  total: number;
  items: ClassListItem[];
}

export interface ClassesSummaryResponse {
  class_count: number;
  sample_count: number;
  pending_candidates: number;
  confusing_pair_count: number;
  confusion_threshold: number;
  image_model: string;
}

export interface SampleImageItem {
  sample_id: number;
  image_url: string;
  source: string;
  created_at: string;
}

export interface ConfusingClassItem {
  class_id: number;
  similarity: number;
  similarity_pct: number;
  level: "very_similar" | "similar";
  representative_image_url: string | null;
}

export interface ClassDetailResponse {
  class_id: number;
  sample_count: number;
  representative_image_url: string | null;
  created_at: string;
  samples: SampleImageItem[];
  confusing_classes: ConfusingClassItem[];
}

export function getClassesSummary(): Promise<ClassesSummaryResponse> {
  return apiFetch<ClassesSummaryResponse>("/api/classes/summary");
}

export function getClasses(
  page = 1,
  pageSize = 100,
  datasetId: number | null = null
): Promise<ClassListResponse> {
  const datasetQuery = datasetId === null ? "" : `&dataset_id=${datasetId}`;
  return apiFetch<ClassListResponse>(
    `/api/classes?page=${page}&page_size=${pageSize}${datasetQuery}`
  );
}

export function getClassDetail(classId: number): Promise<ClassDetailResponse> {
  return apiFetch<ClassDetailResponse>(`/api/classes/${classId}`);
}

export function deleteSample(sampleId: number): Promise<{
  deleted: boolean;
  sample_id: number;
  class_id: number;
  sample_count: number;
  threshold: number;
}> {
  return apiFetch(`/api/samples/${sampleId}`, { method: "DELETE" });
}
