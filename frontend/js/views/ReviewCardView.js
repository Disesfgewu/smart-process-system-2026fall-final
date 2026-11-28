import {
  badgeClassForRisk,
  byId,
  el,
  formatNum,
  setFeedback,
} from "../dom.js";

export function computeLineDiff(oldText, newText) {
  const a = String(oldText).replace(/\r\n/g, "\n").split("\n");
  const b = String(newText).replace(/\r\n/g, "\n").split("\n");
  const m = a.length;
  const n = b.length;
  if (m * n > 200000) {
    return [
      ...a.map((line) => ({ type: "del", text: line })),
      ...b.map((line) => ({ type: "add", text: line })),
    ];
  }

  const dp = Array.from({ length: m + 1 }, () => new Uint32Array(n + 1));
  for (let i = m - 1; i >= 0; i -= 1) {
    for (let j = n - 1; j >= 0; j -= 1) {
      if (a[i] === b[j]) {
        dp[i][j] = dp[i + 1][j + 1] + 1;
      } else {
        dp[i][j] = dp[i + 1][j] >= dp[i][j + 1] ? dp[i + 1][j] : dp[i][j + 1];
      }
    }
  }

  const ops = [];
  let i = 0;
  let j = 0;
  while (i < m && j < n) {
    if (a[i] === b[j]) {
      ops.push({ type: "ctx", text: a[i] });
      i += 1;
      j += 1;
    } else if (dp[i + 1][j] >= dp[i][j + 1]) {
      ops.push({ type: "del", text: a[i] });
      i += 1;
    } else {
      ops.push({ type: "add", text: b[j] });
      j += 1;
    }
  }
  while (i < m) {
    ops.push({ type: "del", text: a[i] });
    i += 1;
  }
  while (j < n) {
    ops.push({ type: "add", text: b[j] });
    j += 1;
  }
  return ops;
}

export class ReviewCardView {
  constructor(store, { onSubmitApproval } = {}) {
    this.store = store;
    this.onSubmitApproval = onSubmitApproval;
    this.els = {
      approvalCard: byId("approval-card"),
      approvalTitle: byId("approval-title"),
      approvalMeta: byId("approval-meta"),
      approvalRiskBadge: byId("approval-risk-badge"),
      approvalTicketSection: byId("approval-ticket-section"),
      approvalTicketSummary: byId("approval-ticket-summary"),
      approvalSkillSection: byId("approval-skill-section"),
      approvalCpScore: byId("approval-cp-score"),
      approvalTokensBefore: byId("approval-tokens-before"),
      approvalTokensAfter: byId("approval-tokens-after"),
      approvalRiskLevel: byId("approval-risk-level"),
      approvalFindings: byId("approval-findings"),
      approvalMdLabel: byId("approval-md-label"),
      approvalDiffStats: byId("approval-diff-stats"),
      approvalRuleMd: byId("approval-rule-md"),
      approvalDiffView: byId("approval-diff-view"),
      approveBtn: byId("approve-btn"),
      rejectBtn: byId("reject-btn"),
      approvalFeedback: byId("approval-feedback"),
    };

    this.els.approveBtn.addEventListener("click", () => this.submitApproval(true));
    this.els.rejectBtn.addEventListener("click", () => this.submitApproval(false));
  }

  hide() {
    this.els.approvalCard.classList.add("hidden");
  }

  renderSkillDiff(previousMd, ruleMd) {
    const ops = computeLineDiff(previousMd, ruleMd);
    let added = 0;
    let removed = 0;
    const nodes = ops.map((op) => {
      if (op.type === "add") {
        added += 1;
        return el("div", "diff-line diff-add", "+ " + op.text);
      }
      if (op.type === "del") {
        removed += 1;
        return el("div", "diff-line diff-del", "- " + op.text);
      }
      return el("div", "diff-line diff-ctx", "  " + op.text);
    });
    this.els.approvalDiffView.replaceChildren(...nodes);
    this.els.approvalDiffStats.textContent = "+" + added + " / -" + removed + " 行";
  }

  _renderTicketApproval(payload) {
    this.els.approvalTitle.textContent = "L2 人工安全審核卡 — 開立維修工單";
    this.els.approvalMeta.textContent =
      "tool: " +
      (payload.tool || "open_maintenance_ticket") +
      " · kind: maintenance_ticket";
    this.els.approvalSkillSection.classList.add("hidden");
    this.els.approvalTicketSection.classList.remove("hidden");
    this.els.approvalTicketSummary.textContent = payload.summary || "";
    this.els.approveBtn.textContent = "核准開立工單";
    this.els.rejectBtn.textContent = "拒絕開立";
  }

