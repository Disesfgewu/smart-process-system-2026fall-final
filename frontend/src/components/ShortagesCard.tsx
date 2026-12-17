import { ShortageClassItem } from "../api/inspections";
import { PageKey, ZH_TW } from "../i18n/zh-TW";

interface ShortagesCardProps {
  items: ShortageClassItem[];
  onNavigatePage: (page: PageKey) => void;
}

export function ShortagesCard({ items, onNavigatePage }: ShortagesCardProps) {
  const copy = ZH_TW.inspectionsPage;
  const maxShortage = Math.max(1, ...items.map((c) => c.shortage_count));

  return (
    <section className="glass shortages-card" aria-label={copy.shortagesAria}>
      <h2 className="card-title">{copy.shortagesTitle}</h2>
      {items.length === 0 ? (
        <p className="text-muted">{copy.noShortages}</p>
      ) : (
        <div className="shortage-list">
          {items.map((item) => (
            <div key={item.class_id} className="shortage-row">
              <span className="class-card-name">
                {`${ZH_TW.classesPage.classPrefix} ${item.class_id}`}
              </span>
              <progress
                className="metric-bar metric-bar-error"
                value={item.shortage_count}
                max={maxShortage}
              />
              <span className="shortage-count">{item.shortage_count}</span>
            </div>
          ))}
        </div>
      )}
      <p className="shortage-footer-note">
        {copy.askHintPrefix}
        <button
          type="button"
          className="inline-link-btn"
          onClick={() => onNavigatePage("chat")}
        >
          {copy.askAssistantExplain}
        </button>
      </p>
    </section>
  );
}
