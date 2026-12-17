import { FormEvent, useState } from "react";
import { ConversationOrderDraft, createOrder, getConversationOrderDraft } from "../api/orders";
import { PageKey, ZH_TW } from "../i18n/zh-TW";
import { ApiErrorAlert, DisplayError, toDisplayError } from "./ApiErrorAlert";

interface ConversationOrderPanelProps {
  conversationId: number | null;
  onNavigatePage: (page: PageKey) => void;
}

/** Turns the confirmed photos of this conversation into a work order the user can edit and submit. */
export function ConversationOrderPanel({ conversationId, onNavigatePage }: ConversationOrderPanelProps) {
  const copy = ZH_TW.chatOrder;
  const [draft, setDraft] = useState<ConversationOrderDraft | null>(null);
  const [quantities, setQuantities] = useState<Record<number, string>>({});
  const [code, setCode] = useState("");
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<DisplayError | null>(null);
  const [created, setCreated] = useState<string | null>(null);

  async function loadDraft() {
    if (conversationId === null) return;
    setLoading(true);
    setError(null);
    setCreated(null);
    try {
      const next = await getConversationOrderDraft(conversationId);
      setDraft(next);
      setQuantities(Object.fromEntries(next.items.map((it) => [it.class_id, String(it.quantity)])));
    } catch (err) {
      setError(toDisplayError(err));
    } finally {
      setLoading(false);
    }
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (!draft || draft.dataset_id === null) return;
    const items = draft.items
      .map((it) => ({ class_id: it.class_id, quantity: Number.parseInt(quantities[it.class_id] ?? "0", 10) }))
      .filter((it) => Number.isFinite(it.quantity) && it.quantity > 0);
    const problem = !code.trim() ? copy.needCode : items.length === 0 ? copy.needItems : null;
    if (problem) {
      setError({ message: problem, hint: "" });
      return;
    }
    setSaving(true);
    setError(null);
    try {
      const saved = await createOrder({ code: code.trim(), dataset_id: draft.dataset_id, items });
      setCreated(saved.code);
      setCode("");
    } catch (err) {
      setError(toDisplayError(err));
    } finally {
      setSaving(false);
    }
  }

  const hasItems = draft !== null && draft.items.length > 0;
  return (
    <section className="glass conv-order" aria-label={copy.title}>
      <div className="photo-card-head">
        <h2 className="card-title">{copy.title}</h2>
        <button type="button" className="photo-link-btn" disabled={loading || conversationId === null}
          onClick={() => void loadDraft()}>
          {loading ? copy.loading : draft ? copy.refresh : copy.start}
        </button>
      </div>
      <p className="photo-caption">{copy.intro}</p>
      {draft && !hasItems ? <p className="text-secondary">{copy.empty}</p> : null}
      {draft && hasItems ? (
        <form className="conv-order-form" onSubmit={(e) => void handleSubmit(e)}>
          <p className="text-secondary">
            {copy.formatSummary(draft.confirmed_photo_count, draft.unconfirmed_photo_count)}
            {" "}{copy.formatDataset(draft.dataset_name)}
          </p>
          {draft.mixed_datasets ? <p className="text-warn">{copy.mixedDatasets}</p> : null}
          <ul className="conv-order-items">
            {draft.items.map((it) => (
              <li key={it.class_id}>
                <span>{copy.classLabel(it.class_id)}</span>
                <input type="number" min={0} className="form-input conv-order-qty" aria-label={copy.quantityAria(it.class_id)}
                  value={quantities[it.class_id] ?? ""} disabled={saving}
                  onChange={(e) => setQuantities({ ...quantities, [it.class_id]: e.target.value })} />
              </li>
            ))}
          </ul>
          <p className="photo-caption">{copy.quantityHint}</p>
          <label className="form-field">
            <span className="form-label">{copy.codeLabel}</span>
            <input className="form-input mono" value={code} placeholder={copy.codePlaceholder} disabled={saving}
              onChange={(e) => setCode(e.target.value)} />
          </label>
          <button type="submit" className="btn-primary" disabled={saving || draft.dataset_id === null}>
            {saving ? copy.submitting : copy.submit}
          </button>
        </form>
      ) : null}
      <ApiErrorAlert error={error} />
      {created ? (
        <div className="photo-confirm-note" role="status">
          <p>{copy.formatCreated(created)}</p>
          <button type="button" className="photo-link-btn" onClick={() => onNavigatePage("orders")}>
            {copy.viewOrders}
          </button>
        </div>
      ) : null}
    </section>
  );
}
