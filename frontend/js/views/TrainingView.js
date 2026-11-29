import { buildTable, byId, el, formatNum, setFeedback, svgEl } from "../dom.js";
import {
  BATCH_STATUS_LABELS,
  DECISION_LABELS,
  REFERENCE_POLICY_LABELS,
  STRATEGY_LABELS,
} from "./BatchView.js";
import { ANOMALY_LABELS } from "./DatasetBrowserView.js";
import { computeLineDiff } from "./ReviewCardView.js";

const TRAINING_STRATEGIES = Object.freeze(["patchcore+vlm", "vlm"]);

const STOP_LABELS = Object.freeze({
  rounds: "回合數用完",
  budget: "VLM 預算用完",
  patience: "連續無改善",
  perfect: "dev 已無錯例",
  cancelled: "已取消",
  error: "發生錯誤",
});

// Calibration set size of a category with more than 40 train/good images (CALIBRATION_SIZE).
const CALIBRATION_SET_SIZE = 20;

const PHASE_LABELS = Object.freeze({
  patchcore: "PatchCore 評分",
  calibration: "候選校正",
  dev: "dev 評分",
  holdout: "holdout 驗證",
});

const CHART = Object.freeze({ width: 640, height: 220, left: 40, right: 12, top: 12, bottom: 28 });

function pct(val) {
  return val === null || val === undefined ? "-" : (Number(val) * 100).toFixed(1) + "%";
}

/** A rate in [0, 1] from a percent input (blank: no cap). */
function rateOrNull(input) {
  const raw = String(input.value || "").trim();
  if (!raw) return null;
  const val = Number(raw);
  return Number.isFinite(val) ? Math.min(Math.max(val / 100, 0), 1) : null;
}

function intValue(input, fallback) {
  const val = Number(String(input.value || "").trim());
  return Number.isInteger(val) ? val : fallback;
}

function option(value, text) {
  const opt = document.createElement("option");
  opt.value = value;
  opt.textContent = text;
  return opt;
}

/** Higher is better: balanced accuracy, then fewer good false alarms (mirrors reward_key). */
function rewardKey(candidate) {
  const m = candidate && candidate.metrics;
  if (!m || m.balanced_accuracy === null || m.balanced_accuracy === undefined) return [-1, -1];
  const fa = m.good_false_alarm_rate;
  return [m.balanced_accuracy, -(fa === null || fa === undefined ? 1 : fa)];
}

// Mirrors prompt_training.NO_ELIGIBLE_BEST (the live view has no report reason yet).
const NO_ELIGIBLE_BEST = "無符合上限的候選";

/**
 * Mirrors prompt_training.beats: an eligible scored candidate becomes the best when there is
 * none yet (b null) or its reward key is higher; one over the false-alarm cap never does.
 */
function better(a, b) {
  if (a.excluded_reason || !a.metrics) return false;
  if (!b) return true;
  const ka = rewardKey(a);
  const kb = rewardKey(b);
  return ka[0] > kb[0] || (ka[0] === kb[0] && ka[1] > kb[1]);
}

/**
 * Prompt training tab: spec form, start/cancel, SVG reward curve, candidate table with a
 * line diff against the initial checklist, holdout before/after card, promote-to-review,
 * and history. Every network call goes through the callbacks; text is set via textContent.
 */
