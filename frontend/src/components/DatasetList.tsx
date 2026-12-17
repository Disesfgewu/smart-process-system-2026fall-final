import { useState } from "react";
import { DatasetItem } from "../api/datasets";
import { ZH_TW } from "../i18n/zh-TW";

interface DatasetListProps {
  datasets: DatasetItem[];
  busyId: number | null;
  onActivate: (datasetId: number) => void;
  onDelete: (datasetId: number) => Promise<boolean>;
}

const STATUS_PILL: Record<DatasetItem["status"], string> = {
  importing: "pill pill-info",
  ready: "pill pill-success",
  failed: "pill pill-error",
};

export function DatasetList({ datasets, busyId, onActivate, onDelete }: DatasetListProps) {
  const copy = ZH_TW.datasetsPage;
  const [confirmId, setConfirmId] = useState<number | null>(null);

  if (datasets.length === 0) {
    return <p className="text-secondary">{copy.empty}</p>;
  }

  return (
    <ul className="dataset-list" aria-label={copy.listAria}>
      {datasets.map((ds) => {
        const busy = busyId === ds.dataset_id;
        const deleteBlocked = ds.is_active
          ? copy.deleteDisabledActive
          : ds.source === "builtin"
            ? copy.deleteDisabledBuiltin
            : null;
        const failed = ds.status === "failed";
        return (
          <li
            key={ds.dataset_id}
            className={ds.is_active ? "dataset-row dataset-row-active" : "dataset-row"}
          >
            <div className="dataset-row-main">
              <div className="dataset-row-head">
                <h3 className="dataset-name">{ds.name}</h3>
                {ds.is_active ? (
                  <span className="pill pill-success pill-match">{copy.activeBadge}</span>
                ) : null}
                <span className={STATUS_PILL[ds.status]}>{copy.statuses[ds.status]}</span>
                <span className="pill dataset-source-pill">{copy.sources[ds.source]}</span>
              </div>
              {ds.description ? (
                <p className="text-secondary dataset-desc">{ds.description}</p>
              ) : null}
              <p className="text-muted">
                {copy.formatCounts(ds.class_count, ds.sample_count, ds.order_count)}
                {ds.created_at ? ` · ${copy.formatCreated(ds.created_at)}` : ""}
              </p>
              {ds.status_message ? (
                failed ? (
                  <p className="dataset-status-msg dataset-status-error" role="alert">
                    {ds.status_message}
                  </p>
                ) : (
                  <p className="dataset-status-msg" aria-live="polite">
                    {ds.status_message}
                  </p>
                )
              ) : null}
            </div>
            <div className="dataset-row-actions">
              {!ds.is_active && ds.status === "ready" ? (
                <button
                  type="button"
                  className="btn-primary"
                  disabled={busy}
                  onClick={() => onActivate(ds.dataset_id)}
                >
                  {busy && confirmId !== ds.dataset_id ? copy.activating : copy.activate}
                </button>
              ) : null}
              <button
                type="button"
                className="btn-danger-outline"
                disabled={busy || deleteBlocked !== null || ds.status === "importing"}
                title={deleteBlocked ?? undefined}
                onClick={() => setConfirmId(ds.dataset_id)}
              >
                {copy.delete}
              </button>
            </div>
            {confirmId === ds.dataset_id ? (
              <div className="sample-confirm-box dataset-confirm" role="alertdialog" aria-label={copy.delete}>
                <p className="text-secondary">{copy.deleteConfirm(ds.name)}</p>
                <div className="sample-action-row">
                  <button
                    type="button"
                    className="btn-danger"
                    disabled={busy}
                    onClick={async () => {
                      const ok = await onDelete(ds.dataset_id);
                      if (ok) setConfirmId(null);
                    }}
                  >
                    {busy ? copy.deleting : copy.deleteConfirmYes}
                  </button>
                  <button
                    type="button"
                    className="btn-secondary"
                    disabled={busy}
                    onClick={() => setConfirmId(null)}
                  >
                    {copy.cancel}
                  </button>
                </div>
              </div>
            ) : null}
          </li>
        );
      })}
    </ul>
  );
}
