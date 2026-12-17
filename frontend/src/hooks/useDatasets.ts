import { useCallback, useEffect, useRef, useState } from "react";
import {
  activateDataset,
  DatasetItem,
  deleteDataset,
  listDatasets,
} from "../api/datasets";
import { DisplayError, toDisplayError } from "../components/ApiErrorAlert";

const POLL_INTERVAL_MS = 3000;

export function useDatasets(onChanged?: () => void) {
  const [datasets, setDatasets] = useState<DatasetItem[]>([]);
  const [loading, setLoading] = useState<boolean>(true);
  const [loadError, setLoadError] = useState<DisplayError | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [actionError, setActionError] = useState<DisplayError | null>(null);
  const onChangedRef = useRef(onChanged);
  onChangedRef.current = onChanged;

  const reload = useCallback(async (silent = false) => {
    if (!silent) {
      setLoading(true);
    }
    try {
      const res = await listDatasets();
      setDatasets(res.items);
      setLoadError(null);
    } catch (err) {
      if (!silent) {
        setLoadError(toDisplayError(err));
      }
    } finally {
      if (!silent) {
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    void reload(false);
  }, [reload]);

  const anyImporting = datasets.some((d) => d.status === "importing");
  const wasImporting = useRef(false);

  useEffect(() => {
    if (!anyImporting) {
      if (wasImporting.current) {
        wasImporting.current = false;
        onChangedRef.current?.();
      }
      return undefined;
    }
    wasImporting.current = true;
    const timer = window.setInterval(() => {
      void reload(true);
    }, POLL_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [anyImporting, reload]);

  const activate = useCallback(
    async (datasetId: number) => {
      setBusyId(datasetId);
      setActionError(null);
      try {
        await activateDataset(datasetId);
        await reload(true);
        onChangedRef.current?.();
      } catch (err) {
        setActionError(toDisplayError(err));
      } finally {
        setBusyId(null);
      }
    },
    [reload]
  );

  const remove = useCallback(
    async (datasetId: number): Promise<boolean> => {
      setBusyId(datasetId);
      setActionError(null);
      try {
        await deleteDataset(datasetId);
        await reload(true);
        onChangedRef.current?.();
        return true;
      } catch (err) {
        setActionError(toDisplayError(err));
        return false;
      } finally {
        setBusyId(null);
      }
    },
    [reload]
  );

  /** Insert a freshly started import so polling begins immediately. */
  const addStarted = useCallback((item: DatasetItem) => {
    setDatasets((prev) => [item, ...prev.filter((d) => d.dataset_id !== item.dataset_id)]);
  }, []);

  return {
    datasets,
    loading,
    loadError,
    busyId,
    actionError,
    anyImporting,
    reload,
    activate,
    remove,
    addStarted,
  };
}
