import { useEffect, useState } from "react";
import { listDatasets } from "../api/datasets";
import { PageKey, ZH_TW } from "../i18n/zh-TW";

interface ActiveDatasetLinkProps {
  onNavigatePage: (page: PageKey) => void;
}

/** Header chip showing the active dataset name, linking to the datasets page. */
export function ActiveDatasetLink({ onNavigatePage }: ActiveDatasetLinkProps) {
  const copy = ZH_TW.datasetsPage;
  const [name, setName] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    let cancelled = false;
    listDatasets()
      .then((res) => {
        if (cancelled) return;
        setName(res.items.find((d) => d.is_active)?.name ?? null);
        setLoaded(true);
      })
      .catch(() => {
        if (!cancelled) setLoaded(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  if (!loaded) {
    return null;
  }

  return (
    <div className="active-dataset-chip">
      <span className="text-secondary">
        {name ? copy.activeIndicator : copy.activeNone}
        {name ? <strong className="active-dataset-name">{name}</strong> : null}
      </span>
      <button type="button" className="inline-link-btn" onClick={() => onNavigatePage("datasets")}>
        {copy.manageLink}
      </button>
    </div>
  );
}
