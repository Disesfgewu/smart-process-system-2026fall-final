import { EvalTaskType, ModelEvaluationResponse, ModelItem } from "../api/models";
import { ZH_TW } from "../i18n/zh-TW";

interface ModelEvalPanelProps {
  model: ModelItem | null;
  evalData: ModelEvaluationResponse | null;
  evalLoading: boolean;
  evalError: string | null;
  activatingId: number | null;
  onUseModel: (modelId: number) => void;
  onStartEval: (modelId: number) => void;
}

const TASK_ORDER: EvalTaskType[] = ["single", "multi", "write", "refuse", "recover"];

export function ModelEvalPanel({
  model,
  evalData,
  evalLoading,
  evalError,
  activatingId,
  onUseModel,
  onStartEval,
}: ModelEvalPanelProps) {
  const copy = ZH_TW.modelsPage;

  if (!model) {
    return (
      <section className="glass models-right-card" aria-live="polite" aria-label={copy.evalSectionAria}>
        <div className="models-dashed-notice">{copy.noModelSelected}</div>
      </section>
    );
  }

  const sourceLabel =
    model.provider === null
      ? copy.sourceLabelLocal
      : copy.sourceLabelCloud(copy.providerNames[model.provider]);
  const isActivating = activatingId === model.model_id;
  const isRunning = Boolean(evalData?.running);
  const metrics = evalData?.metrics ?? null;
  const resultMap = new Map(
    (evalData?.by_task_type ?? []).map((item) => [item.task_type, item])
  );

  const metricCards = [
    {
      name: copy.metrics.toolAccuracyName,
      note: copy.metrics.toolAccuracyNote,
      val: metrics ? copy.formatPercent(metrics.tool_accuracy) : copy.emptyDash,
    },
    {
      name: copy.metrics.completionName,
      note: copy.metrics.completionNote,
      val: metrics ? copy.formatPercent(metrics.completion_rate) : copy.emptyDash,
    },
    {
      name: copy.metrics.latencyName,
      note: copy.metrics.latencyNote,
      val: metrics ? copy.formatSeconds(metrics.avg_latency_ms) : copy.emptyDash,
    },
  ];

  return (
    <section
      className="glass models-right-card"
      aria-live="polite"
      aria-label={copy.evalSectionAria}
    >
      <div className="models-selected-head">
        <div className="models-selected-title-wrap">
          <div className="text-muted">{sourceLabel}</div>
          <h2 className="models-selected-name">{model.name}</h2>
        </div>

        <button
          type="button"
          className={model.is_active ? "models-btn-using" : "btn-primary"}
          disabled={model.is_active || isActivating}
          onClick={() => onUseModel(model.model_id)}
        >
          {model.is_active
            ? copy.usingModelBtn
            : isActivating
              ? copy.switchingModelBtn
              : copy.useModelBtn}
        </button>

        <button
          type="button"
          className="btn-secondary"
          disabled={isRunning}
          onClick={() => onStartEval(model.model_id)}
        >
          {isRunning ? copy.evaluatingBtn : copy.evaluateModelBtn}
        </button>
      </div>

      {evalError ? (
        <div role="alert" className="error-banner">
          <span className="text-secondary">{evalError}</span>
        </div>
      ) : null}

      {isRunning && evalData ? (
        <div className="models-warn-banner">
          <p className="models-warn-text">
            {copy.evalRunningBanner(evalData.completed_tasks, evalData.total_tasks)}
          </p>
          <progress
            className="models-progress"
            max={Math.max(1, evalData.total_tasks)}
            value={evalData.completed_tasks}
          />
        </div>
      ) : null}

      {!isRunning && evalData?.incomplete ? (
        <div className="models-warn-banner">
          <p className="models-warn-text">
            {copy.evalIncompleteNotice(evalData.completed_tasks, evalData.total_tasks)}
          </p>
        </div>
      ) : null}

      <div className="models-metrics-grid">
        {metricCards.map((card) => (
          <div key={card.name} className="models-metric-card">
            <div className="text-secondary">{card.name}</div>
            <div
              className={
                metrics
                  ? "models-metric-value"
                  : "models-metric-value models-metric-value-empty"
              }
            >
              {card.val}
            </div>
            <div className="text-muted">{card.note}</div>
          </div>
        ))}
      </div>

      {!evalLoading && !isRunning && !evalData?.evaluated && !evalData?.incomplete ? (
        <div className="models-dashed-notice">{copy.unevaluatedNotice}</div>
      ) : null}

      <div>
        <h3 className="models-list-title">{copy.taskKindsTitle}</h3>
        <div className="models-task-list">
          {TASK_ORDER.map((ttype) => {
            const info = copy.taskKinds[ttype];
            const res = resultMap.get(ttype);
            let valueText: string = copy.emptyDash;
            let valueClass = "models-task-val";
            if (res?.evaluated) {
              const passed = Boolean(res.tool_correct && res.completed);
              valueText = `${res.tool_correct_count}/${res.total} · ${res.completed_count}/${res.total}`;
              valueClass = passed
                ? "models-task-val models-task-val-ok"
                : "models-task-val models-task-val-fail";
            }
            return (
              <div key={ttype} className="models-task-row">
                <span>
                  <span className="models-task-name">{info.name}</span>
                  <span className="models-task-note">{info.note}</span>
                </span>
                <span className={valueClass}>{valueText}</span>
              </div>
            );
          })}
        </div>
      </div>
    </section>
  );
}
