import { apiFetch } from "./client";
import type { InspectionConfirmation } from "./inspections";
import type { ComparisonLine } from "../i18n/chat";

export interface UploadedImageResponse {
  image_id: number;
  width: number;
  height: number;
  image_url: string;
}

export interface ChatDetectionItem {
  detection_id: number;
  class_id: number | null;
  decision: "known" | "unseen" | "uncertain";
  similarity: number;
  bbox: [number, number, number, number];
  find_mode: string;
  candidate_id: number | null;
}

export interface InspectionDetailResponse extends InspectionConfirmation {
  expected_counts?: Record<string, number>;
  inspection_id: number;
  message_id: number | null;
  image_id: number;
  image_url: string;
  image_width: number;
  image_height: number;
  expected_list_code: string | null;
  result: "match" | "mismatch" | "undetermined";
  created_at: string;
  known_count: number;
  unseen_count: number;
  uncertain_count: number;
  detections: ChatDetectionItem[];
  comparison_lines: ComparisonLine[];
}

export interface ChatMessageItem {
  message_id: number;
  role: "user" | "assistant";
  content: string;
  image_id: number | null;
  image_url: string | null;
  inspection_id: number | null;
  created_at: string;
}

export interface ToolStepItem {
  call_id?: number;
  message_id?: number | null;
  display_name: string;
  effect?: string;
  attempt_no: number;
  status: "running" | "ok" | "error" | "held" | "denied";
  summary?: string | null;
  error_reason?: string | null;
  fix_hint?: string | null;
  duration_ms: number | null;
}

export interface ApprovalPreviewItem {
  approval_id: number;
  call_id: number;
  message_id: number | null;
  action: "create_class" | "add_sample";
  status: "pending" | "approved" | "rejected";
  candidate_id: number | null;
  nearest_class_id: number | null;
  nearest_similarity: number | null;
  result_class_id: number | null;
  target_class_id: number | null;
  next_class_id: number;
  preview_image_url: string | null;
  preview_bbox: [number, number, number, number] | null;
  image_width: number | null;
  image_height: number | null;
  decided_at: string | null;
}

export interface ConversationDetailResponse {
  conversation_id: number;
  started_at: string;
  messages: ChatMessageItem[];
  steps_by_message: Record<string, ToolStepItem[]>;
  latest_inspection: InspectionDetailResponse | null;
  inspections_by_id: Record<string, InspectionDetailResponse>;
  approvals: ApprovalPreviewItem[];
  turn_running?: boolean;
}

export interface FindSameResponse {
  inspection_id: number;
  example_detection_id: number;
  match_inspection_id: number;
  matched_detection_ids: number[];
  matched_boxes: [number, number, number, number][];
  extra_boxes?: [number, number, number, number][];
  count: number;
}

export function uploadImage(file: File): Promise<UploadedImageResponse> {
  const form = new FormData();
  form.append("file", file);
  return apiFetch<UploadedImageResponse>("/api/images", {
    method: "POST",
    body: form,
  });
}

export function createConversation(): Promise<{
  conversation_id: number;
  started_at: string;
}> {
  return apiFetch("/api/conversations", { method: "POST" });
}

export function getConversation(
  conversationId: number
): Promise<ConversationDetailResponse> {
  return apiFetch(`/api/conversations/${conversationId}`);
}

export function deleteConversation(
  conversationId: number
): Promise<{ deleted: boolean; conversation_id: number }> {
  return apiFetch(`/api/conversations/${conversationId}`, {
    method: "DELETE",
  });
}

export function sendConversationMessage(
  conversationId: number,
  content: string,
  imageId: number | null
): Promise<ChatMessageItem> {
  return apiFetch(`/api/conversations/${conversationId}/messages`, {
    method: "POST",
    body: JSON.stringify({ content, image_id: imageId }),
  });
}

export function findSameInInspection(
  inspectionId: number,
  detectionId: number
): Promise<FindSameResponse> {
  return apiFetch(`/api/inspections/${inspectionId}/find-same`, {
    method: "POST",
    body: JSON.stringify({ detection_id: detectionId }),
  });
}

export function approveAction(
  approvalId: number
): Promise<{ approval_id: number; approved: boolean }> {
  return apiFetch(`/api/approvals/${approvalId}/approve`, { method: "POST" });
}

export function rejectAction(
  approvalId: number
): Promise<{ approval_id: number; approved: boolean }> {
  return apiFetch(`/api/approvals/${approvalId}/reject`, { method: "POST" });
}

export function mergeStepsWithSummaries(
  prev: Record<string, ToolStepItem[]>,
  next: Record<string, ToolStepItem[]>
): Record<string, ToolStepItem[]> {
  const merged: Record<string, ToolStepItem[]> = {};
  for (const [key, items] of Object.entries(next)) {
    const oldItems = prev[key] ?? [];
    const byCall = new Map(oldItems.filter((s) => s.call_id).map((s) => [s.call_id!, s.summary]));
    merged[key] = items.map((s) => ({
      ...s,
      summary: s.summary ?? (s.call_id ? byCall.get(s.call_id) ?? null : null),
    }));
  }
  return merged;
}

export type ChatSseHandler = (eventType: string, data: Record<string, unknown>) => void;
export type ChatConnectionHandler = (state: "open" | "lost") => void;

const SSE_EVENT_TYPES = [
  "step_started",
  "step_finished",
  "approval_required",
  "approval_resolved",
  "message",
  "run_failed",
];
const SSE_RECONNECT_MS = 3000;

export function subscribeConversationEvents(
  conversationId: number,
  onEvent: ChatSseHandler,
  onConnection?: ChatConnectionHandler
): () => void {
  let src: EventSource | null = null;
  let retryTimer: number | null = null;
  let closed = false;

  const connect = () => {
    src = new EventSource(`/api/conversations/${conversationId}/events`);
    src.onopen = () => onConnection?.("open");
    src.onerror = () => {
      onConnection?.("lost");
      // The browser retries on its own unless the stream was closed for good.
      if (!closed && src && src.readyState === EventSource.CLOSED && retryTimer === null) {
        retryTimer = window.setTimeout(() => {
          retryTimer = null;
          if (!closed) {
            connect();
          }
        }, SSE_RECONNECT_MS);
      }
    };
    for (const evType of SSE_EVENT_TYPES) {
      src.addEventListener(evType, (ev) => {
        try {
          const parsed = JSON.parse((ev as MessageEvent).data) as Record<string, unknown>;
          onEvent(evType, parsed);
        } catch {
          // Ignore incomplete event payloads
        }
      });
    }
  };

  connect();
  return () => {
    closed = true;
    if (retryTimer !== null) {
      window.clearTimeout(retryTimer);
    }
    src?.close();
  };
}
