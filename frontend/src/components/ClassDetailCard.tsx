import { useEffect, useState } from "react";
import { ClassDetailResponse } from "../api/classes";
import { PageKey, ZH_TW } from "../i18n/zh-TW";
import { ImageZoomDialog, ZoomImage } from "./ImageZoomDialog";
import { PartImage } from "./PartImage";

interface ClassDetailCardProps {
  detail: ClassDetailResponse | null;
  detailLoading: boolean;
  detailError: string | null;
  selectedSampleId: number | null;
  deletingSample: boolean;
  deleteError: string | null;
  onSelectSample: (sampleId: number | null) => void;
  onDeleteSample: (sampleId: number) => Promise<void>;
  onRetryDetail: () => void;
  onNavigatePage: (page: PageKey) => void;
}

export function ClassDetailCard({
  detail,
  detailLoading,
  detailError,
  selectedSampleId,
  deletingSample,
  deleteError,
  onSelectSample,
  onDeleteSample,
  onRetryDetail,
  onNavigatePage,
}: ClassDetailCardProps) {
  const copy = ZH_TW.classesPage;
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const [zoom, setZoom] = useState<ZoomImage | null>(null);

  useEffect(() => {
    setConfirmingDelete(false);
  }, [selectedSampleId, detail?.class_id]);

  if (detailError) {
    return (
      <section className="glass classes-detail-card" aria-label={copy.detailAria}>
        <div className="error-banner" role="alert">
          <div>
            <h2 className="card-title">{ZH_TW.errors.networkTitle}</h2>
            <p className="text-secondary">{detailError}</p>
          </div>
          <button type="button" className="btn-primary" onClick={onRetryDetail}>
            {ZH_TW.status.retryLoad}
          </button>
        </div>
      </section>
    );
  }

  if (detailLoading || !detail) {
    return (
      <section className="glass classes-detail-card" aria-label={copy.detailAria}>
        <p className="text-secondary">{ZH_TW.status.loadingData}</p>
      </section>
    );
  }

  return (
    <section className="glass classes-detail-card" aria-label={copy.detailAria}>
      <div className="detail-hero">
        {detail.representative_image_url ? (
          <button
            type="button"
            className="zoom-trigger"
            title={copy.zoomHint}
            onClick={() =>
              setZoom({ src: detail.representative_image_url!, label: `${copy.classPrefix} ${detail.class_id}` })
            }
          >
            <PartImage
              src={detail.representative_image_url}
              alt={`${copy.classPrefix} ${detail.class_id}`}
              className="detail-hero-img"
            />
          </button>
        ) : null}
        <div className="detail-hero-meta">
          <h2 className="detail-class-title">
            {`${copy.classPrefix} ${detail.class_id}`}
          </h2>
          <div className="detail-class-sub">
            {`${detail.sample_count} ${copy.sampleDetailUnit}`}
          </div>
        </div>
        <button
          type="button"
          className="btn-primary"
          onClick={() => onNavigatePage("chat")}
        >
          {copy.askAssistantFind}
        </button>
      </div>

      <div>
        {detail.sample_count < 3 ? <p className="low-sample-tip" role="status">{copy.lowSampleTip}</p> : null}
        <h3 className="section-subhead">{copy.samplesTitle}</h3>
        <div className="sample-grid">
          {detail.samples.map((sample, idx) => {
            const isSel = sample.sample_id === selectedSampleId;
            return (
              <button
                key={sample.sample_id}
                type="button"
                aria-pressed={isSel}
                aria-label={`${copy.sampleAltPrefix} ${idx + 1}`}
                className={
                  isSel ? "sample-thumb-btn sample-thumb-btn-active" : "sample-thumb-btn"
                }
                title={copy.zoomHint}
                onClick={() => {
                  onSelectSample(sample.sample_id);
                  setZoom({ src: sample.image_url, label: `${copy.sampleAltPrefix} ${idx + 1}` });
                }}
              >
                <PartImage
                  src={sample.image_url}
                  alt={`${copy.sampleAltPrefix} ${idx + 1}`}
                  className="sample-thumb-img"
                  loading="lazy"
                />
              </button>
            );
          })}
        </div>
        <p className="classes-rule-note">{copy.sampleSelectHint}</p>
        {deleteError ? (
          <div role="alert" className="error-banner">
            <span className="text-secondary">{deleteError}</span>
          </div>
        ) : null}
        {selectedSampleId !== null ? (
          detail.sample_count <= 1 ? (
            <div className="inner-panel next-step-panel pagination-bar">
              <span className="text-secondary">{copy.lastSampleNotice}</span>
              <button
                type="button"
                className="btn-secondary"
                onClick={() => onSelectSample(null)}
              >
                {copy.clearSelection}
              </button>
            </div>
          ) : confirmingDelete ? (
            <div role="alertdialog" className="sample-confirm-box">
              <span className="text-secondary">{copy.deleteSampleConfirmTitle}</span>
              <div className="sample-action-row">
                <button
                  type="button"
                  className="btn-danger"
                  disabled={deletingSample}
                  onClick={() => void onDeleteSample(selectedSampleId)}
                >
                  {deletingSample ? copy.deletingSampleBtn : copy.deleteSampleConfirmYes}
                </button>
                <button
                  type="button"
                  className="btn-secondary"
                  disabled={deletingSample}
                  onClick={() => {
                    setConfirmingDelete(false);
                    onSelectSample(null);
                  }}
                >
                  {copy.clearSelection}
                </button>
              </div>
            </div>
          ) : (
            <div className="inner-panel next-step-panel pagination-bar">
              <span className="text-secondary">{copy.sampleSelectedNotice}</span>
              <div className="sample-action-row">
                <button
                  type="button"
                  className="btn-danger-outline"
                  disabled={deletingSample}
                  onClick={() => setConfirmingDelete(true)}
                >
                  {copy.deleteSampleBtn}
                </button>
                <button
                  type="button"
                  className="btn-secondary"
                  disabled={deletingSample}
                  onClick={() => onSelectSample(null)}
                >
                  {copy.clearSelection}
                </button>
              </div>
            </div>
          )
        ) : null}
      </div>

      <div>
        <h3 className="section-subhead">{copy.confusingTitle}</h3>
        {detail.confusing_classes.length === 0 ? (
          <p className="text-muted">{copy.noConfusing}</p>
        ) : (
          <div className="confusing-list">
            {detail.confusing_classes.map((near) => (
              <div key={near.class_id} className="confusing-row">
                {near.representative_image_url ? (
                  <button
                    type="button"
                    className="zoom-trigger"
                    title={copy.zoomHint}
                    onClick={() =>
                      setZoom({ src: near.representative_image_url!, label: `${copy.classPrefix} ${near.class_id}` })
                    }
                  >
                    <PartImage
                      src={near.representative_image_url}
                      alt={`${copy.classPrefix} ${near.class_id}`}
                      className="confusing-thumb"
                    />
                  </button>
                ) : (
                  <span />
                )}
                <span className="class-card-name">
                  {`${copy.classPrefix} ${near.class_id}`}
                </span>
                <progress
                  className="metric-bar metric-bar-warn"
                  value={near.similarity_pct}
                  max={100}
                />
                <span className="confusing-label">
                  {near.level === "very_similar"
                    ? copy.levelVerySimilar
                    : copy.levelSimilar}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>

      <ImageZoomDialog image={zoom} closeLabel={copy.zoomClose} onClose={() => setZoom(null)} />
    </section>
  );
}
