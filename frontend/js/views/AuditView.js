import { badgeClassForRisk, buildTable, byId, el, formatTime } from "../dom.js";

export class AuditView {
  constructor(store, { onScopeChange } = {}) {
    this.store = store;
    this.onScopeChange = onScopeChange;
    this.els = {
      auditScopeSession: byId("audit-scope-session"),
      auditScopeAll: byId("audit-scope-all"),
      auditLogsContainer: byId("audit-logs-container"),
    };

    this.els.auditScopeSession.addEventListener("click", () => {
      this.store.setAuditScope("session");
      if (this.onScopeChange) this.onScopeChange("session");
    });

    this.els.auditScopeAll.addEventListener("click", () => {
      this.store.setAuditScope("all");
      if (this.onScopeChange) this.onScopeChange("all");
    });

    this.store.subscribe(() => this.renderScopeTabs(), "auditScope");
    this.store.subscribe(() => this.render(), "audit");
  }

  renderScopeTabs() {
    const isSession = this.store.auditScope === "session";
    this.els.auditScopeSession.classList.toggle("active", isSession);
    this.els.auditScopeAll.classList.toggle("active", !isSession);
  }

  render() {
    const logs = this.store.auditLogs;
    if (logs.length === 0) {
      this.els.auditLogsContainer.replaceChildren(
        el("div", "empty-note", "尚無稽核紀錄")
      );
      return;
    }

    const rows = logs.map((log) => {
      const tr = el("tr");
      tr.appendChild(el("td", "mono", formatTime(log.created_at)));
      const toolName = (log.tool_trace && log.tool_trace.tool) || "-";
      tr.appendChild(el("td", "mono", toolName));

      const riskTd = el("td");
      riskTd.appendChild(
        el("span", badgeClassForRisk(log.risk_level), log.risk_level)
      );
      tr.appendChild(riskTd);

      const appTd = el("td");
      if (log.approved === true) {
        appTd.appendChild(el("span", "badge badge-teal", "已核准"));
      } else if (log.approved === false) {
        appTd.appendChild(el("span", "badge badge-danger", "已拒絕"));
      } else {
        appTd.appendChild(el("span", "badge", "自動"));
      }
      tr.appendChild(appTd);
      tr.appendChild(el("td", "mono", log.router_backend));
      return tr;
    });

    const table = buildTable(
      ["時間", "工具（tool）", "風險等級", "核准狀態", "推理路由"],
      rows
    );
    this.els.auditLogsContainer.replaceChildren(table);
  }
}
