import { ApiClient } from "./api.js";
import { RunStreamController } from "./runStream.js";
import { Store } from "./state.js";
import { AuditView } from "./views/AuditView.js";
import { BatchView } from "./views/BatchView.js";
import { ChatView } from "./views/ChatView.js";
import { DatasetBrowserView } from "./views/DatasetBrowserView.js";
import { DistillFormView } from "./views/DistillFormView.js";
import { EvidenceCanvasView } from "./views/EvidenceCanvasView.js";
import { HeaderView } from "./views/HeaderView.js";
import { LlmSettingsView } from "./views/LlmSettingsView.js";
import { ReviewCardView } from "./views/ReviewCardView.js";
import { SensorTableView } from "./views/SensorTableView.js";
import { SessionListView } from "./views/SessionListView.js";
import { SkillGraphView } from "./views/SkillGraphView.js";
import { SkillRegistryView } from "./views/SkillRegistryView.js";
import { TabsView } from "./views/TabsView.js";
import { TicketPanelView } from "./views/TicketPanelView.js";
import { TrainingView } from "./views/TrainingView.js";

// Top-level tab registry: adding a tab means adding an entry here and its panel element.
export const TABS = Object.freeze([
  { id: "inspect", label: "檢驗", panelId: "tab-panel-inspect" },
  { id: "datasets", label: "資料集", panelId: "tab-panel-datasets" },
  { id: "batches", label: "批次測試", panelId: "tab-panel-batches" },
  { id: "trainings", label: "Prompt 訓練", panelId: "tab-panel-trainings" },
]);

// Tabs whose forms need the dataset summaries.
const DATASET_TABS = new Set(["datasets", "batches", "trainings"]);

const DATASET_PAGE_SIZE = 48;

export class App {
  constructor() {
    this.api = new ApiClient();
    this.store = new Store();

    this._datasetsLoaded = false;
    this._batchesLoaded = false;
    this._trainingsLoaded = false;

    this.views = {
      tabs: new TabsView(this.store, {
        tabs: TABS,
        onActivate: (tabId) => this.onTabActivated(tabId),
      }),
      datasets: new DatasetBrowserView(this.store, {
        imageUrl: (name, sampleId, variant) =>
          this.api.datasetImageUrl(name, sampleId, variant),
        onDatasetChange: (name) => {
          this.store.setDatasetName(name);
          return this.loadDatasetSamples(0);
        },
        onFiltersChange: () => this.loadDatasetSamples(0),
        onPageChange: (offset) => this.loadDatasetSamples(offset),
        onImport: (sample) => this.importDatasetSample(sample),
      }),
      batches: new BatchView(this.store, {
        imageUrl: (name, sampleId, variant) =>
          this.api.datasetImageUrl(name, sampleId, variant),
        onStart: (spec) => this.startBatch(spec),
        onCancel: (batchId) => this.api.cancelBatch(batchId),
        onSelectBatch: (batchId) => this.showBatch(batchId),
        onRefreshHistory: () => this.loadBatchHistory(),
        onStartCalibration: (spec) => this.startCalibration(spec),
        onRefreshCalibrations: () => this.loadCalibrations(),
      }),
      trainings: new TrainingView(this.store, {
        onStart: (spec) => this.startTraining(spec),
        onCancel: (trainingId) => this.api.cancelTraining(trainingId),
        onPromote: (report) => this.promoteTraining(report),
        onSelectTraining: (trainingId) => this.showTraining(trainingId),
        onRefreshHistory: () => this.loadTrainingHistory(),
      }),
      header: new HeaderView(this.store, {
        onRefreshAll: () => this.refreshAll(),
      }),
      llmSettings: new LlmSettingsView(this.store, {
        onSave: (selection) => this.saveLlmSelection(selection),
      }),
      sessions: new SessionListView(this.store, {
        onSelectSession: (id) => this.selectSession(id),
        onUploadSession: (fd) => this.uploadSession(fd),
      }),
      chat: new ChatView(this.store, {
        onSubmitQuestion: (sess, question) =>
          this.submitQuestion(sess, question),
      }),
      ticket: new TicketPanelView(this.store, {
        onSubmitTicket: (sess, summary) => this.submitTicket(sess, summary),
      }),
      reviewCard: new ReviewCardView(this.store, {
        onSubmitApproval: (id, approved) =>
          this.api.submitApproval(id, approved),
      }),
      distill: new DistillFormView(this.store, {
        onSubmitDistill: (sess, form) => this.submitDistill(sess, form),
      }),
      dag: new SkillGraphView(this.store),
      evidence: new EvidenceCanvasView(this.store),
      sensor: new SensorTableView(this.store),
      skills: new SkillRegistryView(this.store),
      audit: new AuditView(this.store, {
        onScopeChange: () => this.loadAuditLogs(),
      }),
    };

    this.runStream = new RunStreamController({
      api: this.api,
      store: this.store,
      views: this.views,
      onRunSettled: (runSessionId) =>
        Promise.all([
          this.loadSkills(),
          this.loadAuditLogs(),
          this.refreshSessionsKeepEvidence(),
          // Skill revisions from prompt training have no session.
          runSessionId ? this.loadSessionDetections(runSessionId) : null,
        ]),
      onRunError: () => this.loadAuditLogs(),
    });
  }

