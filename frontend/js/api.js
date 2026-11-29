export class ApiClient {
  constructor(baseUrl = "") {
    this.baseUrl = baseUrl;
    this._activeEventSource = null;
    // One EventSource per job kind ("batch", "training"), closed on "finished".
    this._jobEventSources = new Map();
  }

  async requestJson(path, options) {
    const resp = await fetch(this.baseUrl + path, options);
    if (resp.status === 204) return null;
    const data = await resp.json().catch(() => null);
    if (!resp.ok) {
      const msg =
        (data && data.error && data.error.message) ||
        "HTTP " + resp.status;
      throw new Error(msg);
    }
    return data;
  }

  _postJson(path, payload) {
    return this.requestJson(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  }

  getLlmOptions() {
    return this.requestJson("/api/llm");
  }

  updateLlmSelection(selection) {
    return this.requestJson("/api/llm", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        provider: selection.provider,
        complex_model: selection.complex_model,
        simple_model: selection.simple_model,
        effort: selection.effort,
      }),
    });
  }

  listSessions() {
    return this.requestJson("/api/sessions");
  }

  createSession(formData) {
    return this.requestJson("/api/sessions", {
      method: "POST",
      body: formData,
    });
  }

  listSessionDetections(sessionId) {
    return this.requestJson(
      "/api/sessions/" + encodeURIComponent(sessionId) + "/detections"
    );
  }

  startInspectRun(sessionId, question) {
    return this._postJson("/api/runs", { session_id: sessionId, question });
  }

  startDistillRun({ sessionId, defectName, description, bbox, requires }) {
    return this._postJson("/api/distillations", {
      session_id: sessionId,
      defect_name: defectName,
      description,
      bbox,
      requires,
    });
  }

  startTicketRun(sessionId, summary) {
    return this._postJson("/api/tickets", {
      session_id: sessionId,
      summary,
    });
  }

  submitApproval(approvalId, approved) {
    return this._postJson(
      "/api/approvals/" + encodeURIComponent(approvalId),
      { approved }
    );
  }

  listSkills() {
    return this.requestJson("/api/skills");
  }

  listAuditLogs(sessionId = null) {
    const query = sessionId
      ? "?session_id=" + encodeURIComponent(sessionId)
      : "";
    return this.requestJson("/api/audit-logs" + query);
  }

  listDatasets() {
    return this.requestJson("/api/datasets");
  }

  listDatasetSamples(name, params = {}) {
    const query = new URLSearchParams();
    for (const [key, val] of Object.entries(params)) {
      if (val !== null && val !== undefined && val !== "") {
        query.set(key, String(val));
      }
    }
    const qs = query.toString();
    return this.requestJson(
      "/api/datasets/" +
        encodeURIComponent(name) +
        "/samples" +
        (qs ? "?" + qs : "")
    );
  }

  datasetImageUrl(name, sampleId, variant = "original") {
    return (
      this.baseUrl +
      "/api/datasets/" +
      encodeURIComponent(name) +
      "/samples/" +
      encodeURIComponent(sampleId) +
      "/image?variant=" +
      encodeURIComponent(variant)
    );
  }

  importDatasetSample(name, sampleId) {
    return this.requestJson(
      "/api/datasets/" +
        encodeURIComponent(name) +
        "/samples/" +
        encodeURIComponent(sampleId) +
        "/import",
      { method: "POST" }
    );
  }

  startBatch(spec) {
    return this._postJson("/api/batches", spec);
  }

  listBatches() {
    return this.requestJson("/api/batches");
  }

  getBatch(batchId) {
    return this.requestJson("/api/batches/" + encodeURIComponent(batchId));
  }

  cancelBatch(batchId) {
    return this.requestJson(
      "/api/batches/" + encodeURIComponent(batchId) + "/cancel",
      { method: "POST" }
    );
  }

  startCalibration(spec) {
    return this._postJson("/api/calibrations", spec);
  }

  listCalibrations() {
    return this.requestJson("/api/calibrations");
  }

  subscribeCalibrationEvents(jobId, handlers = {}) {
    return this._subscribeJobEvents(
      "calibration",
      "/api/calibrations/jobs/" + encodeURIComponent(jobId) + "/events",
      handlers
    );
  }

  closeJobStream(kind) {
    const es = this._jobEventSources.get(kind);
    if (es) {
      es.close();
      this._jobEventSources.delete(kind);
    }
  }

  _subscribeJobEvents(kind, path, { onEvent, onError } = {}) {
    this.closeJobStream(kind);
    const es = new EventSource(this.baseUrl + path);
    this._jobEventSources.set(kind, es);
    es.onmessage = (msgEvent) => {
      let ev;
      try {
        ev = JSON.parse(msgEvent.data);
      } catch (_err) {
        return;
      }
      if (onEvent) onEvent(ev);
      if (ev.type === "finished") this.closeJobStream(kind);
    };
    es.onerror = () => {
      if (this._jobEventSources.get(kind) === es) {
        this.closeJobStream(kind);
        if (onError) onError();
      }
    };
    return es;
  }

  closeBatchStream() {
    this.closeJobStream("batch");
  }

  subscribeBatchEvents(batchId, handlers = {}) {
    return this._subscribeJobEvents(
      "batch",
      "/api/batches/" + encodeURIComponent(batchId) + "/events",
      handlers
    );
  }

  startTraining(spec) {
    return this._postJson("/api/prompt-trainings", spec);
  }

  listTrainings() {
    return this.requestJson("/api/prompt-trainings");
  }

  getTraining(trainingId) {
    return this.requestJson("/api/prompt-trainings/" + encodeURIComponent(trainingId));
  }

  cancelTraining(trainingId) {
    return this.requestJson(
      "/api/prompt-trainings/" + encodeURIComponent(trainingId) + "/cancel",
      { method: "POST" }
    );
  }

  promoteTraining(trainingId) {
    return this.requestJson(
      "/api/prompt-trainings/" + encodeURIComponent(trainingId) + "/promote",
      { method: "POST" }
    );
  }

  subscribeTrainingEvents(trainingId, handlers = {}) {
    return this._subscribeJobEvents(
      "training",
      "/api/prompt-trainings/" + encodeURIComponent(trainingId) + "/events",
      handlers
    );
  }

  closeActiveStream() {
    if (this._activeEventSource) {
      this._activeEventSource.close();
      this._activeEventSource = null;
    }
  }

  subscribeRunEvents(runId, { onEvent, onError } = {}) {
    this.closeActiveStream();
    const es = new EventSource(
      this.baseUrl + "/api/runs/" + encodeURIComponent(runId) + "/events"
    );
    this._activeEventSource = es;

    es.onmessage = (msgEvent) => {
      let ev;
      try {
        ev = JSON.parse(msgEvent.data);
      } catch (_err) {
        return;
      }
      if (onEvent) onEvent(ev);
    };

    es.onerror = () => {
      if (this._activeEventSource === es && onError) {
        onError();
      }
    };

    return es;
  }
}
