export class Store {
  static emptyResult() {
    return {
      verdict: null,
      overlay: null,
      locate: null,
      sensor: null,
      citations: [],
      dagNodes: [],
      dagEdges: [],
      dagNodeStates: new Map(),
      dagNodeVerdicts: new Map(),
    };
  }

  static emptyBatchLive() {
    return { batchId: null, status: null, phase: null, done: 0, total: 0, items: [] };
  }

  static emptyTrainingLive() {
    return {
      trainingId: null,
      status: null,
      phase: null,
      done: 0,
      total: 0,
      initialChecklist: null,
      candidates: [],
    };
  }

  static emptyDatasetFilters() {
    return { category: "", split: "", label: "", anomaly_kind: "" };
  }

  constructor() {
    this.sessions = [];
    this.skills = [];
    this.auditLogs = [];
    this.selectedSessionId = null;
    this.processFilter = "all";
    this.auditScope = "session";
    this.newlyPublishedSkillIds = new Set();
    this.expandedSkillName = null;
    this.isRunning = false;
    this.pendingApprovalId = null;
    this.pendingApprovalKind = null;
    this.globalStatus = { label: "待機", kind: "" };
    this.activeTab = "inspect";
    // LLM settings: GET /api/llm payload (providers, availability, selection, reasoner_mode).
    this.llmOptions = null;
    // Dataset browser: summaries, active dataset, filters, current page, enlarged sample.
    this.datasets = [];
    this.datasetName = null;
    this.datasetFilters = Store.emptyDatasetFilters();
    this.datasetPage = { items: [], total: 0, limit: 48, offset: 0 };
    this.datasetSelectedSample = null;
    // Batch tests: history rows, the report on display, and the live progress of a running batch.
    this.batchHistory = [];
    this.batchReport = null;
    this.batchLive = Store.emptyBatchLive();
    // Score calibrations: stored rows (newest first) and the running calibration job, if any.
    this.calibrations = [];
    this.calibrationLive = { jobId: null, status: null, done: 0, total: 0 };
    // Prompt training: history rows, the report on display, live progress, chosen candidate.
    this.trainingHistory = [];
    this.trainingReport = null;
    this.trainingLive = Store.emptyTrainingLive();
    this.trainingSelectedCandidateId = null;
    // Per-session results (verdict, evidence, DAG); only the selected session's entry is rendered.
    this.sessionResults = new Map();
    this._listeners = new Set();
  }

  subscribe(listener, topics = null) {
    const topicSet = topics
      ? new Set(Array.isArray(topics) ? topics : [topics])
      : null;
    const entry = { listener, topicSet };
    this._listeners.add(entry);
    return () => {
      this._listeners.delete(entry);
    };
  }

  _notify(topic) {
    for (const entry of this._listeners) {
      if (!entry.topicSet || entry.topicSet.has(topic)) {
        entry.listener(this, topic);
      }
    }
  }

  getSelectedSession() {
    return this.sessions.find((s) => s.session_id === this.selectedSessionId) || null;
  }

  resultFor(sessionId) {
    let rec = this.sessionResults.get(sessionId);
    if (!rec) {
      rec = Store.emptyResult();
      this.sessionResults.set(sessionId, rec);
    }
    return rec;
  }

  viewedResult() {
    return this.selectedSessionId
      ? this.resultFor(this.selectedSessionId)
      : Store.emptyResult();
  }

  isViewing(sessionId) {
    return Boolean(sessionId) && sessionId === this.selectedSessionId;
  }

  setGlobalStatus(label, kind = "") {
    this.globalStatus = { label, kind };
    this._notify("status");
  }

  setLlmOptions(options) {
    this.llmOptions = options || null;
    this._notify("llm");
  }

  setActiveTab(tabId) {
    if (this.activeTab === tabId) return;
    this.activeTab = tabId;
    this._notify("tab");
  }

  setDatasets(summaries) {
    this.datasets = Array.isArray(summaries) ? summaries : [];
    if (!this.datasets.some((d) => d.name === this.datasetName)) {
      this.datasetName = this.datasets[0] ? this.datasets[0].name : null;
    }
    this._notify("datasets");
  }

  setDatasetName(name) {
    this.datasetName = name || null;
    this.datasetFilters = Store.emptyDatasetFilters();
    this._notify("datasets");
  }

  getActiveDataset() {
    return this.datasets.find((d) => d.name === this.datasetName) || null;
  }

  setDatasetFilter(key, value) {
    this.datasetFilters = { ...this.datasetFilters, [key]: value || "" };
    this._notify("datasetFilters");
  }

  setDatasetPage(page) {
    this.datasetPage = page || { items: [], total: 0, limit: 48, offset: 0 };
    this._notify("datasetPage");
  }

  setDatasetSelectedSample(sample) {
    this.datasetSelectedSample = sample || null;
    this._notify("datasetLightbox");
  }

  setBatchHistory(rows) {
    this.batchHistory = Array.isArray(rows) ? rows : [];
    this._notify("batchHistory");
  }