  async loadLlmOptions() {
    try {
      this.store.setLlmOptions(await this.api.getLlmOptions());
    } catch (err) {
      this.views.chat.appendSystemMessage("載入 LLM 設定失敗：" + err.message, true);
    }
  }

  async saveLlmSelection(selection) {
    this.store.setLlmOptions(await this.api.updateLlmSelection(selection));
  }

  async loadSkills() {
    const skills = await this.api.listSkills();
    this.store.setSkills(skills);
  }

  async loadAuditLogs() {
    const sessionId =
      this.store.auditScope === "session" ? this.store.selectedSessionId : null;
    const logs = await this.api.listAuditLogs(sessionId);
    this.store.setAuditLogs(logs);
  }

  async loadSessionDetections(sessionId) {
    try {
      const detections = await this.api.listSessionDetections(sessionId);
      this.store.updateSessionEvidence(sessionId, (rec) => {
        if (Array.isArray(detections) && detections.length > 0) {
          const latest = detections[0];
          rec.overlay = {
            overlay_uri: latest.overlay_uri,
            score: latest.score,
            bbox: latest.bbox,
          };
        } else {
          rec.overlay = null;
        }
      });
    } catch (err) {
      this.views.chat.appendSystemMessage(
        "載入定位疊圖紀錄失敗：" + err.message,
        true
      );
    }
  }

  async selectSession(sessionId) {
    this.store.setSelectedSessionId(sessionId);
    const sess = this.store.getSelectedSession();
    if (!sess) return;
    await Promise.all([
      this.loadSessionDetections(sess.session_id),
      this.loadAuditLogs(),
    ]);
  }

  async refreshSessionsKeepEvidence() {
    const sessions = await this.api.listSessions();
    this.store.setSessions(sessions);
  }

  async loadSessions(preferredSessionId) {
    const sessions = await this.api.listSessions();
    this.store.setSessions(sessions);

    const targetId =
      preferredSessionId ||
      (this.store.selectedSessionId &&
      this.store.sessions.some(
        (s) => s.session_id === this.store.selectedSessionId
      )
        ? this.store.selectedSessionId
        : this.store.sessions[0] && this.store.sessions[0].session_id);

    if (targetId) {
      await this.selectSession(targetId);
    } else {
      this.store.setSelectedSessionId(null);
    }
  }

  async uploadSession(formData) {
    const created = await this.api.createSession(formData);
    this.store.setProcessFilter("all");
    await this.loadSessions(created.session_id);
    return created;
  }

  async refreshAll() {
    this.store.setGlobalStatus("更新資料中…", "running");
    try {
      await Promise.all([
        this.loadSkills(),
        this.loadSessions(this.store.selectedSessionId),
      ]);
      this.store.setGlobalStatus("待機", "");
    } catch (err) {
      this.store.setGlobalStatus("更新失敗", "error");
      this.views.chat.appendSystemMessage("重新整理失敗：" + err.message, true);
    }
  }

  onTabActivated(tabId) {
    if (DATASET_TABS.has(tabId) && !this._datasetsLoaded) {
      this._datasetsLoaded = true;
      this.loadDatasets();
    }
    if (tabId === "batches" && !this._batchesLoaded) {
      this._batchesLoaded = true;
      this.loadBatchHistory({ followRunning: true });
      this.loadCalibrations();
    }
    if (tabId === "trainings" && !this._trainingsLoaded) {
      this._trainingsLoaded = true;
      this.loadTrainingHistory({ followRunning: true });
    }
  }

