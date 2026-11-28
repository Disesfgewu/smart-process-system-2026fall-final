export class ApiClient {
  constructor(baseUrl = "") {
    this.baseUrl = baseUrl;
    this._activeEventSource = null;
    this._batchEventSource = null;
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

  closeBatchStream() {
    if (this._batchEventSource) {
      this._batchEventSource.close();
      this._batchEventSource = null;
    }
  }

  subscribeBatchEvents(batchId, { onEvent, onError } = {}) {
    this.closeBatchStream();
    const es = new EventSource(
      this.baseUrl + "/api/batches/" + encodeURIComponent(batchId) + "/events"
    );
    this._batchEventSource = es;
    es.onmessage = (msgEvent) => {
      let ev;
      try {
        ev = JSON.parse(msgEvent.data);
      } catch (_err) {
        return;
      }
      if (onEvent) onEvent(ev);
      if (ev.type === "finished") this.closeBatchStream();
    };
    es.onerror = () => {
      if (this._batchEventSource === es) {
        this.closeBatchStream();
        if (onError) onError();
      }
    };
    return es;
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