  _renderSkillApproval(payload, riskLevel) {
    const report = payload.report || {};
    const ruleMd = payload.rule_md || "";
    const hasPrev = typeof payload.previous_md === "string";

    this.els.approvalTitle.textContent = "L2 人工安全審核卡 — 發佈技能";
    this.els.approvalMeta.textContent =
      "tool: " +
      (payload.tool || "distill_and_publish_skill") +
      (payload.summary ? " · " + payload.summary : "");
    this.els.approvalTicketSection.classList.add("hidden");
    this.els.approvalSkillSection.classList.remove("hidden");
    this.els.approvalCpScore.textContent = formatNum(report.cp_score, 2);
    this.els.approvalTokensBefore.textContent = String(report.tokens_before ?? "-");
    this.els.approvalTokensAfter.textContent = String(report.tokens_after ?? "-");
    this.els.approvalRiskLevel.textContent = report.risk_level || riskLevel;

    const findings = Array.isArray(report.findings) ? report.findings : [];
    if (findings.length === 0) {
      this.els.approvalFindings.replaceChildren(
        el("div", "panel-meta", "無安全風險發現")
      );
    } else {
      const ul = el("ul", "findings-list");
      for (const f of findings) {
        ul.appendChild(
          el("li", "", "[" + (f.rule || "rule") + "] " + (f.excerpt || ""))
        );
      }
      this.els.approvalFindings.replaceChildren(ul);
    }

    if (hasPrev) {
      this.els.approvalMdLabel.textContent = "SKILL.md 版本差異（與現行版比對）";
      this.els.approvalRuleMd.classList.add("hidden");
      this.els.approvalDiffView.classList.remove("hidden");
      this.renderSkillDiff(payload.previous_md, ruleMd);
    } else {
      this.els.approvalMdLabel.textContent = "待發佈 SKILL.md（rule_md）";
      this.els.approvalDiffStats.textContent = "首次發佈全文";
      this.els.approvalDiffView.classList.add("hidden");
      this.els.approvalRuleMd.classList.remove("hidden");
      this.els.approvalRuleMd.textContent = ruleMd;
    }

    this.els.approveBtn.textContent = "核准並發佈";
    this.els.rejectBtn.textContent = "拒絕發佈";
  }

  show(payload) {
    const approvalId = payload.approval_id;
    const kind = payload.kind || "publish_skill";
    const riskLevel =
      payload.risk_level || (payload.report && payload.report.risk_level) || "L2";

    this.store.setPendingApproval(approvalId, kind);
    this.els.approvalCard.classList.remove("hidden");
    this.els.approvalRiskBadge.className = badgeClassForRisk(riskLevel);
    this.els.approvalRiskBadge.textContent = riskLevel;

    if (kind === "maintenance_ticket") {
      this._renderTicketApproval(payload);
    } else {
      this._renderSkillApproval(payload, riskLevel);
    }

    this.els.approveBtn.disabled = false;
    this.els.rejectBtn.disabled = false;
    setFeedback(
      this.els.approvalFeedback,
      "等待工程師核准或拒絕（approval_id: " + approvalId + "）"
    );
    this.els.approvalCard.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  resolve(approved) {
    this.els.approveBtn.disabled = true;
    this.els.rejectBtn.disabled = true;
    this.store.clearPendingApproval();
    setFeedback(
      this.els.approvalFeedback,
      approved ? "審核結果：核准通過" : "審核結果：已拒絕或逾時",
      approved ? "ok" : "err"
    );
  }

  async submitApproval(approved) {
    const approvalId = this.store.pendingApprovalId;
    const kind = this.store.pendingApprovalKind;
    if (!approvalId) return;

    this.els.approveBtn.disabled = true;
    this.els.rejectBtn.disabled = true;
    setFeedback(
      this.els.approvalFeedback,
      approved ? "送出核准中…" : "送出拒絕中…"
    );

    try {
      await this.onSubmitApproval(approvalId, approved);
      const text =
        kind === "maintenance_ticket"
          ? approved
            ? "已送出核准，等待 MCP 開立維修工單…"
            : "已拒絕開立維修工單"
          : approved
            ? "已送出核准，等待 MCP 發佈完成…"
            : "已拒絕發佈";
      setFeedback(this.els.approvalFeedback, text, approved ? "ok" : "err");
      this.store.clearPendingApproval();
    } catch (err) {
      setFeedback(
        this.els.approvalFeedback,
        "送出審核失敗：" + err.message,
        "err"
      );
    }
  }
}
