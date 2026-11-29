import { buildTable, byId, el, formatNum, setFeedback } from "../dom.js";
import { ANOMALY_LABELS, SAMPLE_LABELS, SPLIT_LABELS } from "./DatasetBrowserView.js";

export const STRATEGY_LABELS = Object.freeze({
  patchcore: "PatchCore",
  vlm: "VLM＋檢核清單",
  "patchcore+vlm": "PatchCore＋VLM 複判",
  winclip: "WinCLIP（零樣本）",
});

export const BATCH_STATUS_LABELS = Object.freeze({
  running: "執行中",
  completed: "完成",
  cancelled: "已取消",
  failed: "失敗",
});

const ITEM_STATUS_LABELS = Object.freeze({
  scored: "已評分",
  unparsed: "無法解析",
  unscored: "未評分",
  error: "錯誤",
});

const HIT_BY_LABELS = Object.freeze({ locate: "定位命中", vlm: "VLM 複判命中" });

export const REFERENCE_POLICY_LABELS = Object.freeze({
  fixed: "固定（參考池第一張）",
  nearest: "最近鄰（DINOv2 向量）",
});

export const DECISION_LABELS = Object.freeze({
  raw: "原始判定（VLM 信心門檻／固定門檻）",
  calibrated: "校正門檻（校正集良品最高分）",
});

const VLM_STRATEGIES = new Set(["vlm", "patchcore+vlm"]);

function badgeForStatus(status) {
  if (status === "completed") return "badge badge-teal";
  if (status === "failed") return "badge badge-danger";
  if (status === "running") return "badge badge-primary";
  return "badge badge-warn";
}

function pct(val) {
  return val === null || val === undefined ? "-" : (Number(val) * 100).toFixed(1) + "%";
}

/** Rate with its 95% bootstrap interval, e.g. "82.0%（95% 區間 70.1–91.3%）". */
export function pctWithInterval(val, interval) {
  if (!interval) return pct(val);
  const low = (Number(interval.low) * 100).toFixed(1);
  const high = (Number(interval.high) * 100).toFixed(1);
  return pct(val) + "（95% 區間 " + low + "–" + high + "%）";
}

/** PatchCore or WinCLIP score of an item (a VLM-only item has none). */
function localScore(item) {
  if (item.patchcore_score !== null && item.patchcore_score !== undefined) {
    return item.patchcore_score;
  }
  if (item.vlm_called) return null;
  return item.anomaly_score ?? null;
}

function scorerText(scope) {
  if (scope.scorer && scope.scorer !== "vlm") return scope.scorer;
  const model = scope.model;
  return model ? model.provider + " · " + model.model_name + " · " + model.effort : "-";
}

function predictionText(item) {
  if (item.status !== "scored") return ITEM_STATUS_LABELS[item.status] || item.status;
  return item.predicted_defect ? "瑕疵" : "良品";
}

function isWrong(item) {
  if (item.status === "unparsed" || item.status === "error") return true;
  return item.status === "scored" && item.predicted_defect !== (item.label === "defect");
}

function checkboxGroup(container, name, options, checkedValues) {
  const nodes = options.map(([val, text]) => {
    const label = el("label", "batch-check");
    const input = document.createElement("input");
    input.type = "checkbox";
    input.name = name;
    input.value = val;
    input.checked = checkedValues.includes(val);
    label.appendChild(input);
    label.appendChild(el("span", "", text));
    return label;
  });
  container.replaceChildren(...nodes);
}

function checkedValues(container) {
  return Array.from(container.querySelectorAll("input[type=checkbox]:checked")).map(
    (input) => input.value
  );
}

function fillSelect(select, labels) {
  const options = Object.entries(labels).map(([val, text]) => {
    const opt = document.createElement("option");
    opt.value = val;
    opt.textContent = text;
    return opt;
  });
  select.replaceChildren(...options);
}

function shortId(id) {
  return id ? String(id).slice(0, 8) : "-";
}

function intOrNull(input) {
  const raw = String(input.value || "").trim();
  if (!raw) return null;
  const val = Number(raw);
  return Number.isInteger(val) ? val : null;
}

/**
 * Batch test tab: spec form, start/cancel, live progress, metric cards, confusion matrix,
 * mis-classified samples, and history. All network access goes through the callbacks.
 */
