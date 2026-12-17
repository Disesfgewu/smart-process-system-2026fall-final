import { useEffect, useState } from "react";
import { CandidateDetailResponse } from "../api/candidates";
import { ZH_TW } from "../i18n/zh-TW";

type ConfirmMode = "approve" | "merge" | "reject" | null;

interface CandidateDetailPanelProps {
  detail: CandidateDetailResponse | null;
  loading: boolean;
  errorMsg: string | null;
  submitting: boolean;
  actionError: string | null;
  onRetryDetail: () => void;
  onApprove: (candidateId: number) => void;
  onMerge: (candidateId: number, targetClassId: number) => void;
  onReject: (candidateId: number) => void;
}

export function CandidateDetailPanel({
  detail,
  loading,
  errorMsg,
  submitting,
  actionError,
  onRetryDetail,
  onApprove,
  onMerge,
  onReject,
}: CandidateDetailPanelProps) {
  const copy = ZH_TW.candidatesPage;
  const [confirmMode, setConfirmMode] = useState<ConfirmMode>(null);

  useEffect(() => {
    setConfirmMode(null);
  }, [detail?.candidate_id, detail?.status]);

  if (loading && !detail) {
    return (
      <aside aria-live="polite" aria-label={copy.detailAria} className="glass candidate-detail-card">
        <p className="text-secondary">{ZH_TW.status.loadingData}</p>
      </aside>
    );
  }

  if (errorMsg && !detail) {
    return (
      <aside aria-live="polite" aria-label={copy.detailAria} className="glass candidate-detail-card">
        <div className="error-banner" role="alert">
          <div>
            <strong>{ZH_TW.errors.networkTitle}</strong>
            <div className="text-secondary">{errorMsg}</div>
          </div>
          <button type="button" className="btn-secondary" onClick={onRetryDetail}>
            {ZH_TW.status.retryLoad}
          </button>
        </div>
      </aside>
    );
  }

  if (!detail) {
    return (
      <aside aria-live="polite" aria-label={copy.detailAria} className="glass candidate-detail-card">
        <p className="text-muted">{copy.detailEmptyHint}</p>
      </aside>
    );
  }

  const isPending = detail.status === "pending";
  const topNear = detail.nearest_classes[0] ?? null;
  const decisionText = copy.formatDecisionNote(
    detail.status,
    detail.result_class_id,
    detail.nearest_class_id
  );

  const confirmTitle =
    confirmMode === "approve"
      ? copy.confirmApproveTitle(detail.next_class_id)
      : confirmMode === "merge" && topNear
        ? copy.confirmMergeTitle(topNear.class_id)
        : copy.confirmRejectTitle;

  const confirmActionLabel =
    confirmMode === "approve"
      ? copy.confirmApproveAction
      : confirmMode === "merge"
        ? copy.confirmMergeAction
        : copy.confirmRejectAction;

  const handleConfirmSubmit = () => {
    if (confirmMode === "approve") {
      onApprove(detail.candidate_id);
    } else if (confirmMode === "merge" && topNear) {
      onMerge(detail.candidate_id, topNear.class_id);
    } else if (confirmMode === "reject") {
      onReject(detail.candidate_id);
    }
  };

  return (
    <aside
      aria-live="polite"
      aria-label={copy.detailAria}
      className={
        isPending
          ? "candidate-detail-card candidate-detail-pending"
          : "glass candidate-detail-card"
      }
    >
      <div className="candidate-detail-head">
        <h2 className="candidate-detail-title">{copy.formatTitle(detail.image_count)}</h2>
        <span className="candidate-detail-code">
          {copy.formatCandidateCode(detail.candidate_id)}
        </span>
      </div>
      <div className="candidate-detail-time">{copy.formatProposedAt(detail.created_at)}</div>

      <h3 className="candidate-section-head">{copy.photosHeading}</h3>
      <div className="candidate-photo-grid">
        {detail.images.map((img) => {
          const [bx, by, bw, bh] = img.bbox;
          const viewBox = `${bx} ${by} ${Math.max(1, bw)} ${Math.max(1, bh)}`;
          return (
            <svg
              key={img.detection_id}
              viewBox={viewBox}
              className={
                isPending
                  ? "candidate-crop-svg candidate-crop-svg-pending"
                  : "candidate-crop-svg"
              }
              aria-hidden="true"
            >
              <image href={img.image_url} width={img.image_width} height={img.image_height} />
            </svg>
          );
        })}
      </div>

      <h3 className="candidate-section-head">{copy.nearestHeading}</h3>
      {detail.nearest_classes.length === 0 ? (
        <p className="text-muted">{copy.noNearestNote}</p>
      ) : (
        <div className="candidate-near-list">
          {detail.nearest_classes.map((near) => {
            const pct = Math.max(0, Math.min(100, Math.round(near.similarity * 100)));
            const barClass =
              near.level === "very_similar"
                ? "metric-bar metric-bar-warn"
                : "metric-bar metric-bar-neutral";
            return (
              <div key={near.class_id} className="candidate-near-row">
                {near.representative_image_url ? (
                  <img
                    src={near.representative_image_url}
                    alt={copy.formatClassName(near.class_id)}
                    className="candidate-near-thumb"
                  />
                ) : (
                  <span className="candidate-near-thumb" aria-hidden="true" />
                )}
                <span className="candidate-near-name">{copy.formatClassName(near.class_id)}</span>
                <progress max={100} value={pct} className={barClass} />
                <span className="candidate-near-word">{copy.similarityWords[near.level]}</span>
              </div>
            );
          })}
        </div>
      )}

      {actionError ? (
        <div role="alert" className="candidate-action-error">
          {actionError}
        </div>
      ) : null}

      {isPending ? (
        <div className="candidate-actions">
          <button
            type="button"
            className="btn-primary candidate-actions-primary"
            disabled={submitting}
            onClick={() => setConfirmMode("approve")}
          >
            {copy.formatApproveBtn(detail.next_class_id)}
          </button>
          <div className="candidate-actions-row">
            {topNear ? (
              <button
                type="button"
                className="btn-secondary candidate-actions-half"
                disabled={submitting}
                onClick={() => setConfirmMode("merge")}
              >
                {copy.formatMergeBtn(topNear.class_id)}
              </button>
            ) : null}
            <button
              type="button"
              className="btn-secondary candidate-actions-half"
              disabled={submitting}
              onClick={() => setConfirmMode("reject")}
            >
              {copy.rejectBtn}
            </button>
          </div>

          {confirmMode ? (
            <div role="alertdialog" aria-label={confirmTitle} className="candidate-confirm-box">
              <p className="candidate-confirm-title">{confirmTitle}</p>
              <div className="candidate-confirm-actions">
                <button
                  type="button"
                  className="btn-primary"
                  disabled={submitting}
                  onClick={handleConfirmSubmit}
                >
                  {submitting ? copy.submittingAction : confirmActionLabel}
                </button>
                <button
                  type="button"
                  className="btn-secondary"
                  disabled={submitting}
                  onClick={() => setConfirmMode(null)}
                >
                  {copy.cancelConfirm}
                </button>
              </div>
            </div>
          ) : null}
        </div>
      ) : (
        <div className="candidate-decision-note">{decisionText}</div>
      )}
    </aside>
  );
}
