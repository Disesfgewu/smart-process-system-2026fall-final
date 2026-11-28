import { byId } from "../dom.js";

export class HeaderView {
  constructor(store, { onRefreshAll } = {}) {
    this.store = store;
    this.onRefreshAll = onRefreshAll;
    this.els = {
      globalStatus: byId("global-status"),
      refreshAllBtn: byId("refresh-all-btn"),
      llmSummary: byId("llm-summary"),
    };

    this.els.refreshAllBtn.addEventListener("click", () => {
      if (this.onRefreshAll) this.onRefreshAll();
    });

    this.store.subscribe(() => this.renderStatus(), "status");
    this.store.subscribe(() => this.renderLlm(), "llm");
  }

  renderLlm() {
    const opts = this.store.llmOptions;
    let text = "LLM 設定";
    if (opts && opts.reasoner_mode !== "llm") {
      text = "規則推理（rule）";
    } else if (opts && opts.selection) {
      const sel = opts.selection;
      const provider = opts.providers.find((p) => p.name === sel.provider);
      // The model name the CLI actually receives (it may already carry the effort).
      const modelId = (opts.model_ids && opts.model_ids.complex) || sel.complex_model;
      text = (provider ? provider.label : sel.provider) + " · " + modelId + " · " + sel.effort;
    }
    this.els.llmSummary.textContent = text;
  }

  renderStatus() {
    const { label, kind } = this.store.globalStatus;
    this.els.globalStatus.textContent = label;
    this.els.globalStatus.className = "status-pill" + (kind ? " " + kind : "");
  }
}
