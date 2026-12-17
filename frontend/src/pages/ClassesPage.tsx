import { useCallback, useEffect, useRef, useState } from "react";
import {
  ClassDetailResponse,
  ClassListItem,
  ClassesSummaryResponse,
  deleteSample,
  getClassDetail,
  getClasses,
  getClassesSummary,
} from "../api/classes";
import { ApiClientError, HealthStatus } from "../api/client";
import { ActiveDatasetLink } from "../components/ActiveDatasetLink";
import { ClassDetailCard } from "../components/ClassDetailCard";
import { PageKey, ZH_TW } from "../i18n/zh-TW";
import { PartImage } from "../components/PartImage";

interface ClassesPageProps {
  health: HealthStatus | null;
  healthLoading: boolean;
  healthError: string | null;
  onRetryHealth: () => void;
  onNavigatePage: (page: PageKey) => void;
}

export function ClassesPage({ onRetryHealth, onNavigatePage }: ClassesPageProps) {
  const copy = ZH_TW.classesPage;
  const [summary, setSummary] = useState<ClassesSummaryResponse | null>(null);
  const [classes, setClasses] = useState<ClassListItem[]>([]);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [detail, setDetail] = useState<ClassDetailResponse | null>(null);
  const [selectedSampleId, setSelectedSampleId] = useState<number | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [detailLoading, setDetailLoading] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [deletingSample, setDeletingSample] = useState<boolean>(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const detailReqSeq = useRef<number>(0);

  const loadOverview = useCallback(async () => {
    setLoading(true);
    setErrorMsg(null);
    try {
      const [sumRes, listRes] = await Promise.all([
        getClassesSummary(),
        getClasses(1, 100),
      ]);
      setSummary(sumRes);
      setClasses(listRes.items);
      if (listRes.items.length > 0) {
        setSelectedId((prev) =>
          prev !== null && listRes.items.some((c) => c.class_id === prev)
            ? prev
            : listRes.items[0].class_id
        );
      } else {
        setSelectedId(null);
        setDetail(null);
      }
    } catch (err) {
      setErrorMsg(
        err instanceof ApiClientError ? err.message : ZH_TW.errors.networkMessage
      );
    } finally {
      setLoading(false);
    }
  }, []);

  const loadDetail = useCallback(async (classId: number) => {
    const reqId = ++detailReqSeq.current;
    setDetailLoading(true);
    setDetailError(null);
    try {
      const data = await getClassDetail(classId);
      if (reqId === detailReqSeq.current) {
        setDetail(data);
      }
    } catch (err) {
      if (reqId === detailReqSeq.current) {
        setDetailError(
          err instanceof ApiClientError ? err.message : ZH_TW.errors.networkMessage
        );
        setDetail(null);
      }
    } finally {
      if (reqId === detailReqSeq.current) {
        setDetailLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    void loadOverview();
  }, [loadOverview]);

  useEffect(() => {
    if (selectedId !== null) {
      setSelectedSampleId(null);
      setDeleteError(null);
      void loadDetail(selectedId);
    }
  }, [selectedId, loadDetail]);

  const handleDeleteSample = async (sampleId: number) => {
    if (selectedId === null) return;
    setDeletingSample(true);
    setDeleteError(null);
    try {
      await deleteSample(sampleId);
      setSelectedSampleId(null);
      await Promise.all([loadOverview(), loadDetail(selectedId)]);
    } catch (err) {
      setDeleteError(
        err instanceof ApiClientError ? err.message : ZH_TW.errors.networkMessage
      );
    } finally {
      setDeletingSample(false);
    }
  };

  const handleRetry = () => {
    onRetryHealth();
    void loadOverview();
  };

  return (
    <div className="page-stack">
      <header className="page-header">
        <h1 className="page-title">{copy.title}</h1>
        <ActiveDatasetLink onNavigatePage={onNavigatePage} />
      </header>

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
              <div className="summary-label">{copy.tiles.classCount}</div>
              <div className="summary-value">{summary?.class_count ?? 0}</div>
            </div>
            <div className="glass summary-tile">
              <div className="summary-label">{copy.tiles.sampleCount}</div>
              <div className="summary-value">{summary?.sample_count ?? 0}</div>
            </div>
            <div className="glass summary-tile summary-tile-warn">
              <div className="summary-label tone-warn">
                {copy.tiles.pendingCount}
              </div>
              <div className="summary-value tone-warn">
                {summary?.pending_candidates ?? 0}
              </div>
            </div>
            <div className="glass summary-tile">
              <div className="summary-label">{copy.tiles.confusingCount}</div>
              <div className="summary-value">
                {summary?.confusing_pair_count ?? 0}
              </div>
            </div>
          </section>

          {classes.length === 0 ? (
            <section className="glass">
              <h2 className="card-title">{copy.emptyTitle}</h2>
              <p className="text-secondary card-body-copy">{copy.emptyDesc}</p>
              <div className="inner-panel next-step-panel">
                <p className="text-muted">
                  {ZH_TW.emptyState.nextStepLabel}
                  {copy.emptyNext}
                </p>
              </div>
            </section>
          ) : (
            <div className="two-col-classes">
              <section className="glass classes-list-card" aria-label={copy.listTitle}>
                <h2 className="card-title">{copy.listTitle}</h2>
                <div className="class-card-grid" role="group" aria-label={copy.listTitle}>
                  {classes.map((item) => {
                    const active = item.class_id === selectedId;
                    return (
                      <button
                        key={item.class_id}
                        type="button"
                        aria-pressed={active}
                        className={
                          active ? "class-card-btn class-card-btn-active" : "class-card-btn"
                        }
                        onClick={() => setSelectedId(item.class_id)}
                      >
                        {item.representative_image_url ? (
                          <PartImage
                            src={item.representative_image_url}
                            alt={`${copy.classPrefix} ${item.class_id}`}
                            className="class-thumb"
                            loading="lazy"
                          />
                        ) : null}
                        <span className="class-card-name">
                          {`${copy.classPrefix} ${item.class_id}`}
                        </span>
                        {item.source_label ? (
                          <span className="class-card-source">{item.source_label}</span>
                        ) : null}
                        <span className="class-card-count">
                          {`${item.sample_count} ${copy.sampleUnit}`}
                        </span>
                      </button>
                    );
                  })}
                </div>
                <p className="classes-rule-note">{copy.ruleNote}</p>
              </section>

              <ClassDetailCard
                detail={detail}
                detailLoading={detailLoading}
                detailError={detailError}
                selectedSampleId={selectedSampleId}
                deletingSample={deletingSample}
                deleteError={deleteError}
                onSelectSample={(sid) => {
                  setDeleteError(null);
                  setSelectedSampleId(sid);
                }}
                onDeleteSample={handleDeleteSample}
                onRetryDetail={() => selectedId !== null && void loadDetail(selectedId)}
                onNavigatePage={onNavigatePage}
              />
            </div>
          )}
        </>
      )}
    </div>
  );
}
