import { useCallback, useEffect, useState } from "react";
import { ClassListItem, getClasses } from "../api/classes";
import { DatasetItem, listDatasets } from "../api/datasets";
import { listOrders, WorkOrder } from "../api/orders";
import { DisplayError, toDisplayError } from "../components/ApiErrorAlert";

/** "all" = no dataset filter; null = not decided yet (waiting for datasets). */
export type DatasetFilter = number | "all" | null;

export function useOrders() {
  const [datasets, setDatasets] = useState<DatasetItem[]>([]);
  const [filter, setFilter] = useState<DatasetFilter>(null);
  const [orders, setOrders] = useState<WorkOrder[]>([]);
  const [loading, setLoading] = useState<boolean>(true);
  const [loadError, setLoadError] = useState<DisplayError | null>(null);

  const loadDatasets = useCallback(async () => {
    try {
      const res = await listDatasets();
      setDatasets(res.items);
      setFilter((prev) => {
        if (prev !== null) return prev;
        const active = res.items.find((d) => d.is_active);
        return active ? active.dataset_id : "all";
      });
    } catch (err) {
      setLoadError(toDisplayError(err));
      setFilter((prev) => prev ?? "all");
    }
  }, []);

  const reloadOrders = useCallback(async () => {
    if (filter === null) return;
    setLoading(true);
    try {
      const res = await listOrders(filter === "all" ? null : filter);
      setOrders(res.items);
      setLoadError(null);
    } catch (err) {
      setLoadError(toDisplayError(err));
    } finally {
      setLoading(false);
    }
  }, [filter]);

  useEffect(() => {
    void loadDatasets();
  }, [loadDatasets]);

  useEffect(() => {
    void reloadOrders();
  }, [reloadOrders]);

  const activeDatasetId = datasets.find((d) => d.is_active)?.dataset_id ?? null;

  return {
    datasets,
    activeDatasetId,
    filter,
    setFilter,
    orders,
    loading,
    loadError,
    reloadOrders,
    reloadAll: async () => {
      await loadDatasets();
      await reloadOrders();
    },
  };
}

const CLASS_PAGE_SIZE = 500;

export function useClassOptions(datasetId: number | null) {
  const [classes, setClasses] = useState<ClassListItem[]>([]);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<DisplayError | null>(null);

  useEffect(() => {
    if (datasetId === null) {
      setClasses([]);
      return undefined;
    }
    let cancelled = false;
    setLoading(true);
    setError(null);
    getClasses(1, CLASS_PAGE_SIZE, datasetId)
      .then((res) => {
        if (!cancelled) setClasses(res.items);
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setClasses([]);
          setError(toDisplayError(err));
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [datasetId]);

  return { classes, loading, error };
}