export class BatchView {
  constructor(
    store,
    {
      imageUrl,
      onStart,
      onCancel,
      onSelectBatch,
      onRefreshHistory,
      onStartCalibration,
      onRefreshCalibrations,
    } = {}
  ) {
    this.store = store;
    this.imageUrl = imageUrl;
    this.onStart = onStart;
    this.onCancel = onCancel;
    this.onSelectBatch = onSelectBatch;
    this.onRefreshHistory = onRefreshHistory;
    this.onStartCalibration = onStartCalibration;
    this.onRefreshCalibrations = onRefreshCalibrations;
    this.els = {
      form: byId("batch-form"),
      dataset: byId("batch-dataset"),
      categories: byId("batch-categories"),
      splits: byId("batch-splits"),
      labels: byId("batch-labels"),
      kinds: byId("batch-kinds"),
      limit: byId("batch-limit"),
      seed: byId("batch-seed"),
      strategy: byId("batch-strategy"),
      sourceSkill: byId("batch-source-skill"),
      sourceText: byId("batch-source-text"),
      sourceGeneric: byId("batch-source-generic"),
      skill: byId("batch-skill"),
      checklist: byId("batch-checklist"),
      maxVlm: byId("batch-max-vlm"),
      concurrency: byId("batch-concurrency"),
      referencePolicy: byId("batch-reference-policy"),
      decision: byId("batch-decision"),
      calibrationCategory: byId("batch-calibration-category"),
      calibrateBtn: byId("batch-calibrate-btn"),
      calibrationsRefresh: byId("batch-calibrations-refresh"),
      calibrationFeedback: byId("batch-calibration-feedback"),
      calibrations: byId("batch-calibrations"),
      checklistFields: byId("batch-checklist-fields"),
      startBtn: byId("batch-start-btn"),
      cancelBtn: byId("batch-cancel-btn"),
      feedback: byId("batch-feedback"),
      progress: byId("batch-progress"),
      progressLabel: byId("batch-progress-label"),
      live: byId("batch-live"),
      reportTitle: byId("batch-report-title"),
      metrics: byId("batch-metrics"),
      confusion: byId("batch-confusion"),
      errors: byId("batch-errors"),
      history: byId("batch-history"),
      historyRefresh: byId("batch-history-refresh"),
    };
    this._renderStaticOptions();
    this._bindEvents();
    this.store.subscribe(() => this.renderDatasetOptions(), "datasets");
    this.store.subscribe(() => this.renderSkillOptions(), "skills");
    this.store.subscribe(() => this.renderLive(), "batchLive");
    this.store.subscribe(() => this.renderReport(), "batchReport");
    this.store.subscribe(() => this.renderHistory(), "batchHistory");
    this.store.subscribe(() => this.renderCalibrations(), "calibrations");
    this.store.subscribe(() => this.renderCalibrationLive(), "calibrationLive");
    this.renderCalibrations();
    this.renderLive();
    this.renderReport();
  }

  _renderStaticOptions() {
    checkboxGroup(this.els.splits, "splits", Object.entries(SPLIT_LABELS), ["dev"]);
    checkboxGroup(this.els.labels, "labels", Object.entries(SAMPLE_LABELS), []);
    checkboxGroup(this.els.kinds, "anomaly_kinds", Object.entries(ANOMALY_LABELS), []);
    const options = Object.entries(STRATEGY_LABELS).map(([val, text]) => {
      const opt = document.createElement("option");
      opt.value = val;
      opt.textContent = text;
      return opt;
    });
    this.els.strategy.replaceChildren(...options);
    fillSelect(this.els.referencePolicy, REFERENCE_POLICY_LABELS);
    fillSelect(this.els.decision, DECISION_LABELS);
    this._syncChecklistFields();
  }

  _bindEvents() {
    this.els.form.addEventListener("submit", (evt) => {
      evt.preventDefault();
      this._start();
    });
    this.els.dataset.addEventListener("change", () => this.renderCategoryOptions());
    this.els.strategy.addEventListener("change", () => this._syncChecklistFields());
    this.els.sourceSkill.addEventListener("change", () => this._syncChecklistFields());
    this.els.sourceText.addEventListener("change", () => this._syncChecklistFields());
    this.els.sourceGeneric.addEventListener("change", () => this._syncChecklistFields());
    this.els.cancelBtn.addEventListener("click", () => this._cancel());
    this.els.historyRefresh.addEventListener("click", () => {
      if (this.onRefreshHistory) this.onRefreshHistory();
    });
    this.els.calibrateBtn.addEventListener("click", () => this._startCalibration());
    this.els.calibrationsRefresh.addEventListener("click", () => {
      if (this.onRefreshCalibrations) this.onRefreshCalibrations();
    });
  }

