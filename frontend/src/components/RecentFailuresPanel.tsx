import { ToolCallItem } from "../api/tools";
import { ZH_TW } from "../i18n/zh-TW";

interface RecentFailuresPanelProps {
  failures: ToolCallItem[];
  loading: boolean;
  errorMsg: string | null;
  onRetry: () => void;
}

export function RecentFailuresPanel({
  failures,
  loading,
  errorMsg,
  onRetry,
}: RecentFailuresPanelProps) {
  const copy = ZH_TW.toolsPage;

  return (
    <section className="glass tools-failures-card" aria-label={copy.failuresAria}>
      <h2 className="tools-section-heading-mb">{copy.failuresTitle}</h2>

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

      {loading && failures.length === 0 ? (
        <p className="text-secondary">{ZH_TW.status.loadingData}</p>
      ) : null}

      {!loading && !errorMsg && failures.length === 0 ? (
        <div className="inner-panel">
          <strong className="tool-fail-name">{copy.emptyFailuresTitle}</strong>
          <p className="text-muted card-body-copy">{copy.emptyFailuresDesc}</p>
        </div>
      ) : null}

      <div className="tool-fails-list">
        {failures.map((item) => (
          <article key={item.call_id} className="tool-fail-card">
            <div className="tool-fail-head">
              <h3 className="tool-fail-name">{item.display_name}</h3>
              <span className="tool-fail-time">
                {copy.formatCallTime(item.created_at)}
              </span>
            </div>
            <p className="tool-fail-why">
              {copy.whatHappenedPrefix}
              {item.error_reason || copy.unknownFailureReason}
            </p>
            <p className="tool-fail-fix">
              {copy.howHandledPrefix}
              {copy.describeHandling(item.status, item.fix_hint)}
            </p>
          </article>
        ))}
      </div>
    </section>
  );
}
