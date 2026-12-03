import { CandidateFilterTab, CandidateStatus } from "../api/candidates";
import { HealthStatus } from "../api/client";
import { CandidateDetailPanel } from "../components/CandidateDetailPanel";
import { useCandidatesPage } from "../hooks/useCandidatesPage";
import { PageKey, ZH_TW } from "../i18n/zh-TW";

interface CandidatesPageProps {
  health: HealthStatus | null;
  healthLoading: boolean;
  healthError: string | null;
  onRetryHealth: () => void;
  onNavigatePage: (page: PageKey) => void;
  onRefreshHealth: () => void;
}

function statusPillClass(status: CandidateStatus): string {
  if (status === "pending") {
    return "pill pill-candidate-pending";
  }
  if (status === "approved") {
    return "pill pill-candidate-approved";
  }
  return "pill pill-candidate-closed";
}

export function CandidatesPage({
  onNavigatePage,
  onRefreshHealth,
}: CandidatesPageProps) {
  const copy = ZH_TW.candidatesPage;
  const state = useCandidatesPage(onRefreshHealth);

  const tabOptions: { key: CandidateFilterTab; label: string; count: number | null }[] = [
    { key: "pending", label: copy.tabs.pending, count: state.counts.pending },
    { key: "approved", label: copy.tabs.approved, count: state.counts.approved },
    { key: "closed", label: copy.tabs.closed, count: state.counts.closed },
    { key: "all", label: copy.tabs.all, count: null },
  ];

  const showDetailAside =
    state.detail !== null || state.detailLoading || state.detailError !== null;

  return (
    <div className="page-wrap">
      <header className="page-header">
        <h1 className="page-title">{copy.title}</h1>
      </header>

      <div role="tablist" aria-label={copy.tabsAria} className="candidate-tabs">
        {tabOptions.map((t) => {
          const active = state.tab === t.key;
          return (
            <button
              key={t.key}
              type="button"
              role="tab"
              aria-selected={active}
              className={
                active ? "candidate-tab-btn candidate-tab-btn-active" : "candidate-tab-btn"
              }
              onClick={() => state.handleSelectTab(t.key)}
            >
              {copy.formatTabLabel(t.label, t.count)}
            </button>
          );
        })}
      </div>

      {state.listError ? (
        <section className="error-banner" role="alert">
          <div>
            <strong>{ZH_TW.errors.networkTitle}</strong>
            <div className="text-secondary">{state.listError}</div>
          </div>
          <button type="button" className="btn-secondary" onClick={state.reloadList}>
            {ZH_TW.status.retryLoad}
          </button>
        </section>
      ) : null}

      <div className="candidates-layout">
        <section aria-label={copy.listAria} className="candidates-list-col">
          {state.listLoading && state.items.length === 0 ? (
            <div className="glass candidate-empty-card">
              <p className="text-secondary">{ZH_TW.status.loadingData}</p>
            </div>
          ) : null}

          {!state.listLoading && !state.listError && state.items.length === 0 ? (
            <div className="glass candidate-empty-card">
              <h2 className="card-title">{copy.emptyTitle}</h2>
              <p className="text-secondary">
                {state.tab === "pending" ? copy.emptyPendingDesc : copy.emptyFilteredDesc}
              </p>
              <p className="text-muted">{copy.emptyNextHint}</p>
              <div className="candidate-confirm-actions">
                <button
                  type="button"
                  className="btn-primary"
                  onClick={() => onNavigatePage("chat")}
                >
                  {copy.goToChatBtn}
                </button>
                {state.tab !== "all" ? (
                  <button
                    type="button"
                    className="btn-secondary"
                    onClick={() => state.handleSelectTab("all")}
                  >
                    {copy.showAllBtn}
                  </button>
                ) : null}
              </div>
            </div>
          ) : null}

          {state.items.map((item) => {
            const active = state.selectedId === item.candidate_id;
            const thumbBox = item.preview_bbox
              ? `${item.preview_bbox[0]} ${item.preview_bbox[1]} ${Math.max(1, item.preview_bbox[2])} ${Math.max(1, item.preview_bbox[3])}`
              : "0 0 48 48";
            return (
              <button
                key={item.candidate_id}
                type="button"
                aria-pressed={active}
                className={
                  active ? "candidate-row-btn candidate-row-btn-active" : "candidate-row-btn"
                }
                onClick={() => state.handleSelectCandidate(item.candidate_id)}
              >
                {item.preview_image_url && item.image_width && item.image_height ? (
                  <svg viewBox={thumbBox} className="candidate-row-thumb" aria-hidden="true">
                    <image
                      href={item.preview_image_url}
                      width={item.image_width}
                      height={item.image_height}
                    />
                  </svg>
                ) : (
                  <span className="candidate-row-thumb" aria-hidden="true" />
                )}
                <span className="candidate-row-body">
                  <span className="candidate-row-title">{copy.formatTitle(item.image_count)}</span>
                  <span className="candidate-row-desc">
                    {copy.formatSource(item.image_count, item.source_expected_code)}
                  </span>
                </span>
                <span className={statusPillClass(item.status)}>
                  {copy.statusLabels[item.status]}
                </span>
              </button>
            );
          })}

          {state.totalPages > 1 ? (
            <div className="pagination-bar">
              <span className="text-muted">
                {ZH_TW.inspectionsPage.pagination.formatSummary(
                  state.page,
                  state.totalPages,
                  state.total
                )}
              </span>
              <div className="pagination-controls">
                <button
                  type="button"
                  className="btn-secondary"
                  disabled={state.page <= 1}
                  onClick={() => state.setPage((p) => Math.max(1, p - 1))}
                >
                  {ZH_TW.inspectionsPage.pagination.prev}
                </button>
                <button
                  type="button"
                  className="btn-secondary"
                  disabled={state.page >= state.totalPages}
                  onClick={() => state.setPage((p) => Math.min(state.totalPages, p + 1))}
                >
                  {ZH_TW.inspectionsPage.pagination.next}
                </button>
              </div>
            </div>
          ) : null}
        </section>

        {showDetailAside ? (
          <CandidateDetailPanel
            detail={state.detail}
            loading={state.detailLoading}
            errorMsg={state.detailError}
            submitting={state.submitting}
            actionError={state.actionError}
            onRetryDetail={state.reloadDetail}
            onApprove={state.onApprove}
            onMerge={state.onMerge}
            onReject={state.onReject}
          />
        ) : null}
      </div>
    </div>
  );
}
