import { apiFetch } from "./client";

export type CandidateStatus = "pending" | "approved" | "merged" | "rejected";
export type CandidateFilterTab = "pending" | "approved" | "closed" | "all";
export type SimilarityLevel = "very_similar" | "somewhat_similar" | "not_similar";

export interface CandidateCounts {
  pending: number;
  approved: number;
  merged: number;
  rejected: number;
  closed: number;
  all: number;
}

export interface CandidateListItem {
  candidate_id: number;
  status: CandidateStatus;
  image_count: number;
  created_at: string;
  decided_at: string | null;
  nearest_class_id: number | null;
  nearest_similarity: number | null;
  result_class_id: number | null;
  source_expected_code: string | null;
  preview_image_url: string | null;
  preview_bbox: [number, number, number, number] | null;
  image_width: number | null;
  image_height: number | null;
}

export interface CandidateListResponse {
  items: CandidateListItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
  counts: CandidateCounts;
}

export interface CandidateImageItem {
  detection_id: number;
  inspection_id: number;
  image_url: string;
  bbox: [number, number, number, number];
  image_width: number;
  image_height: number;
  created_at: string;
}

export interface CandidateNearestClass {
  class_id: number;
  similarity: number;
  representative_image_url: string | null;
  level: SimilarityLevel;
}

export interface CandidateDetailResponse {
  candidate_id: number;
  status: CandidateStatus;
  image_count: number;
  created_at: string;
  decided_at: string | null;
  nearest_class_id: number | null;
  nearest_similarity: number | null;
  result_class_id: number | null;
  next_class_id: number;
  source_expected_code: string | null;
  images: CandidateImageItem[];
  nearest_classes: CandidateNearestClass[];
}

export interface CandidateActionResponse {
  candidate_id: number;
  status: CandidateStatus;
  class_id?: number;
  sample_ids?: number[];
  sample_count?: number;
  threshold?: number;
}

export function listCandidates(
  status: CandidateFilterTab,
  page = 1,
  pageSize = 20
): Promise<CandidateListResponse> {
  const params = new URLSearchParams({
    status,
    page: String(page),
    page_size: String(pageSize),
  });
  return apiFetch<CandidateListResponse>(`/api/candidates?${params.toString()}`);
}

export function getCandidateDetail(candidateId: number): Promise<CandidateDetailResponse> {
  return apiFetch<CandidateDetailResponse>(`/api/candidates/${candidateId}`);
}

export function approveCandidate(candidateId: number): Promise<CandidateActionResponse> {
  return apiFetch<CandidateActionResponse>(`/api/candidates/${candidateId}/approve`, {
    method: "POST",
    body: JSON.stringify({}),
  });
}

export function mergeCandidate(
  candidateId: number,
  classId?: number
): Promise<CandidateActionResponse> {
  return apiFetch<CandidateActionResponse>(`/api/candidates/${candidateId}/merge`, {
    method: "POST",
    body: JSON.stringify(classId !== undefined ? { class_id: classId } : {}),
  });
}

export function rejectCandidate(candidateId: number): Promise<CandidateActionResponse> {
  return apiFetch<CandidateActionResponse>(`/api/candidates/${candidateId}/reject`, {
    method: "POST",
    body: JSON.stringify({}),
  });
}
