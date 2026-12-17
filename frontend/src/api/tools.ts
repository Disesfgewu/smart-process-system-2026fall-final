import { apiFetch } from "./client";

export type ToolEffect = "read" | "write";

export interface ToolItem {
  tool_name: string;
  display_name: string;
  description: string;
  effect: ToolEffect;
  requires_approval: boolean;
  enabled: boolean;
}

export interface ToolsListResponse {
  items: ToolItem[];
}

export interface ToolCallItem {
  call_id: number;
  tool_name: string;
  display_name: string;
  effect: ToolEffect;
  attempt_no: number;
  status: string;
  error_reason: string | null;
  fix_hint: string | null;
  duration_ms: number | null;
  created_at: string;
}

export interface ToolCallsResponse {
  page: number;
  page_size: number;
  total: number;
  total_pages: number;
  items: ToolCallItem[];
}

export interface SkillItem {
  skill_id: string;
  display_name: string;
  when_to_use: string;
  description: string;
  steps: string[];
  has_embedding: boolean;
  embedding_model: string | null;
}

export interface SkillsListResponse {
  items: SkillItem[];
  embedding_ready: boolean;
  embedding_model: string;
}

export function listTools(): Promise<ToolsListResponse> {
  return apiFetch<ToolsListResponse>("/api/tools");
}

export function toggleTool(toolName: string, enabled: boolean): Promise<ToolItem> {
  return apiFetch<ToolItem>(`/api/tools/${encodeURIComponent(toolName)}`, {
    method: "PATCH",
    body: JSON.stringify({ enabled }),
  });
}

export function listToolCalls(
  status: string | null = "failed",
  page = 1,
  pageSize = 10
): Promise<ToolCallsResponse> {
  const params = new URLSearchParams({
    page: String(page),
    page_size: String(pageSize),
  });
  if (status) {
    params.set("status", status);
  }
  return apiFetch<ToolCallsResponse>(`/api/tool-calls?${params.toString()}`);
}

export function listSkills(): Promise<SkillsListResponse> {
  return apiFetch<SkillsListResponse>("/api/skills");
}
