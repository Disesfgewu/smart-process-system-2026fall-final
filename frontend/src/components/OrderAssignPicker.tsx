import { useEffect, useState } from "react";
import { ApiClientError } from "../api/client";
import { assignInspectionOrder, getOrderSuggestions, OrderSuggestion } from "../api/inspections";
import { ZH_TW } from "../i18n/zh-TW";

interface Props {
  inspectionId: number;
  confirmed: boolean;
  value: number | null;
  onChange: (listId: number | null, code: string | null) => void;
  onAssigned: (code: string) => void;
}

/** Lets the user file a photo that was checked without a work order under an existing order. */
export function OrderAssignPicker({ inspectionId, confirmed, value, onChange, onAssigned }: Props) {
  const copy = ZH_TW.orderAssign;
  const [orders, setOrders] = useState<OrderSuggestion[] | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setOrders(null);
    getOrderSuggestions(inspectionId).then((res) => {
      if (active) setOrders(res.orders);
    }).catch((err) => {
      if (active) setError(err instanceof ApiClientError ? err.message : ZH_TW.errors.networkMessage);
    });
    return () => { active = false; };
  }, [inspectionId, confirmed]);

  async function assign() {
    if (value === null) return;
    setSaving(true);
    setError(null);
    try {
      onAssigned((await assignInspectionOrder(inspectionId, value)).code);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : ZH_TW.errors.networkMessage);
    } finally { setSaving(false); }
  }

  function pick(raw: string) {
    const found = orders?.find((o) => String(o.list_id) === raw) ?? null;
    onChange(found ? found.list_id : null, found ? found.code : null);
  }

  if (orders === null && !error) return <p className="photo-caption">{copy.loading}</p>;
  return (
    <div className="order-assign">
      {orders && !orders.length ? <p className="photo-caption">{copy.noOrders}</p> : null}
      {orders && orders.length ? (
        <div className="order-assign-row">
          <label className="order-assign-label">{copy.label}
            <select className="form-input" value={value === null ? "" : String(value)} disabled={saving}
              onChange={(e) => pick(e.target.value)}>
              <option value="">{copy.none}</option>
              {orders.map((o) => (
                <option key={o.list_id} value={String(o.list_id)}>
                  {copy.formatOption(o.code, o.fills, o.status, o.missing_total)}
                </option>
              ))}
            </select>
          </label>
          {confirmed ? (
            <button type="button" className="btn-primary" disabled={saving || value === null} onClick={() => void assign()}>
              {saving ? copy.assigning : copy.assignBtn}
            </button>
          ) : null}
        </div>
      ) : null}
      {orders && orders.length ? <p className="photo-caption">{confirmed ? copy.hintAfter : copy.hintBefore}</p> : null}
      {error ? <p role="alert">{error}</p> : null}
    </div>
  );
}