  async loadTrainingHistory({ followRunning = false } = {}) {
    try {
      const rows = await this.api.listTrainings();
      this.store.setTrainingHistory(rows);
      const running = rows.find((row) => row.status === "running");
      if (followRunning && running && !this.store.trainingLive.trainingId) {
        this.followTraining(running.training_id);
      }
    } catch (err) {
      this._trainingsLoaded = false;
      this.views.trainings.setFeedback("載入訓練紀錄失敗：" + err.message, "err");
    }
  }

  async showTraining(trainingId) {
    try {
      this.store.setTrainingReport(await this.api.getTraining(trainingId));
    } catch (err) {
      this.views.trainings.setFeedback("載入訓練報告失敗：" + err.message, "err");
    }
  }

  followTraining(trainingId) {
    this.store.resetTrainingLive(trainingId);
    this.store.setTrainingReport(null);
    this.api.subscribeTrainingEvents(trainingId, {
      onEvent: (ev) => {
        this.store.applyTrainingEvent(ev);
        if (ev.type === "finished") {
          this.showTraining(trainingId);
          this.loadTrainingHistory();
        }
      },
      onError: () => {
        this.views.trainings.setFeedback(
          "沒有即時串流（例如由 CLI 啟動的訓練）；已載入最新進度，可按重新整理更新"
        );
        this.showTraining(trainingId);
        this.loadTrainingHistory();
      },
    });
  }

  async startTraining(spec) {
    const res = await this.api.startTraining(spec);
    this.followTraining(res.training_id);
    this.loadTrainingHistory();
    return res.training_id;
  }

  /** Publish the best checklist as a new skill version: the L2 card appears on the inspect tab. */
  async promoteTraining(report) {
    const res = await this.api.promoteTraining(report.training_id);
    this.views.reviewCard.hide();
    this.views.tabs.activate("inspect");
    this.views.chat.appendMessage(
      "Prompt 訓練送審核 · " + res.skill,
      "訓練 " +
        report.training_id +
        " 的最佳檢核清單將以新版本發佈，需經 L2 人工核准：\n" +
        (report.best ? report.best.checklist : ""),
      "msg-user"
    );
    this.runStream.connect(res.run_id, "revise", {
      sessionId: null,
      assetCode: res.skill,
      skillName: res.skill,
    });
    return res.run_id;
  }

  async loadBatchHistory({ followRunning = false } = {}) {
    try {
      const rows = await this.api.listBatches();
      this.store.setBatchHistory(rows);
      const running = rows.find((row) => row.status === "running");
      if (followRunning && running && !this.store.batchLive.batchId) {
        this.followBatch(running.batch_id);
      }
    } catch (err) {
      this._batchesLoaded = false;
    this._trainingsLoaded = false;
      this.views.batches.setFeedback("載入批次紀錄失敗：" + err.message, "err");
    }
  }

  async showBatch(batchId) {
    try {
      this.store.setBatchReport(await this.api.getBatch(batchId));
    } catch (err) {
      this.views.batches.setFeedback("載入批次報告失敗：" + err.message, "err");
    }
  }

  followBatch(batchId) {
    this.store.resetBatchLive(batchId);
    this.store.setBatchReport(null);
    this.api.subscribeBatchEvents(batchId, {
      onEvent: (ev) => {
        this.store.applyBatchEvent(ev);
        if (ev.type === "finished") {
          this.showBatch(batchId);
          this.loadBatchHistory();
        }
      },
      onError: () => {
        this.views.batches.setFeedback("進度串流中斷，請重新整理批次紀錄", "err");
        this.showBatch(batchId);
        this.loadBatchHistory();
      },
    });
  }

  async loadCalibrations() {
    try {
      this.store.setCalibrations(await this.api.listCalibrations());
    } catch (err) {
      this.views.batches.setCalibrationFeedback("載入校正紀錄失敗：" + err.message, "err");
    }
  }

