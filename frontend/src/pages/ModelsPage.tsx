import { HealthStatus } from "../api/client";
import { ChatModelsPanel } from "../components/ChatModelsPanel";
import { FeatureModelsPanel } from "../components/FeatureModelsPanel";
import { ModelEvalPanel } from "../components/ModelEvalPanel";
import { useModelsPage } from "../hooks/useModelsPage";
import { ZH_TW } from "../i18n/zh-TW";

interface ModelsPageProps {
  health: HealthStatus | null;
  healthLoading: boolean;
  healthError: string | null;
  onRetryHealth: () => void;
}

export function ModelsPage(_props: ModelsPageProps) {
  const copy = ZH_TW.modelsPage;
  const state = useModelsPage();
  const activeName = state.modelsData?.active_chat_model?.name ?? copy.noneActive;

  const imageModels = (state.modelsData?.items ?? []).filter(
    (m) => m.kind === "image_feature"
  );
  const textEmbeddingModels = (state.modelsData?.items ?? []).filter(
    (m) => m.kind === "text_embedding"
  );

  return (
    <div className="page-wrap">
      <header className="models-header">
        <h1 className="page-title">{copy.title}</h1>
        <span className="models-active-pill">
          {copy.activeBadgePrefix}
          <span className="mono">{activeName}</span>
        </span>
      </header>

      {state.loadError ? (
        <div className="error-banner" role="alert">
          <div>
            <strong>{ZH_TW.errors.networkTitle}</strong>
            <div className="text-secondary">{state.loadError}</div>
          </div>
          <button
            type="button"
            className="btn-secondary"
            onClick={() => void state.fetchAll(true)}
          >
            {ZH_TW.status.retryLoad}
          </button>
        </div>
      ) : null}

      {state.loading && !state.modelsData ? (
        <div className="glass">
          <p className="text-secondary">{ZH_TW.status.loadingData}</p>
        </div>
      ) : null}

      {state.modelsData ? (
        <>
          <div className="models-top-grid">
            <ChatModelsPanel
              sourceTab={state.sourceTab}
              onSelectSource={state.setSourceTab}
              providerTab={state.providerTab}
              onSelectProvider={state.setProviderTab}
              providers={state.providers}
              models={state.visibleChatModels}
              selectedModelId={state.selectedModelId}
              onSelectModel={state.setSelectedModelId}
              keyInput={state.keyInput}
              onChangeKeyInput={state.setKeyInput}
              editingKeyProvider={state.editingKeyProvider}
              onStartReplaceKey={(prov) => {
                state.setEditingKeyProvider(prov);
                state.setConfirmRemoveProv(null);
                state.setKeyInput("");
              }}
              onCancelReplaceKey={() => {
                state.setEditingKeyProvider(null);
                state.setKeyInput("");
              }}
              keyBusy={state.keyBusy}
              keyError={state.keyError}
              confirmRemoveProv={state.confirmRemoveProv}
              onRequestRemoveProv={state.setConfirmRemoveProv}
              onSaveAndLoadKey={() => void state.handleSaveAndLoadKey()}
              onConfirmRemoveKey={(prov) => void state.handleRemoveKey(prov)}
              refreshBusy={state.refreshBusy}
              listError={state.listError}
              onRefreshList={() => void state.handleRefreshList()}
            />

            <ModelEvalPanel
              model={state.selectedModel}
              evalData={state.evalData}
              evalLoading={state.evalLoading}
              evalError={state.evalError}
              activatingId={state.activatingId}
              onUseModel={(id) => void state.handleUseModel(id)}
              onStartEval={(id) => void state.handleStartEval(id)}
            />
          </div>

          <FeatureModelsPanel
            imageModels={imageModels}
            activeImageModelId={state.modelsData.active_image_model?.model_id ?? null}
            pickedImageId={state.pickedImageId}
            onPickImageModel={state.setPickedImageId}
            sampleCount={state.modelsData.sample_count}
            recomputeStatus={state.recomputeStatus}
            onApplyImageModel={() => void state.handleApplyImageModel()}
            onCancelImageModel={state.handleCancelImageModel}
            textEmbTab={state.textEmbTab}
            onSelectTextEmbTab={state.setTextEmbTab}
            textEmbeddingModels={textEmbeddingModels}
            textSources={state.modelsData.text_embedding_sources}
            onActivateTextModel={(id) => void state.handleActivateTextModel(id)}
            featureError={state.featureError}
          />
        </>
      ) : null}
    </div>
  );
}
