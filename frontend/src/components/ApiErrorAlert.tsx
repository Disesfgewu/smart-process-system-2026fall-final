import { ApiClientError } from "../api/client";
import { ZH_TW } from "../i18n/zh-TW";

export interface DisplayError {
  message: string;
  hint: string;
}

export function toDisplayError(err: unknown): DisplayError {
  if (err instanceof ApiClientError) {
    return { message: err.message, hint: err.hint };
  }
  return { message: ZH_TW.errors.networkMessage, hint: "" };
}

interface ApiErrorAlertProps {
  error: DisplayError | null;
  hintTitle?: string;
}

/** Inline error box; multi-line hints (e.g. per-row CSV errors) render as a list. */
export function ApiErrorAlert({ error, hintTitle }: ApiErrorAlertProps) {
  if (!error) {
    return null;
  }
  const hintLines = error.hint
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => line.length > 0);
  return (
    <div className="form-error" role="alert">
      <p className="form-error-message">{error.message}</p>
      {hintLines.length > 1 ? (
        <>
          {hintTitle ? <p className="form-error-hint">{hintTitle}</p> : null}
          <ul className="form-error-list">
            {hintLines.map((line, idx) => (
              <li key={idx}>{line}</li>
            ))}
          </ul>
        </>
      ) : hintLines.length === 1 ? (
        <p className="form-error-hint">{hintLines[0]}</p>
      ) : null}
    </div>
  );
}
