import { useEffect, useState } from "react";
import { getInspectionDetail } from "../api/inspectionDetail";
import { ApiClientError } from "../api/client";
import { confirmInspection, InspectionConfirmation } from "../api/inspections";
import { ZH_TW } from "../i18n/zh-TW";

interface Props {
  inspectionId: number;
  row: InspectionConfirmation;
  onConfirmed: (value: InspectionConfirmation) => void;
  onCancel: () => void;
}

function countFields(counts: Record<string, number>): Record<string, string> {
  return Object.fromEntries(Object.entries(counts).map(([key, value]) => [key, String(value)]));
}

export function InspectionConfirmPanel({ inspectionId, row, onConfirmed, onCancel }: Props) {
  const copy = ZH_TW.inspectionsPage;
  const { confirmed_counts: rowCounts, confirmed_note: rowNote } = row;
  const [counts, setCounts] = useState(() => countFields(rowCounts ?? {}));
  const [newClassId, setNewClassId] = useState("");
  const [note, setNote] = useState(rowNote ?? "");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    setCounts(countFields(rowCounts ?? {}));
    setNote(rowNote ?? "");
    setNewClassId("");
    getInspectionDetail(inspectionId).then((detail) => {
      if (!active) return;
      const initial: Record<string, number> = Object.fromEntries(
        Object.keys(detail.expected_counts ?? {}).map((id) => [id, 0])
      );
      for (const det of detail.detections) {
        if (det.decision === "known" && det.class_id !== null) {
          const key = String(det.class_id);
          initial[key] = (initial[key] ?? 0) + 1;
        }
      }
      const values = { ...initial, ...(detail.confirmed_counts ?? rowCounts) };
      setCounts(countFields(values));
      setNote(detail.confirmed_note ?? rowNote ?? "");
      setLoading(false);
    }).catch((err) => {
      if (!active) return;
      setError(err instanceof ApiClientError ? err.message : ZH_TW.errors.networkMessage);
      setLoading(false);
    });
    return () => { active = false; };
  }, [inspectionId, rowCounts, rowNote]);

  function addClass() {
    const id = Number(newClassId);
    if (!/^\d+$/.test(newClassId) || !Number.isSafeInteger(id) || id <= 0 || String(id) in counts) {
      setError(copy.confirmClassInvalid);
      return;
    }
    setCounts((prev) => ({ ...prev, [String(id)]: "0" }));
    setNewClassId("");
    setError(null);
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    const values = Object.fromEntries(Object.entries(counts).map(([k, v]) => [k, Number(v)]));
    if (Object.values(counts).some((v) => !v.trim()) ||
        Object.values(values).some((v) => !Number.isSafeInteger(v) || v < 0)) {
      setError(copy.confirmInvalid);
      return;
    }
    setSaving(true);
    setError(null);
    try {
      onConfirmed(await confirmInspection(inspectionId, { confirmed_counts: values, confirmed_note: note }));
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : ZH_TW.errors.networkMessage);
    } finally { setSaving(false); }
  }

  return (
    <form className="inspection-confirm-panel" onSubmit={(e) => void submit(e)} aria-label={copy.confirmTitle}>
      {loading ? <p>{ZH_TW.status.loadingData}</p> : null}
      {error ? <p role="alert">{error}</p> : null}
      {!loading && !Object.keys(counts).length ? <p>{copy.confirmEmpty}</p> : null}
      <fieldset disabled={loading || saving || (error !== null && !Object.keys(counts).length)}>
        <legend>{copy.confirmTitle}</legend>
        <div className="inspection-count-fields">
          {Object.entries(counts).map(([id, value]) => (
            <label key={id}>{copy.confirmClass(id)}
              <input type="number" min="0" step="1" required value={value}
                onChange={(e) => setCounts((prev) => ({ ...prev, [id]: e.target.value }))} />
            </label>
          ))}
        </div>
        <div className="inspection-count-fields">
          <label>{copy.confirmOtherClass}
            <input type="number" min="1" step="1" value={newClassId}
              onChange={(e) => setNewClassId(e.target.value)} />
          </label>
          <button className="btn-secondary" type="button" onClick={addClass}>{copy.confirmAddClass}</button>
        </div>
        <label>{copy.confirmNote}<textarea value={note} onChange={(e) => setNote(e.target.value)} /></label>
        <button className="btn-primary" type="submit">{saving ? copy.confirming : copy.confirmSubmit}</button>
      </fieldset>
      <button className="btn-secondary" type="button" disabled={saving} onClick={onCancel}>{copy.cancelConfirm}</button>
    </form>
  );
}
