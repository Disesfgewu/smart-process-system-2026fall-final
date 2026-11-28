import { byId } from "../dom.js";

export class HeaderView {
  constructor(store, { onRefreshAll } = {}) {
    this.store = store;
    this.onRefreshAll = onRefreshAll;
    this.els = {
      globalStatus: byId("global-status"),
      refreshAllBtn: byId("refresh-all-btn"),
    };

    this.els.refreshAllBtn.addEventListener("click", () => {
      if (this.onRefreshAll) this.onRefreshAll();
    });

    this.store.subscribe(() => this.renderStatus(), "status");
  }

  renderStatus() {
    const { label, kind } = this.store.globalStatus;
    this.els.globalStatus.textContent = label;
    this.els.globalStatus.className = "status-pill" + (kind ? " " + kind : "");
  }
}