  _syncChecklistFields() {
    const needsChecklist = VLM_STRATEGIES.has(this.els.strategy.value);
    this.els.checklistFields.hidden = !needsChecklist;
    const useText = this.els.sourceText.checked;
    const useSkill = this.els.sourceSkill.checked;
    this.els.skill.disabled = !needsChecklist || !useSkill;
    this.els.checklist.disabled = !needsChecklist || !useText;
    this.els.maxVlm.disabled = !needsChecklist;
    this.els.concurrency.disabled = !needsChecklist;
    this.els.referencePolicy.disabled = !needsChecklist;
  }

  _checklistSource() {
    if (this.els.sourceText.checked) return { checklist_text: this.els.checklist.value };
    if (this.els.sourceGeneric.checked) return { checklist_generic: true };
    return { checklist_skill: this.els.skill.value || null };
  }

  buildSpec() {
    const spec = {
      dataset: this.els.dataset.value || "mvtec-loco",
      categories: checkedValues(this.els.categories),
      splits: checkedValues(this.els.splits),
      labels: checkedValues(this.els.labels),
      anomaly_kinds: checkedValues(this.els.kinds),
      limit: intOrNull(this.els.limit),
      sample_seed: intOrNull(this.els.seed) ?? 42,
      strategy: this.els.strategy.value,
      decision: this.els.decision.value || "raw",
    };
    if (VLM_STRATEGIES.has(spec.strategy)) {
      Object.assign(spec, this._checklistSource());
      spec.max_vlm_calls = intOrNull(this.els.maxVlm);
      spec.concurrency = intOrNull(this.els.concurrency) ?? 1;
      spec.reference_policy = this.els.referencePolicy.value || "fixed";
    }
    return spec;
  }

  buildCalibrationSpec() {
    return {
      dataset: this.els.dataset.value || "mvtec-loco",
      category: this.els.calibrationCategory.value,
      ...this._checklistSource(),
      reference_policy: this.els.referencePolicy.value || "fixed",
      max_vlm_calls: intOrNull(this.els.maxVlm),
      concurrency: intOrNull(this.els.concurrency) ?? 1,
    };
  }

  async _startCalibration() {
    if (!this.onStartCalibration) return;
    this.els.calibrateBtn.disabled = true;
    setFeedback(this.els.calibrationFeedback, "送出中…");
    try {
      const jobId = await this.onStartCalibration(this.buildCalibrationSpec());
      setFeedback(this.els.calibrationFeedback, "已開始校正 " + jobId, "ok");
    } catch (err) {
      setFeedback(this.els.calibrationFeedback, "無法開始校正：" + err.message, "err");
      this.els.calibrateBtn.disabled = false;
    }
  }

  setCalibrationFeedback(text, tone = "") {
    setFeedback(this.els.calibrationFeedback, text, tone);
  }

  renderCalibrationLive() {
    const live = this.store.calibrationLive;
    const running = live.status === "running";
    this.els.calibrateBtn.disabled = running;
    if (!live.jobId) return;
    if (running) {
      setFeedback(
        this.els.calibrationFeedback,
        "校正 " + live.jobId + " 執行中 · " + live.done + " / " + live.total
      );
    } else if (live.status === "completed" && typeof live.threshold === "number") {
      setFeedback(
        this.els.calibrationFeedback,
        "校正完成，門檻 " + formatNum(live.threshold, 4),
        "ok"
      );
    } else {
      const status = BATCH_STATUS_LABELS[live.status] || live.status;
      setFeedback(
        this.els.calibrationFeedback,
        "校正" + status + (live.error ? "：" + live.error : ""),
        "err"
      );
    }
  }