export class TrainingView {
  constructor(store, { onStart, onCancel, onPromote, onSelectTraining, onRefreshHistory } = {}) {
    this.store = store;
    this.onStart = onStart;
    this.onCancel = onCancel;
    this.onPromote = onPromote;
    this.onSelectTraining = onSelectTraining;
    this.onRefreshHistory = onRefreshHistory;
    this.els = {
      form: byId("training-form"),
      dataset: byId("training-dataset"),
      category: byId("training-category"),
      skill: byId("training-skill"),
      strategy: byId("training-strategy"),
      referencePolicy: byId("training-reference-policy"),
      decision: byId("training-decision"),
      maxFalseAlarm: byId("training-max-false-alarm"),
      devSize: byId("training-dev-size"),
      rounds: byId("training-rounds"),
      candidates: byId("training-candidates"),
      patience: byId("training-patience"),
      maxVlm: byId("training-max-vlm"),
      holdoutSize: byId("training-holdout-size"),
      seed: byId("training-seed"),
      budgetNote: byId("training-budget-note"),
      startBtn: byId("training-start-btn"),
      cancelBtn: byId("training-cancel-btn"),
      feedback: byId("training-feedback"),
      progress: byId("training-progress"),
      progressLabel: byId("training-progress-label"),
      chart: byId("training-chart"),
      reportTitle: byId("training-report-title"),
      promoteBtn: byId("training-promote-btn"),
      holdout: byId("training-holdout"),
      table: byId("training-candidates-table"),
      detailTitle: byId("training-detail-title"),
      detail: byId("training-detail"),
      history: byId("training-history"),
      historyRefresh: byId("training-history-refresh"),
    };
    this.els.strategy.replaceChildren(
      ...TRAINING_STRATEGIES.map((s) => option(s, STRATEGY_LABELS[s] || s))
    );
    this.els.referencePolicy.replaceChildren(
      ...Object.entries(REFERENCE_POLICY_LABELS).map(([v, t]) => option(v, t))
    );
    this.els.decision.replaceChildren(
      ...Object.entries(DECISION_LABELS).map(([v, t]) => option(v, t))
    );
    this._bindEvents();
    this.store.subscribe(() => this.renderDatasetOptions(), "datasets");
    this.store.subscribe(() => this.renderSkillOptions(), "skills");
    this.store.subscribe(() => this.render(), ["trainingLive", "trainingReport"]);
    this.store.subscribe(() => this.renderHistory(), "trainingHistory");
    this.renderBudget();
    this.render();
  }

  _bindEvents() {
    this.els.form.addEventListener("submit", (evt) => {
      evt.preventDefault();
      this._start();
    });
    this.els.form.addEventListener("input", () => this.renderBudget());
    this.els.dataset.addEventListener("change", () => this.renderCategoryOptions());
    this.els.cancelBtn.addEventListener("click", () => this._cancel());
    this.els.promoteBtn.addEventListener("click", () => this._promote());
    this.els.historyRefresh.addEventListener("click", () => {
      if (this.onRefreshHistory) this.onRefreshHistory();
    });
  }

  setFeedback(text, tone = "") {
    setFeedback(this.els.feedback, text, tone);
  }

  buildSpec() {
    return {
      dataset: this.els.dataset.value || "mvtec-loco",
      category: this.els.category.value,
      skill: this.els.skill.value,
      strategy: this.els.strategy.value,
      dev_size: intValue(this.els.devSize, 16),
      rounds: intValue(this.els.rounds, 3),
      candidates_per_round: intValue(this.els.candidates, 3),
      patience: intValue(this.els.patience, 2),
      max_vlm_calls: intValue(this.els.maxVlm, 240),
      holdout_size: intValue(this.els.holdoutSize, 40),
      sample_seed: intValue(this.els.seed, 42),
      reference_policy: this.els.referencePolicy.value || "fixed",
      decision: this.els.decision.value || "raw",
      max_false_alarm_rate: rateOrNull(this.els.maxFalseAlarm),
    };
  }

  renderBudget() {
    const s = this.buildSpec();
    const scored = 1 + s.rounds * s.candidates_per_round;
    const dev = s.dev_size * scored;
    const calibration = s.decision === "calibrated" ? CALIBRATION_SET_SIZE * scored : 0;
    const holdout = 2 * s.holdout_size;
    const trainingCap = s.max_vlm_calls - holdout;
    this.els.budgetNote.textContent =
      "最多 dev " +
      dev +
      (calibration ? " ＋ 候選校正 " + calibration : "") +
      " ＋ holdout " +
      holdout +
      " 次；訓練可用 " +
      trainingCap +
      " 次";
  }

