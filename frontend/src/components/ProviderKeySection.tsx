import { ProviderId } from "../api/models";
import { ZH_TW } from "../i18n/zh-TW";

interface ProviderKeySectionProps {
  providerTab: ProviderId;
  keySaved: boolean;
  editingKeyProvider: ProviderId | null;
  keyInput: string;
  keyBusy: boolean;
  keyError: string | null;
  confirmRemoveProv: ProviderId | null;
  onChangeKeyInput: (val: string) => void;
  onSaveAndLoadKey: () => void;
  onStartReplaceKey: (prov: ProviderId) => void;
  onCancelReplaceKey: () => void;
  onRequestRemoveProv: (prov: ProviderId | null) => void;
  onConfirmRemoveKey: (prov: ProviderId) => void;
}

export function ProviderKeySection({
  providerTab,
  keySaved,
  editingKeyProvider,
  keyInput,
  keyBusy,
  keyError,
  confirmRemoveProv,
  onChangeKeyInput,
  onSaveAndLoadKey,
  onStartReplaceKey,
  onCancelReplaceKey,
  onRequestRemoveProv,
  onConfirmRemoveKey,
}: ProviderKeySectionProps) {
  const copy = ZH_TW.modelsPage;
  const provName = copy.providerNames[providerTab];
  const showKeyInput = !keySaved || editingKeyProvider === providerTab;

  if (showKeyInput) {
    return (
      <div className="models-key-block">
        <label htmlFor="provider-api-key-input" className="models-key-label">
          {copy.keyInputLabel(provName)}
        </label>
        <div className="models-key-row">
          <input
            id="provider-api-key-input"
            type="password"
            autoComplete="off"
            className="models-key-input"
            placeholder={copy.keyInputPlaceholder}
            value={keyInput}
            disabled={keyBusy}
            onChange={(e) => onChangeKeyInput(e.target.value)}
          />
          <button
            type="button"
            className="btn-primary"
            disabled={keyBusy}
            onClick={onSaveAndLoadKey}
          >
            {keyBusy ? copy.keySavingAndLoading : copy.keySaveAndLoad}
          </button>
          {editingKeyProvider === providerTab ? (
            <button
              type="button"
              className="btn-secondary"
              disabled={keyBusy}
              onClick={onCancelReplaceKey}
            >
              {copy.keyCancelReplaceBtn}
            </button>
          ) : null}
        </div>
        <p className="text-muted">{copy.keyInputHint}</p>
        {keyError ? (
          <div role="alert" className="error-banner">
            <span className="text-secondary">{keyError}</span>
          </div>
        ) : null}
      </div>
    );
  }

  return (
    <div className="models-key-block">
      <div className="models-key-label">{copy.keyInputLabel(provName)}</div>
      <div className="models-key-row">
        <div aria-label={copy.keySavedAria} className="models-key-saved-box">
          <span aria-hidden="true" className="models-key-dots">
            {copy.keyMaskDots}
          </span>
          <span className="models-key-saved-text">{copy.keySavedBadge}</span>
        </div>
        <button
          type="button"
          className="btn-secondary"
          disabled={keyBusy}
          onClick={() => onStartReplaceKey(providerTab)}
        >
          {copy.keyReplaceBtn}
        </button>
        <button
          type="button"
          className="models-btn-danger-outline"
          disabled={keyBusy}
          onClick={() => onRequestRemoveProv(providerTab)}
        >
          {copy.keyRemoveBtn}
        </button>
      </div>
      <p className="text-muted">{copy.keySavedHint}</p>
      {confirmRemoveProv === providerTab ? (
        <div role="alertdialog" className="models-confirm-box">
          <p className="text-secondary">{copy.keyRemoveConfirmTitle(provName)}</p>
          <div className="models-key-row">
            <button
              type="button"
              className="btn-primary"
              disabled={keyBusy}
              onClick={() => onConfirmRemoveKey(providerTab)}
            >
              {copy.keyRemoveConfirmYes}
            </button>
            <button
              type="button"
              className="btn-secondary"
              disabled={keyBusy}
              onClick={() => onRequestRemoveProv(null)}
            >
              {copy.keyRemoveCancel}
            </button>
          </div>
        </div>
      ) : null}
      {keyError ? (
        <div role="alert" className="error-banner">
          <span className="text-secondary">{keyError}</span>
        </div>
      ) : null}
    </div>
  );
}
