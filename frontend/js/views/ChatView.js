import {
  STATUS_LABELS,
  VERDICT_LABELS,
  badgeClassForVerdict,
  byId,
  el,
} from "../dom.js";

export class ChatView {
  constructor(store, { onSubmitQuestion } = {}) {
    this.store = store;
    this.onSubmitQuestion = onSubmitQuestion;
    this.els = {
      activeSessionMeta: byId("active-session-meta"),
      chatThread: byId("chat-thread"),
      askForm: byId("ask-form"),
      questionInput: byId("question-input"),
      askSubmitBtn: byId("ask-submit-btn"),
    };

    this._bindEvents();
    this.store.subscribe(
      () => this.renderSessionMeta(),
      ["sessions", "selection"]
    );
    this.store.subscribe(() => this.renderBusy(), "busy");
  }

  _bindEvents() {
    this.els.askForm.addEventListener("submit", (evt) => {
      evt.preventDefault();
      const sess = this.store.getSelectedSession();
      const question = this.els.questionInput.value.trim();
      if (!sess || !question) return;

      this.appendMessage(
        "工程師提問 · " + sess.asset_code,
        question,
        "msg-user"
      );
      if (this.onSubmitQuestion) {
        this.onSubmitQuestion(sess, question);
      }
    });
  }

  renderSessionMeta() {
    const sess = this.store.getSelectedSession();
    if (!sess) {
      this.els.activeSessionMeta.textContent = "尚未選擇批次";
      return;
    }
    this.els.activeSessionMeta.textContent =
      sess.asset_code +
      " · " +
      sess.process_type +
      " · " +
      (STATUS_LABELS[sess.status] || sess.status);
  }

  renderBusy() {
    this.els.askSubmitBtn.disabled =
      this.store.isRunning || !this.store.selectedSessionId;
  }

  appendMessage(roleLabel, bodyText, kind, verdict) {
    const box = el("div", "msg " + kind);
    const head = el("div", "msg-head");
    head.appendChild(el("span", "msg-role", roleLabel));
    if (verdict) {
      const label = (VERDICT_LABELS[verdict] || verdict) + " (" + verdict + ")";
      head.appendChild(el("span", badgeClassForVerdict(verdict), label));
    }
    box.appendChild(head);
    box.appendChild(el("p", "msg-body", bodyText));
    this.els.chatThread.appendChild(box);
    this.els.chatThread.scrollTop = this.els.chatThread.scrollHeight;
    return box;
  }

  appendSystemMessage(text, isError) {
    return this.appendMessage(
      isError ? "系統錯誤" : "系統訊息",
      text,
      isError ? "msg-error" : "msg-system"
    );
  }

  createRunLogBox(title) {
    const box = el("div", "msg msg-system");
    const head = el("div", "msg-head");
    head.appendChild(el("span", "msg-role", title));
    box.appendChild(head);
    const log = el("div", "msg-events");
    box.appendChild(log);
    this.els.chatThread.appendChild(box);
    this.els.chatThread.scrollTop = this.els.chatThread.scrollHeight;
    return {
      addLine: (line) => {
        log.appendChild(el("div", "", line));
        this.els.chatThread.scrollTop = this.els.chatThread.scrollHeight;
      },
    };
  }
}