  async _start() {
    if (!this.onStart) return;
    this.els.startBtn.disabled = true;
    setFeedback(this.els.feedback, "送出中…");
    try {
      const trainingId = await this.onStart(this.buildSpec());
      setFeedback(this.els.feedback, "已開始訓練 " + trainingId, "ok");
    } catch (err) {
      setFeedback(this.els.feedback, "無法開始：" + err.message, "err");
    } finally {
      this.render();
    }
  }

  async _cancel() {
    const trainingId = this.store.trainingLive.trainingId;
    if (!trainingId || !this.onCancel) return;
    this.els.cancelBtn.disabled = true;
    try {
      await this.onCancel(trainingId);
      setFeedback(this.els.feedback, "已送出取消", "ok");
    } catch (err) {
      setFeedback(this.els.feedback, "取消失敗：" + err.message, "err");
      this.els.cancelBtn.disabled = false;
    }
  }

  async _promote() {
    const report = this.store.trainingReport;
    if (!report || !this.onPromote) return;
    this.els.promoteBtn.disabled = true;
    try {
      await this.onPromote(report);
      setFeedback(this.els.feedback, "已送出審核，請在「檢驗」分頁核准或拒絕", "ok");
    } catch (err) {
      setFeedback(this.els.feedback, "送審核失敗：" + err.message, "err");
      this.els.promoteBtn.disabled = false;
    }
  }

  renderDatasetOptions() {
    const current = this.els.dataset.value;
    this.els.dataset.replaceChildren(
      ...this.store.datasets.map((d) => option(d.name, d.name + "（" + d.total + "）"))
    );
    if (this.store.datasets.some((d) => d.name === current)) this.els.dataset.value = current;
    this.renderCategoryOptions();
  }

  renderCategoryOptions() {
    const current = this.els.category.value;
    const summary = this.store.datasets.find((d) => d.name === this.els.dataset.value);
    const categories = summary ? summary.categories : [];
    this.els.category.replaceChildren(...categories.map((c) => option(c, c)));
    if (categories.includes(current)) this.els.category.value = current;
  }

  renderSkillOptions() {
    const current = this.els.skill.value;
    const visual = this.store.skills.filter((s) => s.spec && s.spec.exemplar_id);
    const options = visual.map((s) => option(s.spec.name, s.spec.name + " v" + s.spec.version));
    if (!options.length) options.push(option("", "（沒有含範本的視覺技能）"));
    this.els.skill.replaceChildren(...options);
    if (visual.some((s) => s.spec.name === current)) this.els.skill.value = current;
  }

  /** The training on display: the loaded report, else the live event stream. */
  _model() {
    const report = this.store.trainingReport;
    if (report) {
      return {
        trainingId: report.training_id,
        status: report.status,
        initial: report.initial,
        candidates: report.candidates || [],
        best: report.best,
        noBestReason: report.no_best_reason || null,
        holdoutInitial: report.holdout_initial,
        holdoutBest: report.holdout_best,
        stopReason: report.stop_reason,
        vlmCalls: report.vlm_calls,
        error: report.error,
        report,
      };
    }
    const live = this.store.trainingLive;
    const all = live.candidates;
    const initial = all.find((c) => c.round === 0) || null;
    const candidates = all.filter((c) => c.round > 0);
    let best = initial && better(initial, null) ? initial : null;
    for (const c of candidates) if (better(c, best)) best = c;
    return {
      trainingId: live.trainingId,
      status: live.status,
      initial,
      candidates,
      best,
      noBestReason: initial && !best ? NO_ELIGIBLE_BEST : null,
      holdoutInitial: null,
      holdoutBest: null,
      stopReason: null,
      vlmCalls: null,
      error: null,
      report: null,
    };
  }

