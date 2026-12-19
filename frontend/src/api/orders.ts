import { apiFetch } from "./client";

export interface OrderItem {
  class_id: number;
  quantity: number;
}

export interface OrderProgressLine {
  class_id: number;
  quantity: number;
  received: number;
  missing: number;
}

/** Hand-over progress: confirmed inspections against this order, summed per class. */
export interface OrderProgress {
  status: "none" | "partial" | "complete";
  missing_total: number;
  lines: OrderProgressLine[];
  extra: OrderItem[];
  confirmed_photo_count: number;
  unconfirmed_photo_count: number;
}

export interface WorkOrder {
  code: string;
  dataset_id: number;
  dataset_name: string;
  total_quantity: number;
  items: OrderItem[];
  inspection_count: number;
  progress: OrderProgress;
}

export interface WorkOrderListResponse {
  items: WorkOrder[];
}

export function listOrders(datasetId: number | null): Promise<WorkOrderListResponse> {
  const query = datasetId === null ? "" : `?dataset_id=${datasetId}`;
  return apiFetch<WorkOrderListResponse>(`/api/expected-lists${query}`);
}

export function getOrder(code: string): Promise<WorkOrder> {
  return apiFetch<WorkOrder>(`/api/expected-lists/${encodeURIComponent(code)}`);
}

export function createOrder(payload: {
  code: string;
  dataset_id: number;
  items: OrderItem[];
}): Promise<WorkOrder> {
  return apiFetch<WorkOrder>("/api/expected-lists", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export interface ConversationOrderDraft {
  conversation_id: number;
  dataset_id: number | null;
  dataset_name: string | null;
  mixed_datasets: boolean;
  items: OrderItem[];
  confirmed_photo_count: number;
  unconfirmed_photo_count: number;
}

export function getConversationOrderDraft(conversationId: number): Promise<ConversationOrderDraft> {
  return apiFetch<ConversationOrderDraft>(`/api/conversations/${conversationId}/order-draft`);
}

export function updateOrder(code: string, items: OrderItem[]): Promise<WorkOrder> {
  return apiFetch<WorkOrder>(`/api/expected-lists/${encodeURIComponent(code)}`, {
    method: "PUT",
    body: JSON.stringify({ items }),
  });
}

export function deleteOrder(code: string): Promise<{ deleted: boolean; code: string }> {
  return apiFetch(`/api/expected-lists/${encodeURIComponent(code)}`, { method: "DELETE" });
}

export function importOrdersCsv(
  datasetId: number,
  file: File
): Promise<{ created: number; codes: string[] }> {
  const form = new FormData();
  form.append("dataset_id", String(datasetId));
  form.append("file", file);
  return apiFetch("/api/expected-lists/import-csv", { method: "POST", body: form });
}
