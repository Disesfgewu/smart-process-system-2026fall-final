import { apiFetch } from "./client";

export type ProviderId = "anthropic" | "nvidia" | "google";
export type ModelKind = "chat" | "text_embedding" | "image_feature";
export type EvalTaskType = "single" | "multi" | "write" | "refuse" | "recover";

export interface ProviderStatusItem {
  provider: ProviderId;
  display_name: string;
  has_key: boolean;
  saved_at: string | null;
  has_active_model: boolean;
}

export interface ProvidersResponse {
  items: ProviderStatusItem[];
}

export type TextEmbeddingUnavailableCode =
  | "missing_key"
  | "incompatible_embedding_api"
  | "no_local_embedding_model";

export interface ModelItem {
  model_id: number;
  provider: ProviderId | null;
  name: string;
  kind: ModelKind;
  dimension: number | null;
  supports_tools: boolean | null;
  is_active: boolean;
  evaluated: boolean;
  benchmark_accuracy: number | null;
  benchmark_latency_ms: number | null;
  listed_at: string | null;
}

export interface ActiveModelSummary {
  model_id: number;
  name: string;
  provider: ProviderId | null;
}

export interface TextEmbeddingSourceStatus {
  source: "nvidia" | "google" | "local";
  available: boolean;
  unavailable_code: TextEmbeddingUnavailableCode | null;
}

export interface ModelsResponse {
  items: ModelItem[];
  active_chat_model: ActiveModelSummary | null;
  active_image_model: ActiveModelSummary | null;
  active_text_embedding_model: ActiveModelSummary | null;
  sample_count: number;
  text_embedding_sources: TextEmbeddingSourceStatus[];
}

export interface EvalTaskResultItem {
  task_type: EvalTaskType;
  total: number;
  tool_correct_count: number;
  completed_count: number;
  tool_accuracy: number;
  completion_rate: number;
  evaluated: boolean;
  tool_correct: boolean | null;
  completed: boolean | null;
  latency_ms: number | null;
}

export interface ModelEvaluationResponse {
  model_id: number;
  evaluated: boolean;
  incomplete: boolean;
  running: boolean;
  run_id: number | null;
  with_skills: boolean | null;
  started_at: string | null;
  finished_at: string | null;
  completed_tasks: number;
  total_tasks: number;
  metrics: {
    tool_accuracy: number;
    completion_rate: number;
    avg_latency_ms: number;
  } | null;
  by_task_type: EvalTaskResultItem[];
}

export interface ImageRecomputeStatus {
  in_progress: boolean;
  target_model_id: number | null;
  target_model_name: string | null;
  done: number;
  total: number;
  error_code: "recompute_failed" | null;
  started_at: string | null;
  finished_at: string | null;
}

export function getProviders(): Promise<ProvidersResponse> {
  return apiFetch<ProvidersResponse>("/api/providers");
}

export function saveProviderKey(
  provider: ProviderId,
  apiKey: string
): Promise<{ provider: ProviderId; has_key: boolean }> {
  return apiFetch(`/api/providers/${encodeURIComponent(provider)}/key`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ api_key: apiKey }),
  });
}

export function deleteProviderKey(
  provider: ProviderId
): Promise<{ provider: ProviderId; deleted: boolean; has_key: boolean }> {
  return apiFetch(`/api/providers/${encodeURIComponent(provider)}/key`, {
    method: "DELETE",
  });
}

export function refreshProviderModels(
  provider: ProviderId
): Promise<ModelsResponse> {
  return apiFetch<ModelsResponse>(
    `/api/providers/${encodeURIComponent(provider)}/models/refresh`,
    { method: "POST" }
  );
}

export function refreshLocalModels(): Promise<ModelsResponse> {
  return apiFetch<ModelsResponse>("/api/local/models/refresh", {
    method: "POST",
  });
}

export function listModels(params?: {
  kind?: ModelKind;
  provider?: string;
  poll?: boolean;
}): Promise<ModelsResponse> {
  const qs = new URLSearchParams();
  if (params?.kind) qs.set("kind", params.kind);
  if (params?.provider) qs.set("provider", params.provider);
  if (params?.poll) qs.set("poll", "1");
  const query = qs.toString();
  return apiFetch<ModelsResponse>(`/api/models${query ? `?${query}` : ""}`);
}

export function activateModel(
  modelId: number,
  confirmRecompute = false
): Promise<{
  model_id: number;
  kind: ModelKind;
  name: string;
  is_active: boolean;
  recomputing: boolean;
}> {
  return apiFetch(`/api/models/${modelId}/activate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ confirm_recompute: confirmRecompute }),
  });
}

export function startModelEvaluation(
  modelId: number,
  withSkills = true
): Promise<{ run_id: number; model_id: number; status: string; total_tasks: number }> {
  return apiFetch(`/api/models/${modelId}/evaluate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ with_skills: withSkills }),
  });
}

export function getModelEvaluation(
  modelId: number,
  poll = false
): Promise<ModelEvaluationResponse> {
  return apiFetch<ModelEvaluationResponse>(
    `/api/models/${modelId}/evaluation${poll ? "?poll=1" : ""}`
  );
}

export function getImageRecomputeStatus(poll = false): Promise<ImageRecomputeStatus> {
  return apiFetch<ImageRecomputeStatus>(
    `/api/models/image-feature/status${poll ? "?poll=1" : ""}`
  );
}