  render() {
    const live = this.store.trainingLive;
    const running = live.status === "running";
    this.els.startBtn.disabled = running;
    this.els.cancelBtn.disabled = !running;
    this.els.progress.max = Math.max(live.total, 1);
    this.els.progress.value = live.done;
    const phase = live.phase ? "（" + (PHASE_LABELS[live.phase] || live.phase) + "）" : "";
    this.els.progressLabel.textContent = live.trainingId
      ? live.trainingId +
        " · " +
        (BATCH_STATUS_LABELS[live.status] || live.status || "-") +
        " · " +
        live.done +
        " / " +
        live.total +
        phase
      : "尚未執行訓練";

    const model = this._model();
    const report = model.report;
    this.els.promoteBtn.disabled = !(
      report &&
      report.status === "completed" &&
      report.best &&
      report.initial &&
      report.best.candidate_id !== report.initial.candidate_id
    );
    this.els.reportTitle.textContent = model.trainingId
      ? "候選清單 · " +
        model.trainingId +
        " · " +
        (BATCH_STATUS_LABELS[model.status] || model.status || "-") +
        (model.stopReason ? " · 停止：" + (STOP_LABELS[model.stopReason] || model.stopReason) : "") +
        (model.vlmCalls !== null && model.vlmCalls !== undefined
          ? " · VLM " + model.vlmCalls + " 次"
          : "") +
        (model.noBestReason ? " · " + model.noBestReason : "")
      : "候選清單";
    this.renderChart(model);
    this.renderHoldout(model);
    this.renderCandidates(model);
    this.renderDetail(model);
  }

  _allCandidates(model) {
    return model.initial ? [model.initial, ...model.candidates] : [...model.candidates];
  }

  renderChart(model) {
    const all = this._allCandidates(model);
    if (!all.length) {
      this.els.chart.replaceChildren(el("div", "empty-note", "開始訓練後顯示每個候選的 dev 獎勵"));
      return;
    }
    const { width, height, left, right, top, bottom } = CHART;
    const plotW = width - left - right;
    const plotH = height - top - bottom;
    const x = (i) => left + (all.length === 1 ? plotW / 2 : (i * plotW) / (all.length - 1));
    const y = (v) => top + (1 - v) * plotH;
    const svg = svgEl("svg", {
      viewBox: "0 0 " + width + " " + height,
      role: "img",
      "aria-label": "dev 獎勵（平衡準確率）曲線",
    });
    for (const v of [0, 0.25, 0.5, 0.75, 1]) {
      svg.appendChild(svgEl("line", { class: "grid", x1: left, x2: width - right, y1: y(v), y2: y(v) }));
      svg.appendChild(
        svgEl("text", { class: "tick", x: left - 6, y: y(v) + 3, "text-anchor": "end" }, v.toFixed(2))
      );
    }
    svg.appendChild(svgEl("line", { class: "axis", x1: left, x2: left, y1: top, y2: top + plotH }));
    svg.appendChild(
      svgEl("line", { class: "axis", x1: left, x2: width - right, y1: top + plotH, y2: top + plotH })
    );

    let bestSoFar = null;
    const stepPoints = [];
    all.forEach((c, i) => {
      if (better(c, bestSoFar)) bestSoFar = c;
      if (bestSoFar && bestSoFar.reward !== null && bestSoFar.reward !== undefined) {
        stepPoints.push(x(i) + "," + y(bestSoFar.reward));
      }
      svg.appendChild(
        svgEl("text", { class: "tick", x: x(i), y: height - 8, "text-anchor": "middle" }, "r" + c.round)
      );
    });
    if (stepPoints.length > 1) {
      svg.appendChild(svgEl("polyline", { class: "best-line", points: stepPoints.join(" ") }));
    }
    const bestId = model.best ? model.best.candidate_id : null;
    const selectedId = this.store.trainingSelectedCandidateId;
    all.forEach((c, i) => {
      let mark;
      if (c.reward === null || c.reward === undefined) {
        const cx = x(i);
        const cy = top + plotH - 6;
        mark = svgEl("path", {
          class: "rejected",
          d: "M" + (cx - 4) + " " + (cy - 4) + "L" + (cx + 4) + " " + (cy + 4) +
            "M" + (cx + 4) + " " + (cy - 4) + "L" + (cx - 4) + " " + (cy + 4),
        });
      } else {
        const cls =
          "point" +
          (c.candidate_id === bestId ? " is-best" : "") +
          (c.candidate_id === selectedId ? " is-selected" : "");
        mark = svgEl("circle", { class: cls, cx: x(i), cy: y(c.reward), r: 5 });
      }
      mark.appendChild(
        svgEl(
          "title",
          null,
          "#" + c.candidate_id + " 回合 " + c.round + "：" +
            (c.rejected_reason ? "被拒（" + c.rejected_reason + "）" : "獎勵 " + formatNum(c.reward, 3))
        )
      );
      mark.addEventListener("click", () => this.store.selectTrainingCandidate(c.candidate_id));
      svg.appendChild(mark);
    });
    this.els.chart.replaceChildren(svg);
  }

