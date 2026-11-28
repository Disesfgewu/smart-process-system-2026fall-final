import {
  VERDICT_LABELS,
  badgeClassForVerdict,
  byId,
  setFeedback,
} from "../dom.js";

export class TicketPanelView {
  constructor(store, { onSubmitTicket } = {}) {
    this.store = store;
    this.onSubmitTicket = onSubmitTicket;
    this._prefilledKey = null;
    this.els = {
      ticketPanel: byId("ticket-panel"),
      ticketVerdictBadge: byId("ticket-verdict-badge"),
      ticketForm: byId("ticket-form"),
      ticketSummary: byId("ticket-summary"),
      ticketSubmitBtn: byId("ticket-submit-btn"),
      ticketFeedback: byId("ticket-feedback"),
    };

    this._bindEvents();
    this.store.subscribe(() => this.render(), ["selection", "evidence"]);
    this.store.subscribe(() => this.renderBusy(), "busy");
  }

  _bindEvents() {
    this.els.ticketForm.addEventListener("submit", (evt) => {
      evt.preventDefault();
      const sess = this.store.getSelectedSession();
      const summary = this.els.ticketSummary.value.trim();
      if (!sess || !summary) return;

      this.setFeedback("送出維修工單申請…");
      if (this.onSubmitTicket) {
        this.onSubmitTicket(sess, summary);
      }
    });
  }

  render() {
    const sess = this.store.getSelectedSession();
    const view = this.store.viewedResult();
    const verdict = view.verdict;
    const canOpenTicket =
      Boolean(sess) &&
      (verdict === "suspected" || verdict === "defect_confirmed");

    if (!canOpenTicket) {
      this.els.ticketPanel.classList.add("hidden");
      return;
    }

    this.els.ticketPanel.classList.remove("hidden");
    this.els.ticketVerdictBadge.className = badgeClassForVerdict(verdict);
    this.els.ticketVerdictBadge.textContent =
      (VERDICT_LABELS[verdict] || verdict) + " (" + verdict + ")";

    const key = sess.session_id + ":" + verdict;
    if (this._prefilledKey !== key) {
      this._prefilledKey = key;
      const zh = VERDICT_LABELS[verdict] || verdict;
      this.els.ticketSummary.value =
        "[" +
        sess.asset_code +
        "] 檢驗判定為" +
        zh +
        "（" +
        verdict +
        "），請安排現場設備檢修。";
      this.setFeedback("");
    }
  }

  renderBusy() {
    this.els.ticketSubmitBtn.disabled =
      this.store.isRunning || !this.store.selectedSessionId;
  }

  setFeedback(text, tone = "") {
    setFeedback(this.els.ticketFeedback, text, tone);
  }
}