  renderCalibrations() {
    const rows = this.store.calibrations.map((cal) => {
      const tr = el("tr");
      const created = String(cal.created_at || "").replace("T", " ").slice(0, 19);
      const policy = cal.scope.reference_policy;
      tr.appendChild(el("td", "mono", created));
      tr.appendChild(el("td", "", cal.dataset + " / " + cal.category));
      tr.appendChild(el("td", "mono", scorerText(cal.scope)));
      const policyText = policy ? REFERENCE_POLICY_LABELS[policy] || policy : "-";
      tr.appendChild(
        el(
          "td",
          "",
          cal.scope.legacy
            ? policyText + "（舊範圍，未記錄範本與參考圖，需重新校正）"
            : policyText + (cal.scope.reference_id ? " · " + shortId(cal.scope.reference_id) : "")
        )
      );
      tr.appendChild(el("td", "mono", shortId(cal.scope.checklist_sha256)));
      tr.appendChild(el("td", "mono", formatNum(cal.threshold, 4)));
      tr.appendChild(el("td", "mono", String((cal.sample_ids || []).length)));
      tr.appendChild(el("td", "mono", shortId(cal.calibration_id)));
      return tr;
    });
    if (!rows.length) {
      this.els.calibrations.replaceChildren(el("div", "empty-note", "尚無校正紀錄"));
      return;
    }
    this.els.calibrations.replaceChildren(
      buildTable(
        [
          "建立時間",
          "資料集／類別",
          "評分器（VLM：供應商 · 模型 · effort）",
          "參考圖",
          "清單雜湊",
          "門檻",
          "良品數",
          "校正 id",
        ],
        rows
      )
    );
  }

  async _start() {
    if (!this.onStart) return;
    this.els.startBtn.disabled = true;
    setFeedback(this.els.feedback, "送出中…");
    try {
      const batchId = await this.onStart(this.buildSpec());
      setFeedback(this.els.feedback, "已開始批次 " + batchId, "ok");
    } catch (err) {
      setFeedback(this.els.feedback, "無法開始：" + err.message, "err");
    } finally {
      this.renderLive();
    }
  }

  async _cancel() {
    const batchId = this.store.batchLive.batchId;
    if (!batchId || !this.onCancel) return;
    this.els.cancelBtn.disabled = true;
    try {
      await this.onCancel(batchId);
      setFeedback(this.els.feedback, "已送出取消", "ok");
    } catch (err) {
      setFeedback(this.els.feedback, "取消失敗：" + err.message, "err");
      this.els.cancelBtn.disabled = false;
    }
  }

  setFeedback(text, tone = "") {
    setFeedback(this.els.feedback, text, tone);
  }

  renderDatasetOptions() {
    const current = this.els.dataset.value;
    const options = this.store.datasets.map((d) => {
      const opt = document.createElement("option");
      opt.value = d.name;
      opt.textContent = d.name + "（" + d.total + "）";
      return opt;
    });
    this.els.dataset.replaceChildren(...options);
    if (this.store.datasets.some((d) => d.name === current)) this.els.dataset.value = current;
    this.renderCategoryOptions();
  }

  renderCategoryOptions() {
    const summary = this.store.datasets.find((d) => d.name === this.els.dataset.value);
    const categories = summary ? summary.categories : [];
    const keep = checkedValues(this.els.categories);
    const calibrationCurrent = this.els.calibrationCategory.value;
    this.els.calibrationCategory.replaceChildren(
      ...categories.map((c) => {
        const opt = document.createElement("option");
        opt.value = c;
        opt.textContent = c;
        return opt;
      })
    );
    if (categories.includes(calibrationCurrent)) {
      this.els.calibrationCategory.value = calibrationCurrent;
    }
    checkboxGroup(
      this.els.categories,
      "categories",
      categories.map((c) => [c, c + "（" + (summary.by_category[c] || 0) + "）"]),
      keep
    );
  }

