import {
  ImageRecomputeStatus,
  ModelItem,
  TextEmbeddingSourceStatus,
} from "../api/models";
import { TextEmbTab } from "../hooks/useModelsPage";
import { ZH_TW } from "../i18n/zh-TW";

interface FeatureModelsPanelProps {
  imageModels: ModelItem[];
  activeImageModelId: number | null;
  pickedImageId: number | null;
  onPickImageModel: (id: number) => void;
  sampleCount: number;
  recomputeStatus: ImageRecomputeStatus | null;
  onApplyImageModel: () => void;
  onCancelImageModel: () => void;
  textEmbTab: TextEmbTab;
  onSelectTextEmbTab: (tab: TextEmbTab) => void;
  textEmbeddingModels: ModelItem[];
  textSources: TextEmbeddingSourceStatus[];
  onActivateTextModel: (id: number) => void;
  featureError: string | null;
}

export function FeatureModelsPanel({
  imageModels,
  activeImageModelId,
  pickedImageId,
  onPickImageModel,
  sampleCount,
  recomputeStatus,
  onApplyImageModel,
  onCancelImageModel,
  textEmbTab,
  onSelectTextEmbTab,
  textEmbeddingModels,
  textSources,
  onActivateTextModel,
  featureError,
}: FeatureModelsPanelProps) {
  const copy = ZH_TW.modelsPage;
  const isRecomputing = Boolean(recomputeStatus?.in_progress);
  const embChanged =
    !isRecomputing &&
    activeImageModelId !== null &&
    pickedImageId !== null &&
    pickedImageId !== activeImageModelId;

  const sourceStatus = textSources.find((s) => s.source === textEmbTab);
  const modelsForTextTab = textEmbeddingModels.filter((m) =>
    textEmbTab === "local" ? m.provider === null : m.provider === textEmbTab
  );

  return (
    <section className="glass models-bottom-card" aria-label={copy.featureSectionAria}>
      <div>
        <h2 className="models-section-title">{copy.imageFeatureTitle}</h2>
        <p className="text-muted">{copy.imageFeatureSubtitle}</p>
      </div>

      {featureError ? (
        <div role="alert" className="error-banner">
          <span className="text-secondary">{featureError}</span>
        </div>
      ) : null}

      <div role="group" aria-label={copy.imageFeatureGroupAria} className="models-emb-grid">
        {imageModels.map((em) => {
          const meta = copy.imageFeatureCards[em.name] ?? { name: em.name, note: "" };
          const selected = (pickedImageId ?? activeImageModelId) === em.model_id;
          return (
            <button
              key={em.model_id}
              type="button"
              aria-pressed={selected}
              disabled={isRecomputing}
              className={selected ? "models-emb-card models-emb-card-active" : "models-emb-card"}
              onClick={() => onPickImageModel(em.model_id)}
            >
              <span className="models-emb-head">
                <span className="models-provider-name">{meta.name}</span>
                {em.is_active ? (
                  <span className="pill models-tag-active">{copy.tagActive}</span>
                ) : null}
              </span>
              <span className="models-emb-note">{meta.note}</span>
              <span className="models-emb-stats">
                {copy.formatImageStats(em.benchmark_accuracy, em.benchmark_latency_ms)}
              </span>
            </button>
          );
        })}
      </div>

      {embChanged ? (
        <div className="models-warn-banner">
          <p className="models-warn-text">{copy.imageRecomputeWarn(sampleCount)}</p>
          <button type="button" className="btn-primary" onClick={onApplyImageModel}>
            {copy.imageRecomputeConfirmBtn}
          </button>
          <button type="button" className="btn-secondary" onClick={onCancelImageModel}>
            {copy.imageRecomputeCancelBtn}
          </button>
        </div>
      ) : null}

      {isRecomputing && recomputeStatus ? (
        <div className="models-warn-banner">
          <p className="models-warn-text">
            {copy.imageRecomputeProgress(
              copy.imageFeatureCards[recomputeStatus.target_model_name ?? ""]?.name ??
                recomputeStatus.target_model_name ??
                "",
              recomputeStatus.done,
              recomputeStatus.total
            )}
          </p>
          <progress
            className="models-progress"
            max={Math.max(1, recomputeStatus.total)}
            value={recomputeStatus.done}
          />
        </div>
      ) : null}

      {recomputeStatus?.error_code ? (
        <div role="alert" className="error-banner">
          <span className="text-secondary">
            {copy.imageRecomputeErrorCodes[recomputeStatus.error_code]}
          </span>
        </div>
      ) : null}

      <div className="models-divider-section">
        <div>
          <h2 className="models-section-title">{copy.textEmbeddingTitle}</h2>
          <p className="text-muted">{copy.textEmbeddingSubtitle}</p>
        </div>
        <div role="group" aria-label={copy.textEmbeddingAria} className="models-tablist">
          {(["nvidia", "google", "local"] as TextEmbTab[]).map((src) => {
            const selected = textEmbTab === src;
            return (
              <button
                key={src}
                type="button"
                aria-pressed={selected}
                className={
                  selected ? "models-pill-btn models-pill-btn-active" : "models-pill-btn"
                }
                onClick={() => onSelectTextEmbTab(src)}
              >
                {copy.textEmbeddingSourceNames[src]}
              </button>
            );
          })}
        </div>
        <p className="text-secondary">
          {textEmbTab === "local"
            ? copy.textEmbeddingLocalNote
            : copy.textEmbeddingCloudNote(copy.textEmbeddingSourceNames[textEmbTab])}
        </p>

        {sourceStatus && !sourceStatus.available ? (
          <div className="models-dashed-notice">
            {sourceStatus.unavailable_code
              ? copy.textEmbeddingUnavailableCodes[sourceStatus.unavailable_code]
              : copy.textEmbeddingEmptyForSource}
          </div>
        ) : modelsForTextTab.length === 0 ? (
          <div className="models-dashed-notice">{copy.textEmbeddingEmptyForSource}</div>
        ) : (
          <div className="models-list-items">
            {modelsForTextTab.map((tm) => (
              <button
                key={tm.model_id}
                type="button"
                aria-pressed={tm.is_active}
                disabled={tm.is_active}
                className={
                  tm.is_active ? "models-item-btn models-item-btn-active" : "models-item-btn"
                }
                onClick={() => onActivateTextModel(tm.model_id)}
              >
                <span className="models-item-name">{tm.name}</span>
                <span
                  className={
                    tm.is_active ? "pill models-tag-active" : "pill models-tag-neutral"
                  }
                >
                  {tm.is_active ? copy.tagActive : copy.textEmbeddingUseBtn}
                </span>
              </button>
            ))}
          </div>
        )}
      </div>
    </section>
  );
}
