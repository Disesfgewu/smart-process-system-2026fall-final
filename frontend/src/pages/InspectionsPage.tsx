import { Fragment, useCallback, useEffect, useState } from "react";
import { InspectionConfirmPanel } from "../components/InspectionConfirmPanel";
import { ApiClientError, HealthStatus } from "../api/client";
import {
  downloadReport,
  getInspections,
  getInspectionsSummary,
  InspectionPeriod,
  InspectionRowItem,
  InspectionsSummaryResponse,
} from "../api/inspections";
import { ShortagesCard } from "../components/ShortagesCard";
import { PageKey, ZH_TW } from "../i18n/zh-TW";

interface InspectionsPageProps {
  health: HealthStatus | null;
  healthLoading: boolean;
  healthError: string | null;
  onRetryHealth: () => void;
  onNavigatePage: (page: PageKey) => void;
}

const PERIOD_KEYS: InspectionPeriod[] = ["today", "week", "month"];

function formatLocalTime(iso: string): string {
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) {
    return iso;
  }
  return dt.toLocaleString("zh-TW", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

export function InspectionsPage({ onRetryHealth, onNavigatePage }: InspectionsPageProps) {
  const copy = ZH_TW.inspectionsPage;
  const [confirmId, setConfirmId] = useState<number | null>(null);
  const [period, setPeriod] = useState<InspectionPeriod>("today");
  const [page, setPage] = useState<number>(1);
  const [summary, setSummary] = useState<InspectionsSummaryResponse | null>(null);
  const [rows, setRows] = useState<InspectionRowItem[]>([]);
  const [total, setTotal] = useState<number>(0);
  const [loading, setLoading] = useState<boolean>(true);
  const [downloading, setDownloading] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [reportError, setReportError] = useState<string | null>(null);
  const pageSize = 20;

  const loadData = useCallback(async () => {
    setLoading(true);
    setErrorMsg(null);
    try {
      const [sumRes, listRes] = await Promise.all([
        getInspectionsSummary(period),
        getInspections(period, page, pageSize),
      ]);
      setSummary(sumRes);
      setRows(listRes.items);
      setTotal(listRes.total);
    } catch (err) {
      setErrorMsg(
        err instanceof ApiClientError ? err.message : ZH_TW.errors.networkMessage
      );
    } finally {
      setLoading(false);
    }
  }, [period, page]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const handleSelectPeriod = (next: InspectionPeriod) => {
    setConfirmId(null);
    setPeriod(next);
    setPage(1);
    setReportError(null);
  };

  const handleDownload = async () => {
    setDownloading(true);
    setReportError(null);
    try {
      await downloadReport(period);
    } catch (err) {
      setReportError(
        err instanceof ApiClientError ? err.message : ZH_TW.errors.networkMessage
      );
    } finally {
      setDownloading(false);
    }
  };

  const handleRetry = () => {
    onRetryHealth();
    void loadData();
  };
  const totalPages = Math.max(1, Math.ceil(total / pageSize));

  return (
    <div className="page-stack">
      <header className="page-header">
        <h1 className="page-title">{copy.title}</h1>
        <div className="header-actions">
          <div className="range-group" role="group" aria-label={copy.periodAria}>
            {PERIOD_KEYS.map((key) => {
              const active = key === period;
              return (
                <button
                  key={key}
                  type="button"
                  aria-pressed={active}
                  className={active ? "range-btn range-btn-active" : "range-btn"}
                  onClick={() => handleSelectPeriod(key)}
                >
                  {copy.periods[key]}
                </button>
              );
            })}
          </div>
          <button
            type="button"
            className="btn-primary btn-with-icon"
            disabled={downloading}
            onClick={() => void handleDownload()}
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M12 3v12M7 10l5 5 5-5M5 21h14" />
            </svg>
            {downloading ? copy.downloading : copy.downloadReport}
          </button>
        </div>
      </header>

      {reportError ? (
        <section className="error-banner" role="alert">
          <p className="text-secondary">{reportError}</p>
        </section>
      ) : null}

      {errorMsg ? (
        <section className="error-banner" role="alert">
          <div>
            <h2 className="card-title">{ZH_TW.errors.networkTitle}</h2>
            <p className="text-secondary">{errorMsg}</p>
          </div>
          <button type="button" className="btn-primary" onClick={handleRetry}>
            {ZH_TW.status.retryLoad}
          </button>
        </section>
      ) : loading ? (
        <section className="glass" aria-busy="true">
          <p className="text-secondary">{ZH_TW.status.loadingData}</p>
        </section>
      ) : (
        <>
          <section className="summary-grid" aria-label={copy.summaryAria}>
            <div className="glass summary-tile">
              <div className="summary-label">{copy.tiles.total}</div>
              <div className="summary-value">{summary?.total_inspections ?? 0}</div>
            </div>
            <div className="glass summary-tile">
              <div className="summary-label tone-success">{copy.tiles.match}</div>
              <div className="summary-value tone-success">{summary?.match_count ?? 0}</div>
            </div>
            <div className="glass summary-tile">
              <div className="summary-label tone-error">{copy.tiles.mismatch}</div>
              <div className="summary-value tone-error">{summary?.mismatch_count ?? 0}</div>
            </div>
            <div className="glass summary-tile">
              <div className="summary-label tone-warn">{copy.tiles.unseen}</div>
              <div className="summary-value tone-warn">{summary?.unseen_detected_count ?? 0}</div>
            </div>
          </section>

          <div className="two-col-inspections">
            <section className="glass inspections-table-card" aria-label={copy.listAria}>
              <h2 className="card-title">{copy.listTitle}</h2>
              {rows.length === 0 ? (
                <div className="inner-panel">
                  <p className="text-secondary">{copy.emptyTitle}</p>
                  <p className="text-muted error-hint">{copy.emptyDesc}</p>
                  <p className="text-muted error-hint">{ZH_TW.emptyState.nextStepLabel}{copy.emptyNext}</p>
                </div>
              ) : (
                <>
                  <div className="table-scroll">
                    <table className="data-table">
                      <thead>
                        <tr>
                          <th scope="col">{copy.columns.time}</th>
                          <th scope="col">{copy.columns.order}</th>
                          <th scope="col">{copy.columns.result}</th>
                          <th scope="col">{copy.columns.note}</th>
                          <th scope="col">{copy.confirmationColumn}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {rows.map((row) => {
                          const pillClass =
                            row.result === "match"
                              ? "pill pill-success pill-match"
                              : row.result === "mismatch"
                                ? "pill pill-error pill-mismatch"
                                : "pill pill-warn pill-undetermined";
                          return (
                            <Fragment key={row.inspection_id}><tr>
                              <td className="cell-mono-nowrap">{formatLocalTime(row.created_at)}</td>
                              <td className="cell-mono-nowrap">{row.expected_code ?? copy.noOrderLabel}</td>
                              <td><span className={pillClass}>{copy.results[row.result]}</span></td>
                              <td className="cell-note">{copy.formatDetails(row.details)}</td>
                              <td>
                                <span className={row.confirmed_at ? "pill pill-success" : "pill pill-warn"}>
                                  {row.confirmed_at ? `${copy.confirmed} ${formatLocalTime(row.confirmed_at)}` : copy.pending}
                                </span>
                                <button type="button" className="btn-secondary" onClick={() => setConfirmId(row.inspection_id)}>{copy.confirmTitle}</button>
                              </td>
                            </tr>
                            {confirmId === row.inspection_id ? <tr><td colSpan={5}>
                              <InspectionConfirmPanel key={row.inspection_id} inspectionId={row.inspection_id} row={row}
                                onCancel={() => setConfirmId(null)} onConfirmed={(value) => {
                                  setRows((prev) => prev.map((item) => item.inspection_id === row.inspection_id ? { ...item, ...value } : item));
                                  setConfirmId(null);
                                }} />
                            </td></tr> : null}</Fragment>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                  <div className="pagination-bar">
                    <span className="text-muted">
                      {copy.pagination.formatSummary(page, totalPages, total)}
                    </span>
                    <div className="pagination-controls">
                      <button type="button" className="btn-secondary" disabled={page <= 1} onClick={() => setPage((p) => Math.max(1, p - 1))}>
                        {copy.pagination.prev}
                      </button>
                      <button type="button" className="btn-secondary" disabled={page >= totalPages} onClick={() => setPage((p) => Math.min(totalPages, p + 1))}>
                        {copy.pagination.next}
                      </button>
                    </div>
                  </div>
                </>
              )}
            </section>
            <ShortagesCard items={summary?.most_shortaged_classes ?? []} onNavigatePage={onNavigatePage} />
          </div>
        </>
      )}
    </div>
  );
}