  renderHoldout(model) {
    const hi = model.holdoutInitial;
    const hb = model.holdoutBest;
    if (!hi) {
      const note =
        model.status === "running"
          ? "holdout 只在訓練結束後各評一次（初始與最佳）"
          : model.trainingId
            ? "沒有 holdout 結果（訓練未完成）"
            : "";
      this.els.holdout.replaceChildren(...(note ? [el("div", "empty-note", note)] : []));
      return;
    }
    // Without a best within the cap only the initial checklist (the baseline) was checked.
    const columns = hb ? [hi, hb] : [hi];
    const kinds = Array.from(
      new Set(columns.flatMap((m) => Object.keys(m.recall_by_kind || {})))
    ).sort();
    const metricRows = [
      ["平衡準確率", (m) => m.balanced_accuracy],
      ["準確率", (m) => m.accuracy],
      ...kinds.map((k) => [(ANOMALY_LABELS[k] || k) + "召回", (m) => (m.recall_by_kind || {})[k]]),
      ["良品誤報率", (m) => m.good_false_alarm_rate],
    ];
    const rows = metricRows.map(([label, pick]) => {
      const tr = el("tr");
      tr.appendChild(el("th", "", label));
      for (const m of columns) tr.appendChild(el("td", "mono", pct(pick(m))));
      return tr;
    });
    const card = el("div", "training-holdout-card");
    card.appendChild(
      el(
        "div",
        "panel-meta",
        "holdout 前後對照（" + hi.n_total + " 張，訓練中從未讀取；不用來挑選候選）"
      )
    );
    if (!hb) {
      card.appendChild(
        el(
          "div",
          "empty-note",
          (model.noBestReason || NO_ELIGIBLE_BEST) + "：只以初始清單作為 holdout 基準，沒有最佳清單可對照"
        )
      );
    }
    card.appendChild(buildTable(hb ? ["指標", "初始清單", "最佳清單"] : ["指標", "初始清單"], rows));
    this.els.holdout.replaceChildren(card);
  }

