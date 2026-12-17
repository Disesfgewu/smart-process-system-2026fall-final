import { FormEvent, useState } from "react";
import { DatasetItem, importDatasetFolder, importDatasetZip } from "../api/datasets";
import { ZH_TW } from "../i18n/zh-TW";
import { ApiErrorAlert, DisplayError, toDisplayError } from "./ApiErrorAlert";

type ImportTab = "zip" | "folder";

interface DatasetImportPanelProps {
  onStarted: (item: DatasetItem) => void;
}

export function DatasetImportPanel({ onStarted }: DatasetImportPanelProps) {
  const copy = ZH_TW.datasetsPage;
  const [tab, setTab] = useState<ImportTab>("zip");
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [folder, setFolder] = useState("");
  const [progress, setProgress] = useState<number | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<DisplayError | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [fileKey, setFileKey] = useState(0);

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setNotice(null);
    const trimmedName = name.trim();
    const validation = !trimmedName
      ? copy.needName
      : tab === "zip" && !file
        ? copy.needFile
        : tab === "folder" && !folder.trim()
          ? copy.needFolder
          : null;
    if (validation) {
      setError({ message: validation, hint: "" });
      return;
    }
    setError(null);
    setSubmitting(true);
    try {
      const desc = description.trim() || undefined;
      const item =
        tab === "zip" && file
          ? await importDatasetZip({ name: trimmedName, description: desc, file }, setProgress)
          : await importDatasetFolder({
              name: trimmedName,
              description: desc,
              folder: folder.trim(),
            });
      onStarted(item);
      setNotice(copy.importStarted(item.name));
      setName("");
      setDescription("");
      setFile(null);
      setFolder("");
      setFileKey((k) => k + 1);
    } catch (err) {
      setError(toDisplayError(err));
    } finally {
      setSubmitting(false);
      setProgress(null);
    }
  };

  const switchTab = (next: ImportTab) => {
    setTab(next);
    setError(null);
    setNotice(null);
  };

  const submitLabel =
    tab === "zip"
      ? submitting
        ? copy.uploading(progress ?? 0)
        : copy.upload
      : submitting
        ? copy.starting
        : copy.startFolder;

  return (
    <section className="glass" aria-labelledby="dataset-import-title">
      <h2 className="card-title" id="dataset-import-title">{copy.importTitle}</h2>
      <div className="range-group form-tabs" role="tablist" aria-label={copy.importTabsAria}>
        {(["zip", "folder"] as ImportTab[]).map((key) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={tab === key}
            className={tab === key ? "range-btn range-btn-active" : "range-btn"}
            disabled={submitting}
            onClick={() => switchTab(key)}
          >
            {copy.tabs[key]}
          </button>
        ))}
      </div>

      <form className="form-stack" onSubmit={handleSubmit} noValidate>
        <p className="inner-panel text-secondary form-explain">
          {tab === "zip" ? copy.zipLayout : copy.folderLayout}
        </p>
        <label className="form-field">
          <span className="form-label">{copy.fields.name}</span>
          <input
            className="form-input"
            value={name}
            placeholder={copy.placeholders.name}
            onChange={(e) => setName(e.target.value)}
            disabled={submitting}
            required
          />
        </label>
        <label className="form-field">
          <span className="form-label">{copy.fields.description}</span>
          <input
            className="form-input"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            disabled={submitting}
          />
        </label>
        {tab === "zip" ? (
          <label className="form-field">
            <span className="form-label">{copy.fields.file}</span>
            <input
              key={fileKey}
              className="form-input form-file"
              type="file"
              accept=".zip,application/zip"
              onChange={(e) => setFile(e.target.files?.[0] ?? null)}
              disabled={submitting}
            />
          </label>
        ) : (
          <label className="form-field">
            <span className="form-label">{copy.fields.folder}</span>
            <input
              className="form-input mono"
              value={folder}
              placeholder={copy.placeholders.folder}
              onChange={(e) => setFolder(e.target.value)}
              disabled={submitting}
            />
          </label>
        )}
        {tab === "zip" && progress !== null ? (
          <progress
            className="metric-bar upload-progress"
            max={100}
            value={progress}
            aria-label={copy.progressLabel}
          />
        ) : null}
        <ApiErrorAlert error={error} />
        {notice ? (
          <p className="form-notice" role="status">{notice}</p>
        ) : null}
        <div className="sample-action-row">
          <button type="submit" className="btn-primary" disabled={submitting}>
            {submitLabel}
          </button>
        </div>
      </form>
    </section>
  );
}