  async startCalibration(spec) {
    const res = await this.api.startCalibration(spec);
    this.store.resetCalibrationLive(res.job_id);
    this.api.subscribeCalibrationEvents(res.job_id, {
      onEvent: (ev) => {
        this.store.applyCalibrationEvent(ev);
        if (ev.type === "finished") this.loadCalibrations();
      },
      onError: () => {
        this.views.batches.setCalibrationFeedback("校正進度串流中斷，請重新整理", "err");
        this.loadCalibrations();
      },
    });
    return res.job_id;
  }

  async startBatch(spec) {
    const res = await this.api.startBatch(spec);
    this.followBatch(res.batch_id);
    this.loadBatchHistory();
    return res.batch_id;
  }

  async loadDatasets() {
    try {
      const summaries = await this.api.listDatasets();
      this.store.setDatasets(summaries);
      await this.loadDatasetSamples(0);
    } catch (err) {
      this._datasetsLoaded = false;
      this.views.datasets.setFeedback("載入資料集失敗：" + err.message, "err");
    }
  }

  async loadDatasetSamples(offset) {
    const name = this.store.datasetName;
    if (!name) {
      this.store.setDatasetPage(null);
      return;
    }
    try {
      const page = await this.api.listDatasetSamples(name, {
        ...this.store.datasetFilters,
        limit: DATASET_PAGE_SIZE,
        offset,
      });
      this.store.setDatasetPage(page);
      this.views.datasets.setFeedback("");
    } catch (err) {
      this.views.datasets.setFeedback("載入樣本失敗：" + err.message, "err");
    }
  }

  async importDatasetSample(sample) {
    const created = await this.api.importDatasetSample(sample.dataset, sample.sample_id);
    this.store.setProcessFilter("all");
    await this.loadSessions(created.session_id);
    this.views.tabs.activate("inspect");
    return created;
  }

  async submitQuestion(sess, question) {
    try {
      const res = await this.api.startInspectRun(sess.session_id, question);
      this.runStream.connect(res.run_id, "inspect", {
        sessionId: sess.session_id,
        assetCode: sess.asset_code,
      });
    } catch (err) {
      this.views.chat.appendSystemMessage("啟動檢驗失敗：" + err.message, true);
    }
  }

  async submitDistill(sess, { defectName, description, bbox, requires }) {
    this.views.reviewCard.hide();
    try {
      const res = await this.api.startDistillRun({
        sessionId: sess.session_id,
        defectName,
        description,
        bbox,
        requires,
      });
      this.views.chat.appendMessage(
        "技能蒸餾請求 · " + sess.asset_code,
        "瑕疵名稱：" +
          defectName +
          "\n範本框選：(" +
          bbox.x1 +
          ", " +
          bbox.y1 +
          ", " +
          bbox.x2 +
          ", " +
          bbox.y2 +
          ")\n說明：" +
          description,
        "msg-user"
      );
      this.runStream.connect(res.run_id, "distill", {
        sessionId: sess.session_id,
        assetCode: sess.asset_code,
        defectName,
        requires,
      });
    } catch (err) {
      this.views.distill.setFeedback("啟動蒸餾失敗：" + err.message, "err");
    }
  }

  async submitTicket(sess, summary) {
    this.views.reviewCard.hide();
    try {
      const res = await this.api.startTicketRun(sess.session_id, summary);
      this.views.chat.appendMessage(
        "申請開立維修工單 · " + sess.asset_code,
        summary,
        "msg-user"
      );
      this.runStream.connect(res.run_id, "ticket", {
        sessionId: sess.session_id,
        assetCode: sess.asset_code,
        summary,
      });
    } catch (err) {
      this.views.ticket.setFeedback("申請開立工單失敗：" + err.message, "err");
    }
  }

  async init() {
    this.views.tabs.render();
    this.views.dag.render();
    this.views.evidence.render();
    this.views.sensor.render();
    this.views.ticket.render();
    this.views.chat.appendSystemMessage(
      "已連線至 EvoSkill-MCP API，請從左側選擇待測批次並開始檢驗。",
      false
    );
    try {
      await Promise.all([this.loadSkills(), this.loadSessions(), this.loadLlmOptions()]);
      this.store.setGlobalStatus("待機", "");
    } catch (err) {
      this.store.setGlobalStatus("初始化失敗", "error");
      this.views.chat.appendSystemMessage("初始化載入失敗：" + err.message, true);
    }
  }
}

const app = new App();
app.init();
