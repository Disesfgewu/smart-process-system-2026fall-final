import {
  STATUS_LABELS,
  badgeClassForStatus,
  byId,
  el,
  setFeedback,
  storageUrl,
} from "../dom.js";

export class SessionListView {
  constructor(store, { onSelectSession, onUploadSession } = {}) {
    this.store = store;
    this.onSelectSession = onSelectSession;
    this.onUploadSession = onUploadSession;
    this.els = {
      processFilterTabs: byId("process-filter-tabs"),
      processTypeOptions: byId("process-type-options"),
      sessionList: byId("session-list"),
      uploadForm: byId("upload-form"),
      uploadCsv: byId("upload-csv"),
      uploadSubmitBtn: byId("upload-submit-btn"),
      uploadFeedback: byId("upload-feedback"),
    };

    this._bindEvents();
    this.store.subscribe(() => {
      this.renderProcessFilters();
      this.renderSessions();
    }, "sessions");
    this.store.subscribe(() => this.renderSessions(), "selection");
  }

  _bindEvents() {
    this.els.uploadForm.addEventListener("submit", async (evt) => {
      evt.preventDefault();
      this.els.uploadSubmitBtn.disabled = true;
      setFeedback(this.els.uploadFeedback, "上傳中…");

      try {
        const fd = new FormData(this.els.uploadForm);
        const csvInput = this.els.uploadCsv;
        if (csvInput && (!csvInput.files || csvInput.files.length === 0)) {
          fd.delete("telemetry_csv");
        }
        const created = await this.onUploadSession(fd);
        this.els.uploadForm.reset();
        setFeedback(
          this.els.uploadFeedback,
          "已建立批次：" + created.asset_code,
          "ok"
        );
      } catch (err) {
        setFeedback(
          this.els.uploadFeedback,
          "上傳失敗：" + err.message,
          "err"
        );
      } finally {
        this.els.uploadSubmitBtn.disabled = false;
      }
    });
  }

  renderProcessFilters() {
    const sessions = this.store.sessions;
    const filter = this.store.processFilter;
    const types = Array.from(new Set(sessions.map((s) => s.process_type))).sort();
    const tabs = [];

    const allBtn = el(
      "button",
      "tab-btn" + (filter === "all" ? " active" : ""),
      "全部 (" + sessions.length + ")"
    );
    allBtn.type = "button";
    allBtn.addEventListener("click", () => this.store.setProcessFilter("all"));
    tabs.push(allBtn);

    for (const pt of types) {
      const count = sessions.filter((s) => s.process_type === pt).length;
      const btn = el(
        "button",
        "tab-btn" + (filter === pt ? " active" : ""),
        pt + " (" + count + ")"
      );
      btn.type = "button";
      btn.addEventListener("click", () => this.store.setProcessFilter(pt));
      tabs.push(btn);
    }
    this.els.processFilterTabs.replaceChildren(...tabs);

    const optNodes = types.map((pt) => {
      const opt = document.createElement("option");
      opt.value = pt;
      return opt;
    });
    this.els.processTypeOptions.replaceChildren(...optNodes);
  }

  renderSessions() {
    const filter = this.store.processFilter;
    const selectedId = this.store.selectedSessionId;
    const filtered = this.store.sessions.filter(
      (s) => filter === "all" || s.process_type === filter
    );

    if (filtered.length === 0) {
      this.els.sessionList.replaceChildren(
        el("div", "empty-note", "資料庫中尚無待測批次")
      );
      return;
    }

    const nodes = filtered.map((sess) => {
      const isSelected = sess.session_id === selectedId;
      const btn = el(
        "button",
        "session-item" + (isSelected ? " selected" : "")
      );
      btn.type = "button";
      btn.setAttribute("role", "option");
      btn.setAttribute("aria-selected", String(isSelected));

      const img = el("img", "session-thumb");
      img.src = storageUrl(sess.image_uri);
      img.alt = sess.asset_code;
      img.loading = "lazy";

      const info = el("div", "session-info");
      info.appendChild(el("div", "session-code", sess.asset_code));

      const tags = el("div", "session-tags");
      tags.appendChild(el("span", "badge badge-primary", sess.process_type));
      tags.appendChild(
        el(
          "span",
          badgeClassForStatus(sess.status),
          STATUS_LABELS[sess.status] || sess.status
        )
      );
      info.appendChild(tags);

      btn.appendChild(img);
      btn.appendChild(info);
      btn.addEventListener("click", () => {
        if (this.onSelectSession) this.onSelectSession(sess.session_id);
      });
      return btn;
    });

    this.els.sessionList.replaceChildren(...nodes);
  }
}
