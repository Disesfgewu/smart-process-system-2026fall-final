import { ModelItem, ProviderId, ProviderStatusItem } from "../api/models";
import { SourceTab } from "../hooks/useModelsPage";
import { ZH_TW } from "../i18n/zh-TW";
import { ProviderKeySection } from "./ProviderKeySection";

interface ChatModelsPanelProps {
  sourceTab: SourceTab;
  onSelectSource: (tab: SourceTab) => void;
  providerTab: ProviderId;
  onSelectProvider: (prov: ProviderId) => void;
  providers: ProviderStatusItem[];
  models: ModelItem[];
  selectedModelId: number | null;
  onSelectModel: (id: number) => void;
  keyInput: string;
  onChangeKeyInput: (val: string) => void;
  editingKeyProvider: ProviderId | null;
  onStartReplaceKey: (prov: ProviderId) => void;
  onCancelReplaceKey: () => void;
  keyBusy: boolean;
  keyError: string | null;
  confirmRemoveProv: ProviderId | null;
  onRequestRemoveProv: (prov: ProviderId | null) => void;
  onSaveAndLoadKey: () => void;
  onConfirmRemoveKey: (prov: ProviderId) => void;
  refreshBusy: boolean;
  listError: string | null;
  onRefreshList: () => void;
}

export function ChatModelsPanel({
  sourceTab,
  onSelectSource,
  providerTab,
  onSelectProvider,
  providers,
  models,
  selectedModelId,
  onSelectModel,
  keyInput,
  onChangeKeyInput,
  editingKeyProvider,
  onStartReplaceKey,
  onCancelReplaceKey,
  keyBusy,
  keyError,
  confirmRemoveProv,
  onRequestRemoveProv,
  onSaveAndLoadKey,
  onConfirmRemoveKey,
  refreshBusy,
  listError,
  onRefreshList,
}: ChatModelsPanelProps) {
  const copy = ZH_TW.modelsPage;
  const isCloud = sourceTab === "cloud";
  const provName = copy.providerNames[providerTab];
  const keySaved = Boolean(providers.find((p) => p.provider === providerTab)?.has_key);
  const hasList = !isCloud || keySaved;

  return (
    <section className="glass models-left-card" aria-label={copy.chatSectionAria}>
      <div>
        <h2 className="models-section-title">{copy.chatSectionTitle}</h2>
        <p className="text-muted">{copy.chatSectionSubtitle}</p>
      </div>

      <div role="tablist" aria-label={copy.sourceTabsAria} className="models-tablist">
        {(["local", "cloud"] as SourceTab[]).map((tab) => (
          <button
            key={tab}
            type="button"
            role="tab"
            aria-selected={sourceTab === tab}
            className={
              sourceTab === tab
                ? "models-pill-btn models-pill-btn-active"
                : "models-pill-btn"
            }
            onClick={() => onSelectSource(tab)}
          >
            {tab === "local" ? copy.sourceLocal : copy.sourceCloud}
          </button>
        ))}
      </div>

      {isCloud ? (
        <div role="group" aria-label={copy.providersAria} className="models-provider-grid">
          {(["anthropic", "nvidia", "google"] as ProviderId[]).map((pid) => {
            const isSelected = providerTab === pid;
            const hasKey = Boolean(providers.find((p) => p.provider === pid)?.has_key);
            return (
              <button
                key={pid}
                type="button"
                aria-pressed={isSelected}
                className={
                  isSelected
                    ? "models-provider-btn models-provider-btn-active"
                    : "models-provider-btn"
                }
                onClick={() => onSelectProvider(pid)}
              >
                <span className="models-provider-name">{copy.providerNames[pid]}</span>
                <span
                  className={
                    hasKey ? "models-provider-note-ok" : "models-provider-note-missing"
                  }
                >
                  {hasKey ? copy.keySavedNote : copy.keyMissingNote}
                </span>
              </button>
            );
          })}
        </div>
      ) : null}

      {isCloud ? (
        <ProviderKeySection
          providerTab={providerTab}
          keySaved={keySaved}
          editingKeyProvider={editingKeyProvider}
          keyInput={keyInput}
          keyBusy={keyBusy}
          keyError={keyError}
          confirmRemoveProv={confirmRemoveProv}
          onChangeKeyInput={onChangeKeyInput}
          onSaveAndLoadKey={onSaveAndLoadKey}
          onStartReplaceKey={onStartReplaceKey}
          onCancelReplaceKey={onCancelReplaceKey}
          onRequestRemoveProv={onRequestRemoveProv}
          onConfirmRemoveKey={onConfirmRemoveKey}
        />
      ) : null}

      {isCloud && !keySaved ? (
        <div className="models-dashed-notice">{copy.needKeyNotice}</div>
      ) : null}

      {hasList ? (
        <div>
          <div className="models-list-head">
            <h3 className="models-list-title">
              {isCloud ? copy.listTitleCloud(provName) : copy.listTitleLocal}
            </h3>
            <button
              type="button"
              className="models-btn-refresh"
              disabled={refreshBusy}
              onClick={onRefreshList}
            >
              {refreshBusy ? copy.refreshingBtn : copy.refreshListBtn}
            </button>
          </div>

          {listError ? (
            <div role="alert" className="error-banner">
              <span className="text-secondary">{listError}</span>
            </div>
          ) : null}

          {models.length === 0 ? (
            <div className="models-dashed-notice">
              {isCloud ? copy.emptyCloudList : copy.emptyLocalList}
            </div>
          ) : (
            <div role="group" aria-label={copy.modelsListAria} className="models-list-items">
              {models.map((m) => {
                const isSelected = selectedModelId === m.model_id;
                const statusTag = m.is_active
                  ? copy.tagActive
                  : m.evaluated
                    ? copy.tagEvaluated
                    : copy.tagUnevaluated;
                const statusTagClass = m.is_active
                  ? "pill models-tag-active"
                  : m.evaluated
                    ? "pill pill-info"
                    : "pill models-tag-neutral";
                return (
                  <button
                    key={m.model_id}
                    type="button"
                    aria-pressed={isSelected}
                    className={
                      isSelected
                        ? "models-item-btn models-item-btn-active"
                        : "models-item-btn"
                    }
                    onClick={() => onSelectModel(m.model_id)}
                  >
                    <span className="models-item-name">{m.name}</span>
                    {m.supports_tools === null ? (
                      <span className="pill models-tag-warn">
                        {copy.tagToolsUnconfirmed}
                      </span>
                    ) : null}
                    <span className={statusTagClass}>{statusTag}</span>
                  </button>
                );
              })}
            </div>
          )}
        </div>
      ) : null}
    </section>
  );
}
