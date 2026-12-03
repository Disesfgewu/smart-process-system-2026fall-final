import { HealthStatus } from "../api/client";
import { PageKey, ZH_TW } from "../i18n/zh-TW";

interface EmptyPageShellProps {
  pageKey: PageKey;
  health: HealthStatus | null;
  healthLoading: boolean;
  healthError: string | null;
  onRetryHealth: () => void;
}

export function EmptyPageShell({
  pageKey,
  health,
  healthLoading,
  healthError,
  onRetryHealth,
}: EmptyPageShellProps) {
  const copy = ZH_TW.emptyState.pages[pageKey];

  return (
    <div className="page-stack">
      <header className="page-header">
        <div>
          <h1 className="page-title">{copy.title}</h1>
          <p className="text-muted page-subtitle">{copy.subtitle}</p>
        </div>
        {health ? (
          <div className="header-pills">
            <span className="pill pill-success">{ZH_TW.status.connectedOk}</span>
            <span className="pill pill-info">
              {ZH_TW.status.activeClassesPrefix}
              <span className="mono">{health.class_count}</span>
            </span>
            <span className="pill pill-warn">
              {ZH_TW.status.pendingCandidatesPrefix}
              <span className="mono">{health.pending_candidates}</span>
            </span>
          </div>
        ) : null}
      </header>

      {healthError ? (
        <section className="error-banner" role="alert">
          <div>
            <h2 className="card-title">{ZH_TW.errors.networkTitle}</h2>
            <p className="text-secondary">{healthError}</p>
            <p className="text-muted error-hint">
              {ZH_TW.status.disconnectedHint}
            </p>
          </div>
          <button type="button" className="btn-primary" onClick={onRetryHealth}>
            {ZH_TW.status.retry}
          </button>
        </section>
      ) : healthLoading && !health ? (
        <section className="glass" aria-busy="true">
          <p className="text-secondary">{ZH_TW.status.loading}</p>
        </section>
      ) : (
        <section className="glass">
          <h2 className="card-title">{copy.emptyTitle}</h2>
          <p className="text-secondary card-body-copy">{copy.emptyDesc}</p>
          <div className="inner-panel next-step-panel">
            <p className="text-muted">
              {ZH_TW.emptyState.nextStepLabel}
              {copy.nextStep}
            </p>
          </div>
        </section>
      )}
    </div>
  );
}