  renderSkillOptions() {
    const current = this.els.skill.value;
    const visual = this.store.skills.filter((s) => s.spec && s.spec.exemplar_id);
    const options = visual.map((s) => {
      const opt = document.createElement("option");
      opt.value = s.spec.name;
      opt.textContent = s.spec.name + " v" + s.spec.version;
      return opt;
    });
    if (!options.length) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = "（沒有含範本的視覺技能）";
      options.push(opt);
    }
    this.els.skill.replaceChildren(...options);
    if (visual.some((s) => s.spec.name === current)) this.els.skill.value = current;
  }

  renderLive() {
    const live = this.store.batchLive;
    const running = live.status === "running";
    this.els.startBtn.disabled = running;
    this.els.cancelBtn.disabled = !running;
    this.els.progress.max = Math.max(live.total, 1);
    this.els.progress.value = live.done;
    const phase = live.phase ? "（階段：" + live.phase + "）" : "";
    this.els.progressLabel.textContent = live.batchId
      ? live.batchId +
        " · " +
        (BATCH_STATUS_LABELS[live.status] || live.status || "-") +
        " · " +
        live.done +
        " / " +
        live.total +
        phase
      : "尚未執行批次";

    const rows = live.items.map((item) => {
      const tr = el("tr", isWrong(item) ? "batch-row-wrong" : "");
      tr.appendChild(el("td", "mono", item.sample_id));
      tr.appendChild(el("td", "", SAMPLE_LABELS[item.label] || item.label));
      tr.appendChild(el("td", "", predictionText(item)));
      tr.appendChild(el("td", "mono", formatNum(localScore(item), 3)));
      tr.appendChild(el("td", "", item.hit_by ? HIT_BY_LABELS[item.hit_by] : "-"));
      tr.appendChild(el("td", "mono", item.reference_id || "-"));
      tr.appendChild(el("td", "", item.cache_hit ? "命中" : "-"));
      tr.appendChild(el("td", "mono", formatNum(item.latency_s, 2) + "s"));
      return tr;
    });
    if (!rows.length) {
      this.els.live.replaceChildren(el("div", "empty-note", "逐筆結果會在這裡即時出現"));
      return;
    }
    this.els.live.replaceChildren(
      buildTable(
        ["樣本", "真值", "預測", "本機分數", "命中來源", "參考圖", "快取", "耗時"],
        rows
      )
    );
  }

  _metricBox(label, value) {
    const box = el("div", "metric-box");
    box.appendChild(el("span", "metric-label", label));
    box.appendChild(el("span", "metric-val", value));
    return box;
  }

  renderReport() {
    const report = this.store.batchReport;
    if (!report) {
      this.els.reportTitle.textContent = "批次結果";
      this.els.metrics.replaceChildren(el("div", "empty-note", "選擇或完成一個批次後顯示指標"));
      this.els.confusion.replaceChildren();
      this.els.errors.replaceChildren();
      return;
    }
    this.els.reportTitle.textContent =
      "批次結果 · " +
      report.batch_id +
      " · " +
      (STRATEGY_LABELS[report.spec.strategy] || report.spec.strategy) +
      " · " +
      (BATCH_STATUS_LABELS[report.status] || report.status);
    const policy = report.spec.reference_policy || "fixed";
    const decision = report.spec.decision || "raw";

    const m = report.metrics;
    if (!m) {
      const note = report.status === "running" ? "批次執行中…" : report.error || "沒有指標";
      this.els.metrics.replaceChildren(el("div", "empty-note", note));
      this.els.confusion.replaceChildren();
      this.els.errors.replaceChildren();
      return;
    }
    const recallCi = m.recall_ci_by_kind || {};
    const boxes = [
      ["準確率", pct(m.accuracy)],
      ["平衡準確率", pctWithInterval(m.balanced_accuracy, m.balanced_accuracy_ci)],
      ...Object.entries(m.recall_by_kind).map(([kind, val]) => [
        (ANOMALY_LABELS[kind] || kind) + "召回",
        pctWithInterval(val, recallCi[kind]),
      ]),
      ["良品誤報率", pctWithInterval(m.good_false_alarm_rate, m.good_false_alarm_rate_ci)],
      ["AUROC", formatNum(m.auroc, 3)],
      ["平均耗時", formatNum(m.mean_latency_s, 2) + "s"],
      ["評分／未評分／錯誤", m.n_evaluated + "／" + m.n_unscored + "／" + m.n_error],
      ["VLM 呼叫／無法解析", m.vlm_calls + "／" + m.unparsed],
      ["快取命中", String(m.cache_hits ?? 0)],
      ["參考圖", REFERENCE_POLICY_LABELS[policy] || policy],
      [
        "判定",
        (DECISION_LABELS[decision] || decision) +
          (report.decision_threshold !== null && report.decision_threshold !== undefined
            ? "，門檻 " + formatNum(report.decision_threshold, 4)
            : "") +
          (report.calibration_id ? "（校正 " + shortId(report.calibration_id) + "）" : ""),
      ],
    ];
    const metricNodes = boxes.map(([label, val]) => this._metricBox(label, val));
    if (report.error) metricNodes.push(this._metricBox("錯誤", report.error));
    this.els.metrics.replaceChildren(...metricNodes);

    const row = (truth, hit, miss) => {
      const tr = el("tr");
      tr.appendChild(el("th", "", truth));
      tr.appendChild(el("td", "mono", String(hit)));
      tr.appendChild(el("td", "mono", String(miss)));
      return tr;
    };
    this.els.confusion.replaceChildren(
      buildTable(
        ["真值＼預測", "預測瑕疵", "預測良品"],
        [row("瑕疵", m.tp, m.fn), row("良品", m.fp, m.tn)]
      )
    );

    const wrong = report.items.filter(isWrong);
    if (!wrong.length) {
      this.els.errors.replaceChildren(el("div", "empty-note", "沒有錯例"));
      return;
    }
    const cards = wrong.map((item) => {
      const card = el("div", "dataset-card batch-error-card");
      const img = el("img");
      img.loading = "lazy";
      img.alt = item.sample_id;
      img.src = this.imageUrl(report.spec.dataset, item.sample_id, "thumb");
      card.appendChild(img);
      card.appendChild(el("div", "dataset-card-id", item.sample_id));
      if (item.reference_id) {
        const ref = el("figure", "batch-reference");
        const refImg = el("img");
        refImg.loading = "lazy";
        refImg.alt = "參考圖 " + item.reference_id;
        refImg.src = this.imageUrl(report.spec.dataset, item.reference_id, "thumb");
        ref.appendChild(refImg);
        ref.appendChild(
          el(
            "figcaption",
            "panel-meta",
            "參考圖：" + item.reference_id + (item.cache_hit ? "（快取命中）" : "")
          )
        );
        card.appendChild(ref);
      }
      const truth =
        (SAMPLE_LABELS[item.label] || item.label) +
        (item.anomaly_kind !== "none"
          ? "（" + (ANOMALY_LABELS[item.anomaly_kind] || item.anomaly_kind) + "）"
          : "");
      card.appendChild(el("div", "panel-meta", "真值：" + truth));
      card.appendChild(el("div", "panel-meta", "預測：" + predictionText(item)));
      if (item.error) card.appendChild(el("div", "batch-reason", "錯誤訊息：" + item.error));
      if (item.patchcore_score !== null && item.patchcore_score !== undefined) {
        card.appendChild(
          el("div", "panel-meta mono", "PatchCore " + formatNum(item.patchcore_score, 3))
        );
      } else if (!item.vlm_called && localScore(item) !== null) {
        card.appendChild(
          el("div", "panel-meta mono", "WinCLIP " + formatNum(localScore(item), 3))
        );
      }
      if (item.vlm) {
        card.appendChild(
          el(
            "div",
            "batch-reason",
            "VLM（信心 " +
              formatNum(item.vlm.confidence, 2) +
              "，" +
              (item.vlm.defect ? "判瑕疵" : "判良品") +
              "）：" +
              (item.vlm.reason || "未提供理由")
          )
        );
      }
      return card;
    });
    this.els.errors.replaceChildren(...cards);
  }

  renderHistory() {
    const rows = this.store.batchHistory.map((row) => {
      const tr = el("tr", "batch-history-row");
      tr.tabIndex = 0;
      tr.appendChild(el("td", "mono", row.batch_id));
      const status = el("td");
      status.appendChild(
        el("span", badgeForStatus(row.status), BATCH_STATUS_LABELS[row.status] || row.status)
      );
      tr.appendChild(status);
      tr.appendChild(el("td", "", STRATEGY_LABELS[row.strategy] || row.strategy));
      tr.appendChild(el("td", "", (row.categories || []).join("、") || "全部"));
      const m = row.metrics;
      tr.appendChild(el("td", "mono", m ? String(m.n_total) : "-"));
      tr.appendChild(el("td", "mono", m ? pct(m.balanced_accuracy) : "-"));
      const open = () => {
        if (this.onSelectBatch) this.onSelectBatch(row.batch_id);
      };
      tr.addEventListener("click", open);
      tr.addEventListener("keydown", (evt) => {
        if (evt.key === "Enter") open();
      });
      return tr;
    });
    if (!rows.length) {
      this.els.history.replaceChildren(el("div", "empty-note", "尚無批次紀錄"));
      return;
    }
    this.els.history.replaceChildren(
      buildTable(["批次", "狀態", "策略", "類別", "張數", "平衡準確率"], rows)
    );
  }
}
