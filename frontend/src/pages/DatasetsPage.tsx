import { HealthStatus } from "../api/client";
import { ApiErrorAlert } from "../components/ApiErrorAlert";
import { DatasetImportPanel } from "../components/DatasetImportPanel";
import { DatasetList } from "../components/DatasetList";
import { useDatasets } from "../hooks/useDatasets";
import { ZH_TW } from "../i18n/zh-TW";

interface DatasetsPageProps {
  health: HealthStatus | null;
  healthLoading: boolean;
  healthError: string | null;
  onRetryHealth: () => void;
  onRefreshHealth: () => void;
}

export function DatasetsPage({ onRetryHealth, onRefreshHealth }: DatasetsPageProps) {
  const copy = ZH_TW.datasetsPage;
  const state = useDatasets(onRefreshHealth);

  return (
    <div className="page-stack">
      <header className="page-header">
        <div>
          <h1 className="page-title">{copy.title}</h1>
          <p className="text-secondary page-subtitle">{copy.subtitle}</p>
        </div>
      </header>

      {state.loadError ? (
        <section className="error-banner" role="alert">
          <div>
            <h2 className="card-title">{ZH_TW.errors.networkTitle}</h2>
            <p className="text-secondary">{state.loadError.message}</p>
          </div>
          <button
            type="button"
            className="btn-primary"
            onClick={() => {
              onRetryHealth();
              void state.reload(false);
            }}
          >
            {ZH_TW.status.retryLoad}
          </button>
        </section>
      ) : null}

      <div className="two-col-inspections">
        <section className="glass inspections-table-card" aria-label={copy.listTitle}>
          <h2 className="card-title">{copy.listTitle}</h2>
          {state.anyImporting ? (
            <p className="text-muted form-explain" aria-live="polite">
              {copy.pollingNote}
            </p>
          ) : null}
          <ApiErrorAlert error={state.actionError} />
          {state.loading ? (
            <p className="text-secondary" aria-busy="true">
              {ZH_TW.status.loadingData}
            </p>
          ) : (
            <DatasetList
              datasets={state.datasets}
              busyId={state.busyId}
              onActivate={(id) => void state.activate(id)}
              onDelete={state.remove}
            />
          )}
        </section>
        <div className="shortages-card-wrap">
          <DatasetImportPanel onStarted={state.addStarted} />
        </div>
      </div>
    </div>
  );
}
