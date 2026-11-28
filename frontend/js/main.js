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

// Top-level tab registry; later tabs (batch tests, prompt training) are appended here.
export const TABS = Object.freeze([
  { id: "inspect", label: "檢驗", panelId: "tab-panel-inspect" },
  { id: "datasets", label: "資料集", panelId: "tab-panel-datasets" },
  { id: "batches", label: "批次測試", panelId: "tab-panel-batches" },
]);

const DATASET_PAGE_SIZE = 48;

export class App {
  constructor() {
    this.api = new ApiClient();
    this.store = new Store();

    this._datasetsLoaded = false;
    this._batchesLoaded = false;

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
          this.loadSessionDetections(runSessionId),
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
    if ((tabId === "datasets" || tabId === "batches") && !this._datasetsLoaded) {
      this._datasetsLoaded = true;
      this.loadDatasets();
    }
    if (tabId === "batches" && !this._batchesLoaded) {
      this._batchesLoaded = true;
      this.loadBatchHistory({ followRunning: true });
    }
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
