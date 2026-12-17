import { ClassListItem } from "../api/classes";
import { ZH_TW } from "../i18n/zh-TW";

export interface DraftRow {
  key: number;
  classId: string;
  quantity: string;
}

interface OrderItemRowsProps {
  rows: DraftRow[];
  classes: ClassListItem[];
  disabled: boolean;
  onChange: (rows: DraftRow[]) => void;
  nextKey: () => number;
}

export function OrderItemRows({ rows, classes, disabled, onChange, nextKey }: OrderItemRowsProps) {
  const copy = ZH_TW.ordersPage;

  const update = (key: number, patch: Partial<DraftRow>) =>
    onChange(rows.map((row) => (row.key === key ? { ...row, ...patch } : row)));

  return (
    <div className="order-rows">
      {rows.map((row, idx) => {
        const known = classes.some((c) => String(c.class_id) === row.classId);
        return (
          <fieldset key={row.key} className="order-row">
            <legend className="visually-hidden">{copy.rowLabel(idx + 1)}</legend>
            <label className="form-field order-row-class">
              <span className="form-label">{copy.fields.classId}</span>
              <select
                className="form-input"
                value={row.classId}
                disabled={disabled}
                onChange={(e) => update(row.key, { classId: e.target.value })}
              >
                <option value="">{copy.chooseClass}</option>
                {!known && row.classId ? (
                  <option value={row.classId}>{copy.classOption(Number(row.classId), null)}</option>
                ) : null}
                {classes.map((c) => (
                  <option key={c.class_id} value={String(c.class_id)}>
                    {copy.classOption(c.class_id, c.source_label)}
                  </option>
                ))}
              </select>
            </label>
            <label className="form-field order-row-qty">
              <span className="form-label">{copy.fields.quantity}</span>
              <input
                className="form-input mono"
                type="number"
                min={1}
                step={1}
                inputMode="numeric"
                value={row.quantity}
                disabled={disabled}
                onChange={(e) => update(row.key, { quantity: e.target.value })}
              />
            </label>
            <button
              type="button"
              className="btn-secondary order-row-remove"
              disabled={disabled || rows.length <= 1}
              aria-label={copy.removeRowAria(idx + 1)}
              onClick={() => onChange(rows.filter((r) => r.key !== row.key))}
            >
              {copy.removeRow}
            </button>
          </fieldset>
        );
      })}
      <div>
        <button
          type="button"
          className="btn-secondary"
          disabled={disabled}
          onClick={() => onChange([...rows, { key: nextKey(), classId: "", quantity: "1" }])}
        >
          {copy.addRow}
        </button>
      </div>
    </div>
  );
}
