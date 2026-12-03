import { useState } from "react";
import { ToolItem } from "../api/tools";
import { ZH_TW } from "../i18n/zh-TW";

interface ToolActionsPanelProps {
  tools: ToolItem[];
  loading: boolean;
  errorMsg: string | null;
  togglingName: string | null;
  actionError: string | null;
  onRetry: () => void;
  onConfirmToggle: (toolName: string, nextEnabled: boolean) => void;
}

export function ToolActionsPanel({
  tools,
  loading,
  errorMsg,
  togglingName,
  actionError,
  onRetry,
  onConfirmToggle,
}: ToolActionsPanelProps) {
  const copy = ZH_TW.toolsPage;
  const [confirmTool, setConfirmTool] = useState<string | null>(null);

  return (
    <section className="glass tools-actions-card" aria-label={copy.actionsAria}>
      <h2 className="tools-section-heading">{copy.actionsTitle}</h2>
      <p className="tools-section-sub">{copy.actionsSubtitle}</p>

      {actionError ? (
        <div role="alert" className="candidate-action-error">
          {actionError}
        </div>
      ) : null}

      {errorMsg ? (
        <div className="error-banner" role="alert">
          <div>
            <strong>{ZH_TW.errors.networkTitle}</strong>
            <div className="text-secondary">{errorMsg}</div>
          </div>
          <button type="button" className="btn-secondary" onClick={onRetry}>
            {ZH_TW.status.retryLoad}
          </button>
        </div>
      ) : null}

      {loading && tools.length === 0 ? (
        <p className="text-secondary">{ZH_TW.status.loadingData}</p>
      ) : null}

      {!loading && !errorMsg && tools.length === 0 ? (
        <p className="text-muted">{copy.emptyToolsDesc}</p>
      ) : null}

      <div className="tools-list">
        {tools.map((tool) => {
          const isWrite = tool.requires_approval;
          const isConfirming = confirmTool === tool.tool_name;
          const isBusy = togglingName === tool.tool_name;
          const note = copy.toolDescriptions[tool.tool_name] ?? tool.description;
          const confirmTitle = tool.enabled
            ? copy.confirmDisableTitle(tool.display_name)
            : copy.confirmEnableTitle(tool.display_name);

          return (
            <div
              key={tool.tool_name}
              className={isWrite ? "tool-row tool-row-write" : "tool-row"}
            >
              <div className="tool-row-main">
                <div className="tool-row-title">{tool.display_name}</div>
                <div className="tool-row-note">{note}</div>
              </div>
              <span className={isWrite ? "pill tool-kind-write" : "pill tool-kind-read"}>
                {isWrite ? copy.kindWrite : copy.kindRead}
              </span>
              <button
                type="button"
                aria-pressed={tool.enabled}
                disabled={Boolean(togglingName)}
                className={
                  tool.enabled
                    ? "tool-toggle-btn tool-toggle-on"
                    : "tool-toggle-btn tool-toggle-off"
                }
                onClick={() =>
                  setConfirmTool((prev) =>
                    prev === tool.tool_name ? null : tool.tool_name
                  )
                }
              >
                {tool.enabled ? copy.enabledLabel : copy.disabledLabel}
              </button>

              {isConfirming ? (
                <div role="alertdialog" aria-label={confirmTitle} className="tool-confirm-box">
                  <p className="tool-confirm-text">{confirmTitle}</p>
                  <div className="tool-confirm-actions">
                    <button
                      type="button"
                      className="btn-primary"
                      disabled={isBusy}
                      onClick={() => {
                        setConfirmTool(null);
                        onConfirmToggle(tool.tool_name, !tool.enabled);
                      }}
                    >
                      {isBusy
                        ? copy.updatingBtn
                        : tool.enabled
                          ? copy.confirmDisableBtn
                          : copy.confirmEnableBtn}
                    </button>
                    <button
                      type="button"
                      className="btn-secondary"
                      disabled={isBusy}
                      onClick={() => setConfirmTool(null)}
                    >
                      {copy.cancelBtn}
                    </button>
                  </div>
                </div>
              ) : null}
            </div>
          );
        })}
      </div>
    </section>
  );
}
