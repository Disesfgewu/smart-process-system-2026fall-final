import { FormEvent, useEffect, useState } from "react";
import { DatasetItem } from "../api/datasets";
import { importOrdersCsv } from "../api/orders";
import { ZH_TW } from "../i18n/zh-TW";
import { ApiErrorAlert, DisplayError, toDisplayError } from "./ApiErrorAlert";

interface OrderCsvImportProps {
  datasets: DatasetItem[];
  defaultDatasetId: number | null;
  onImported: () => void;
}

const BYTE_ORDER_MARK = "﻿";

function downloadTemplate() {
  const copy = ZH_TW.ordersPage;
  const blob = new Blob([BYTE_ORDER_MARK + copy.csvTemplateBody], {
    type: "text/csv;charset=utf-8",
  });
  const url = window.URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = copy.csvTemplateName;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => window.URL.revokeObjectURL(url), 1000);
}

export function OrderCsvImport({ datasets, defaultDatasetId, onImported }: OrderCsvImportProps) {
  const copy = ZH_TW.ordersPage;
  const [datasetId, setDatasetId] = useState<number | null>(defaultDatasetId);
  const [file, setFile] = useState<File | null>(null);
  const [fileKey, setFileKey] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<DisplayError | null>(null);
  const [result, setResult] = useState<string | null>(null);

  useEffect(() => {
    if (datasetId === null && defaultDatasetId !== null) setDatasetId(defaultDatasetId);
  }, [datasetId, defaultDatasetId]);

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setResult(null);
    if (datasetId === null) {
      setError({ message: copy.needDataset, hint: "" });
      return;
    }
    if (!file) {
      setError({ message: copy.needCsvFile, hint: "" });
      return;
    }
    setError(null);
    setBusy(true);
    try {
      const res = await importOrdersCsv(datasetId, file);
      setResult(copy.csvResult(res.created, res.codes));
      setFile(null);
      setFileKey((k) => k + 1);
      onImported();
    } catch (err) {
      setError(toDisplayError(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="glass" aria-labelledby="order-csv-title">
      <h2 className="card-title" id="order-csv-title">{copy.csvTitle}</h2>
      <form className="form-stack" onSubmit={handleSubmit} noValidate>
        <div className="inner-panel form-explain">
          <p className="text-secondary">{copy.csvColumns}</p>
          <p className="text-muted csv-example-label">{copy.csvExampleLabel}</p>
          <pre className="csv-example">{copy.csvExample}</pre>
          <button type="button" className="inline-link-btn" onClick={downloadTemplate}>
            {copy.downloadTemplate}
          </button>
        </div>
        <label className="form-field">
          <span className="form-label">{copy.csvDataset}</span>
          <select
            className="form-input"
            value={datasetId === null ? "" : String(datasetId)}
            disabled={busy}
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
        <label className="form-field">
          <span className="form-label">{copy.csvFile}</span>
          <input
            key={fileKey}
            className="form-input form-file"
            type="file"
            accept=".csv,text/csv"
            disabled={busy}
            onChange={(e) => setFile(e.target.files?.[0] ?? null)}
          />
        </label>
        <ApiErrorAlert error={error} hintTitle={copy.errorHintTitle} />
        {result ? (
          <p className="form-notice" role="status">{result}</p>
        ) : null}
        <div className="sample-action-row">
          <button type="submit" className="btn-primary" disabled={busy}>
            {busy ? copy.csvImporting : copy.csvImport}
          </button>
        </div>
      </form>
    </section>
  );
}