  renderCandidates(model) {
    const all = this._allCandidates(model);
    if (!all.length) {
      this.els.table.replaceChildren(el("div", "empty-note", "尚無候選"));
      return;
    }
    const kinds = Array.from(
      new Set(all.flatMap((c) => (c.metrics ? Object.keys(c.metrics.recall_by_kind || {}) : [])))
    ).sort();
    const bestId = model.best ? model.best.candidate_id : null;
    const selectedId = this.store.trainingSelectedCandidateId;
    const rows = all.map((c) => {
      const cls = [
        "batch-history-row",
        c.candidate_id === bestId ? "training-row-best" : "",
        c.rejected_reason || c.excluded_reason ? "training-row-rejected" : "",
        c.candidate_id === selectedId ? "training-row-selected" : "",
      ].join(" ");
      const tr = el("tr", cls.trim());
      tr.tabIndex = 0;
      tr.appendChild(el("td", "mono", c.round === 0 ? "初始" : String(c.round)));
      tr.appendChild(el("td", "mono", "#" + c.candidate_id + (c.candidate_id === bestId ? " ★" : "")));
      tr.appendChild(el("td", "mono", c.reward === null || c.reward === undefined ? "-" : pct(c.reward)));
      for (const k of kinds) {
        tr.appendChild(el("td", "mono", c.metrics ? pct((c.metrics.recall_by_kind || {})[k]) : "-"));
      }
      tr.appendChild(el("td", "mono", c.metrics ? pct(c.metrics.good_false_alarm_rate) : "-"));
      tr.appendChild(
        el(
          "td",
          "mono",
          c.decision_threshold === null || c.decision_threshold === undefined
            ? "-"
            : formatNum(c.decision_threshold, 4)
        )
      );
      tr.appendChild(el("td", "", c.rejected_reason || c.excluded_reason || "-"));
      const open = () => this.store.selectTrainingCandidate(c.candidate_id);
      tr.addEventListener("click", open);
      tr.addEventListener("keydown", (evt) => {
        if (evt.key === "Enter") open();
      });
      return tr;
    });
    this.els.table.replaceChildren(
      buildTable(
        [
          "回合",
          "候選",
          "獎勵（平衡準確率）",
          ...kinds.map((k) => (ANOMALY_LABELS[k] || k) + "召回"),
          "良品誤報率",
          "校正門檻",
          "被拒／排除原因",
        ],
        rows
      )
    );
  }

  renderDetail(model) {
    const all = this._allCandidates(model);
    const selectedId = this.store.trainingSelectedCandidateId;
    const chosen =
      all.find((c) => c.candidate_id === selectedId) || model.best || null;
    if (!chosen || !model.initial) {
      this.els.detailTitle.textContent = "清單全文與相對初始清單的差異";
      this.els.detail.replaceChildren(el("div", "diff-line diff-ctx", "點選候選以檢視全文"));
      return;
    }
    this.els.detailTitle.textContent =
      "候選 #" +
      chosen.candidate_id +
      (chosen.candidate_id === model.initial.candidate_id ? "（初始清單）" : "") +
      " · 全文與相對初始清單的逐行差異";
    const ops = computeLineDiff(model.initial.checklist || "", chosen.checklist || "");
    const nodes = ops.map((op) => {
      if (op.type === "add") return el("div", "diff-line diff-add", "+ " + op.text);
      if (op.type === "del") return el("div", "diff-line diff-del", "- " + op.text);
      return el("div", "diff-line diff-ctx", "  " + op.text);
    });
    this.els.detail.replaceChildren(...nodes);
  }

  renderHistory() {
    const rows = this.store.trainingHistory.map((row) => {
      const tr = el("tr", "batch-history-row");
      tr.tabIndex = 0;
      tr.appendChild(el("td", "mono", row.training_id));
      tr.appendChild(el("td", "", BATCH_STATUS_LABELS[row.status] || row.status));
      tr.appendChild(el("td", "", row.skill));
      tr.appendChild(el("td", "", row.category));
      const bestText = row.no_best_reason ? NO_ELIGIBLE_BEST : pct(row.best_reward);
      tr.appendChild(el("td", "mono", pct(row.initial_reward) + " → " + bestText));
      tr.appendChild(
        el("td", "mono", pct(row.holdout_initial_reward) + " → " + pct(row.holdout_best_reward))
      );
      tr.appendChild(el("td", "mono", String(row.vlm_calls)));
      const open = () => {
        if (this.onSelectTraining) this.onSelectTraining(row.training_id);
      };
      tr.addEventListener("click", open);
      tr.addEventListener("keydown", (evt) => {
        if (evt.key === "Enter") open();
      });
      return tr;
    });
    if (!rows.length) {
      this.els.history.replaceChildren(el("div", "empty-note", "尚無訓練紀錄"));
      return;
    }
    this.els.history.replaceChildren(
      buildTable(["訓練", "狀態", "技能", "類別", "dev 獎勵", "holdout", "VLM 次數"], rows)
    );
  }
}
