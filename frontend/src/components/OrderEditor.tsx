import { FormEvent, useEffect, useRef, useState } from "react";
import { DatasetItem } from "../api/datasets";
import { createOrder, deleteOrder, OrderItem, updateOrder, WorkOrder } from "../api/orders";
import { useClassOptions } from "../hooks/useOrders";
import { ZH_TW } from "../i18n/zh-TW";
import { ApiErrorAlert, DisplayError, toDisplayError } from "./ApiErrorAlert";
import { DraftRow, OrderItemRows } from "./OrderItemRows";

interface OrderEditorProps {
  /** null = creating a new order. */
  order: WorkOrder | null;
  datasets: DatasetItem[];
  defaultDatasetId: number | null;
  onSaved: (order: WorkOrder, message: string) => void;
  onDeleted: (code: string) => void;
  onCancel: () => void;
  /** Called when a save/delete starts, so the page can clear stale notices. */
  onActionStart?: () => void;
}

function rowsFromOrder(order: WorkOrder | null, nextKey: () => number): DraftRow[] {
  if (!order || order.items.length === 0) {
    return [{ key: nextKey(), classId: "", quantity: "1" }];
  }
  return order.items.map((it) => ({
    key: nextKey(),
    classId: String(it.class_id),
    quantity: String(it.quantity),
  }));
}

function parseRows(rows: DraftRow[]): OrderItem[] | "invalid" | "duplicate" {
  const items: OrderItem[] = [];
  for (const row of rows) {
    const qty = Number(row.quantity);
    if (!row.classId || !Number.isInteger(qty) || qty <= 0) return "invalid";
    const classId = Number(row.classId);
    if (items.some((it) => it.class_id === classId)) return "duplicate";
    items.push({ class_id: classId, quantity: qty });
  }
  return items.length > 0 ? items : "invalid";
}

export function OrderEditor(props: OrderEditorProps) {
  const { order, datasets, defaultDatasetId, onSaved, onDeleted, onCancel } = props;
  const copy = ZH_TW.ordersPage;
  const keySeq = useRef(0);
  const nextKey = () => ++keySeq.current;
  const isNew = order === null;
  const [code, setCode] = useState("");
  const [datasetId, setDatasetId] = useState<number | null>(defaultDatasetId);
  const [rows, setRows] = useState<DraftRow[]>(() => rowsFromOrder(order, nextKey));
  const [saving, setSaving] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [error, setError] = useState<DisplayError | null>(null);
  const effectiveDatasetId = order ? order.dataset_id : datasetId;
  const classOptions = useClassOptions(effectiveDatasetId);

  useEffect(() => {
    setRows(rowsFromOrder(order, nextKey));
    setCode("");
    setError(null);
    setConfirmDelete(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [order]);

  useEffect(() => {
    if (isNew && datasetId === null && defaultDatasetId !== null) setDatasetId(defaultDatasetId);
  }, [isNew, datasetId, defaultDatasetId]);

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    props.onActionStart?.();
    const parsed = parseRows(rows);
    const problem = isNew && !code.trim()
      ? copy.needCode
      : effectiveDatasetId === null
        ? copy.needDataset
        : parsed === "invalid"
          ? copy.needItems
          : parsed === "duplicate"
            ? copy.duplicateClass
            : null;
    if (problem || typeof parsed === "string" || effectiveDatasetId === null) {
      setError({ message: problem ?? copy.needItems, hint: "" });
      return;
    }
    setError(null);
    setSaving(true);
    try {
      const saved = order
        ? await updateOrder(order.code, parsed)
        : await createOrder({ code: code.trim(), dataset_id: effectiveDatasetId, items: parsed });
      onSaved(saved, order ? copy.saved : copy.created(saved.code));
    } catch (err) {
      setError(toDisplayError(err));
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async () => {
    if (!order) return;
    props.onActionStart?.();
    setSaving(true);
    setError(null);
    try {
      await deleteOrder(order.code);
      onDeleted(order.code);
    } catch (err) {
      setError(toDisplayError(err));
      setConfirmDelete(false);
    } finally {
      setSaving(false);
    }
  };

  return (
    <section className="glass" aria-label={copy.editorAria}>
      <h2 className="card-title">{order ? copy.editTitle(order.code) : copy.createTitle}</h2>
      <form className="form-stack" onSubmit={handleSubmit} noValidate>
        {isNew ? (
          <>
            <label className="form-field">
              <span className="form-label">{copy.fields.code}</span>
              <input
                className="form-input mono"
                value={code}
                placeholder={copy.codePlaceholder}
                disabled={saving}
                onChange={(e) => setCode(e.target.value)}
              />
            </label>
            <label className="form-field">
              <span className="form-label">{copy.fields.dataset}</span>
              <select
                className="form-input"
                value={datasetId === null ? "" : String(datasetId)}
                disabled={saving}
                onChange={(e) => setDatasetId(e.target.value ? Number(e.target.value) : null)}
              >
                <option value="">{copy.needDataset}</option>
                {datasets.map((d) => (
                  <option key={d.dataset_id} value={String(d.dataset_id)}>
                    {d.name}
                  </option>
                ))}
              </select>
            </label>
          </>
        ) : (
          <p className="text-muted">
            {copy.datasetLine(order.dataset_name)}
            {order.inspection_count > 0 ? ` · ${copy.inspectionCountNote(order.inspection_count)}` : ""}
          </p>
        )}

        {classOptions.loading ? <p className="text-muted">{copy.loadingClasses}</p> : null}
        {!classOptions.loading && effectiveDatasetId !== null && classOptions.classes.length === 0 && !classOptions.error ? (
          <p className="text-muted">{copy.noClasses}</p>
        ) : null}
        <ApiErrorAlert error={classOptions.error} />
        <OrderItemRows
          rows={rows}
          classes={classOptions.classes}
          disabled={saving}
          onChange={setRows}
          nextKey={nextKey}
        />

        <ApiErrorAlert error={error} />

        <div className="sample-action-row">
          <button type="submit" className="btn-primary" disabled={saving}>
            {isNew ? (saving ? copy.creating : copy.create) : saving ? copy.saving : copy.save}
          </button>
          <button type="button" className="btn-secondary" disabled={saving} onClick={onCancel}>
            {copy.cancel}
          </button>
          {order ? (
            <button
              type="button"
              className="btn-danger-outline"
              disabled={saving}
              onClick={() => setConfirmDelete(true)}
            >
              {copy.delete}
            </button>
          ) : null}
        </div>
        {order && confirmDelete ? (
          <div className="sample-confirm-box" role="alertdialog" aria-label={copy.delete}>
            <p className="text-secondary">{copy.deleteConfirm(order.code)}</p>
            <div className="sample-action-row">
              <button type="button" className="btn-danger" disabled={saving} onClick={handleDelete}>
                {saving ? copy.deleting : copy.deleteConfirmYes}
              </button>
              <button
                type="button"
                className="btn-secondary"
                disabled={saving}
                onClick={() => setConfirmDelete(false)}
              >
                {copy.cancel}
              </button>
            </div>
          </div>
        ) : null}
      </form>
    </section>
  );
}
