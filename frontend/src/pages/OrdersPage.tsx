import { useState } from "react";
import { HealthStatus } from "../api/client";
import { OrderCsvImport } from "../components/OrderCsvImport";
import { OrderEditor } from "../components/OrderEditor";
import { OrderList } from "../components/OrderList";
import { OrderProgressCard } from "../components/OrderProgressCard";
import { useOrders } from "../hooks/useOrders";
import { ZH_TW } from "../i18n/zh-TW";

interface OrdersPageProps {
  health: HealthStatus | null;
  healthLoading: boolean;
  healthError: string | null;
  onRetryHealth: () => void;
}

/** "new" = create form open; string = editing that order code. */
type EditorTarget = "new" | { code: string } | null;

export function OrdersPage({ onRetryHealth }: OrdersPageProps) {
  const copy = ZH_TW.ordersPage;
  const state = useOrders();
  const [target, setTarget] = useState<EditorTarget>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const selectedCode = target !== null && target !== "new" ? target.code : null;
  const selectedOrder =
    selectedCode !== null ? state.orders.find((o) => o.code === selectedCode) ?? null : null;
  const editorDefaultDataset =
    typeof state.filter === "number" ? state.filter : state.activeDatasetId;

  return (
    <div className="page-stack">
      <header className="page-header">
        <div>
          <h1 className="page-title">{copy.title}</h1>
          <p className="text-secondary page-subtitle">{copy.subtitle}</p>
        </div>
        <div className="header-actions">
          <label className="form-inline">
            <span className="form-label">{copy.filterLabel}</span>
            <select
              className="form-input"
              value={state.filter === null ? "all" : String(state.filter)}
              onChange={(e) =>
                state.setFilter(e.target.value === "all" ? "all" : Number(e.target.value))
              }
            >
              <option value="all">{copy.allDatasets}</option>
              {state.datasets.map((d) => (
                <option key={d.dataset_id} value={String(d.dataset_id)}>
                  {d.name}
                </option>
              ))}
            </select>
          </label>
          <button
            type="button"
            className="btn-primary"
            onClick={() => {
              setNotice(null);
              setTarget("new");
            }}
          >
            {copy.newOrder}
          </button>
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
              void state.reloadAll();
            }}
          >
            {ZH_TW.status.retryLoad}
          </button>
        </section>
      ) : null}

      {notice ? (
        <p className="form-notice" role="status">{notice}</p>
      ) : null}

      <div className="two-col-inspections">
        <section className="glass inspections-table-card" aria-label={copy.listAria}>
          <h2 className="card-title">{copy.listTitle}</h2>
          {state.loading ? (
            <p className="text-secondary" aria-busy="true">
              {ZH_TW.status.loadingData}
            </p>
          ) : (
            <OrderList
              orders={state.orders}
              selectedCode={selectedCode}
              onSelect={(code) => {
                setNotice(null);
                setTarget({ code });
              }}
            />
          )}
        </section>

        <div className="orders-side">
          {target !== "new" && selectedOrder ? <OrderProgressCard order={selectedOrder} /> : null}
          {target === "new" || selectedOrder ? (
            <OrderEditor
              key={target === "new" ? "new" : selectedOrder?.code}
              order={target === "new" ? null : selectedOrder}
              datasets={state.datasets}
              defaultDatasetId={editorDefaultDataset}
              onSaved={(saved, message) => {
                setNotice(message);
                setTarget({ code: saved.code });
                void state.reloadOrders();
              }}
              onDeleted={(code) => {
                setNotice(copy.deleted(code));
                setTarget(null);
                void state.reloadOrders();
              }}
              onCancel={() => setTarget(null)}
              onActionStart={() => setNotice(null)}
            />
          ) : null}
          <OrderCsvImport
            datasets={state.datasets}
            defaultDatasetId={editorDefaultDataset}
            onImported={() => void state.reloadOrders()}
          />
        </div>
      </div>
    </div>
  );
}