  setBatchReport(report) {
    this.batchReport = report || null;
    this._notify("batchReport");
  }

  resetBatchLive(batchId, status = "running") {
    this.batchLive = { ...Store.emptyBatchLive(), batchId, status };
    this._notify("batchLive");
  }

  applyBatchEvent(ev) {
    const live = this.batchLive;
    if (!ev || ev.batch_id !== live.batchId) return;
    const payload = ev.payload || {};
    if (ev.type === "started") {
      live.total = payload.total || 0;
    } else if (ev.type === "progress") {
      live.phase = payload.phase || null;
    } else if (ev.type === "item" && payload.item) {
      live.items = [payload.item, ...live.items].slice(0, 50);
      live.done = payload.done || live.done + 1;
      live.total = payload.total || live.total;
    } else if (ev.type === "finished") {
      live.status = payload.status || "completed";
    }
    this._notify("batchLive");
  }

  setCalibrations(rows) {
    this.calibrations = Array.isArray(rows) ? rows : [];
    this._notify("calibrations");
  }

  resetCalibrationLive(jobId) {
    this.calibrationLive = { jobId, status: "running", done: 0, total: 0 };
    this._notify("calibrationLive");
  }

  applyCalibrationEvent(ev) {
    const live = this.calibrationLive;
    if (!ev || ev.batch_id !== live.jobId) return;
    const payload = ev.payload || {};
    if (ev.type === "started") {
      live.total = payload.total || 0;
    } else if (ev.type === "item") {
      live.done = payload.done || live.done + 1;
      live.total = payload.total || live.total;
    } else if (ev.type === "finished") {
      live.status = payload.status || "completed";
      live.threshold = payload.threshold;
      live.error = payload.error;
    }
    this._notify("calibrationLive");
  }

  setTrainingHistory(rows) {
    this.trainingHistory = Array.isArray(rows) ? rows : [];
    this._notify("trainingHistory");
  }

  setTrainingReport(report) {
    this.trainingReport = report || null;
    this.trainingSelectedCandidateId = null;
    this._notify("trainingReport");
  }

  selectTrainingCandidate(candidateId) {
    this.trainingSelectedCandidateId = candidateId;
    this._notify("trainingReport");
  }

  resetTrainingLive(trainingId, status = "running") {
    this.trainingLive = { ...Store.emptyTrainingLive(), trainingId, status };
    this._notify("trainingLive");
  }

  applyTrainingEvent(ev) {
    const live = this.trainingLive;
    if (!ev || ev.training_id !== live.trainingId) return;
    const payload = ev.payload || {};
    if (ev.type === "started") {
      live.initialChecklist = payload.initial_checklist || null;
    } else if (ev.type === "progress") {
      live.phase = payload.phase || null;
      live.done = payload.done || 0;
      live.total = payload.total || 0;
    } else if (ev.type === "candidate" && payload.candidate) {
      live.candidates = [...live.candidates, payload.candidate];
    } else if (ev.type === "finished") {
      live.status = payload.status || "completed";
    }
    this._notify("trainingLive");
  }

  setBusy(busy) {
    this.isRunning = Boolean(busy);
    this._notify("busy");
  }

  setSessions(sessions) {
    this.sessions = Array.isArray(sessions) ? sessions : [];
    this._notify("sessions");
  }

  setProcessFilter(filter) {
    this.processFilter = filter;
    this._notify("sessions");
  }

  setSelectedSessionId(sessionId) {
    this.selectedSessionId = sessionId || null;
    this._notify("selection");
    this._notify("busy");
  }

  setSkills(skills) {
    this.skills = Array.isArray(skills) ? skills : [];
    this._notify("skills");
  }

  markSkillPublished(skillId) {
    if (skillId) {
      this.newlyPublishedSkillIds.add(skillId);
    }
  }

  toggleExpandedSkill(name) {
    this.expandedSkillName = this.expandedSkillName === name ? null : name;
    this._notify("skillPreview");
  }

  setAuditLogs(logs) {
    this.auditLogs = Array.isArray(logs) ? logs : [];
    this._notify("audit");
  }

  setAuditScope(scope) {
    this.auditScope = scope;
    this._notify("auditScope");
  }

  setPendingApproval(approvalId, kind) {
    this.pendingApprovalId = approvalId;
    this.pendingApprovalKind = kind;
  }

  clearPendingApproval() {
    this.pendingApprovalId = null;
    this.pendingApprovalKind = null;
  }

  updateSessionDag(sessionId, updater) {
    if (!sessionId) return; // runs without a session (skill revisions) have no DAG view
    const rec = this.resultFor(sessionId);
    updater(rec);
    if (this.isViewing(sessionId)) {
      this._notify("dag");
    }
  }

  updateSessionEvidence(sessionId, updater) {
    if (!sessionId) return;
    const rec = this.resultFor(sessionId);
    updater(rec);
    if (this.isViewing(sessionId)) {
      this._notify("evidence");
    }
  }
}
