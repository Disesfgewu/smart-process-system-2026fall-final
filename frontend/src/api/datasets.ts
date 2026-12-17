import { ApiClientError, apiFetch } from "./client";
import { ZH_TW } from "../i18n/zh-TW";

export type DatasetSource = "builtin" | "zip" | "folder";
export type DatasetStatus = "importing" | "ready" | "failed";

export interface DatasetItem {
  dataset_id: number;
  name: string;
  description: string | null;
  source: DatasetSource;
  status: DatasetStatus;
  status_message: string | null;
  is_active: boolean;
  class_count: number;
  sample_count: number;
  order_count: number;
  created_at: string;
}

export interface DatasetListResponse {
  items: DatasetItem[];
}

export function listDatasets(): Promise<DatasetListResponse> {
  return apiFetch<DatasetListResponse>("/api/datasets");
}

export function activateDataset(datasetId: number): Promise<DatasetItem> {
  return apiFetch<DatasetItem>(`/api/datasets/${datasetId}/activate`, { method: "POST" });
}

export function deleteDataset(
  datasetId: number
): Promise<{ deleted: boolean; dataset_id: number }> {
  return apiFetch(`/api/datasets/${datasetId}`, { method: "DELETE" });
}

export function importDatasetFolder(payload: {
  name: string;
  description?: string;
  folder: string;
}): Promise<DatasetItem> {
  return apiFetch<DatasetItem>("/api/datasets/import-folder", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

function parseXhrError(xhr: XMLHttpRequest): ApiClientError {
  try {
    const payload = JSON.parse(xhr.responseText) as {
      code?: string;
      message?: string;
      hint?: string;
    };
    return new ApiClientError(
      payload.code ?? "http_error",
      payload.message ?? ZH_TW.errors.networkMessage,
      payload.hint ?? "",
      xhr.status
    );
  } catch {
    return new ApiClientError("http_error", ZH_TW.errors.networkMessage, "", xhr.status);
  }
}

/** Upload a dataset zip; reports upload progress as a 0-100 percentage. */
export function importDatasetZip(
  payload: { name: string; description?: string; file: File },
  onProgress: (percent: number) => void
): Promise<DatasetItem> {
  const form = new FormData();
  form.append("name", payload.name);
  if (payload.description) {
    form.append("description", payload.description);
  }
  form.append("file", payload.file);

  return new Promise<DatasetItem>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/datasets/import-zip");
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && event.total > 0) {
        onProgress(Math.round((event.loaded / event.total) * 100));
      }
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(JSON.parse(xhr.responseText) as DatasetItem);
        } catch {
          reject(new ApiClientError("parse_error", ZH_TW.errors.networkMessage, "", xhr.status));
        }
        return;
      }
      reject(parseXhrError(xhr));
    };
    xhr.onerror = () => {
      reject(
        new ApiClientError(
          "network_error",
          ZH_TW.status.disconnected,
          ZH_TW.status.disconnectedHint,
          0
        )
      );
    };
    xhr.send(form);
  });
}
