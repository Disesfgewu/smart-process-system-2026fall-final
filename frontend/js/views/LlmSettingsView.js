import { byId, el, setFeedback } from "../dom.js";

/**
 * LLM provider / model / effort settings panel (opened from the header).
 * Only names from GET /api/llm can be chosen; the backend rejects anything else.
 */
export class LlmSettingsView {
  constructor(store, { onSave } = {}) {
    this.store = store;
    this.onSave = onSave;
    this.draft = null;
    this.message = null;
    this.saving = false;
    this.els = {
      toggle: byId("llm-settings-btn"),
      panel: byId("llm-settings-panel"),
    };

    this.els.toggle.addEventListener("click", () => this.toggle());
    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape" && !this.els.panel.hidden) this.close();
    });
    this.store.subscribe(() => {
      if (!this.els.panel.hidden) this.render();
    }, "llm");
  }

  toggle() {
    if (this.els.panel.hidden) this.open();
    else this.close();
  }

  open() {
    const sel = this.store.llmOptions && this.store.llmOptions.selection;
    this.draft = sel ? { ...sel } : null;
    this.message = null;
    this.els.panel.hidden = false;
    this.els.toggle.setAttribute("aria-expanded", "true");
    this.render();
  }

  close() {
    this.els.panel.hidden = true;
    this.els.toggle.setAttribute("aria-expanded", "false");
  }

  _provider(name) {
    const opts = this.store.llmOptions;
    return (opts && opts.providers.find((p) => p.name === name)) || null;
  }

  _select(id, labelText, items, value, onChange) {
    const field = el("div", "field");
    const label = el("label", "", labelText);
    label.htmlFor = id;
    const select = el("select");
    select.id = id;
    for (const item of items) {
      const option = el("option", "", item.label);
      option.value = item.value;
      option.disabled = Boolean(item.disabled);
      option.selected = item.value === value;
      select.appendChild(option);
    }
    select.addEventListener("change", () => onChange(select.value));
    field.append(label, select);
    return field;
  }

  _modelItems(provider, role) {
    return provider.models
      .filter((m) => m.roles.includes(role))
      .map((m) => ({ value: m.name, label: m.label + "（" + m.name + "）" }));
  }

  /** Efforts both chosen models support (each model lists its own). */
  _effortsFor(provider, draft) {
    const efforts = (name) => {
      const model = provider.models.find((m) => m.name === name);
      return model ? model.efforts : [];
    };
    const simple = efforts(draft.simple_model);
    return efforts(draft.complex_model).filter((e) => simple.includes(e));
  }

  /** Change one model; keep the effort if both models still support it. */
  _setModel(provider, field, name) {
    const next = { ...this.draft, [field]: name };
    const efforts = this._effortsFor(provider, next);
    if (!efforts.includes(next.effort)) {
      next.effort = efforts.includes(provider.default.effort)
        ? provider.default.effort
        : efforts[efforts.length - 1] || next.effort;
    }
    this.draft = next;
    this.render();
  }

  async save() {
    if (!this.onSave || !this.draft || this.saving) return;
    this.saving = true;
    this.message = null;
    this.render();
    try {
      await this.onSave({ ...this.draft });
      const sel = this.store.llmOptions && this.store.llmOptions.selection;
      if (sel) this.draft = { ...sel };
      this.message = { text: "已切換，下一次呼叫起生效。", tone: "ok" };
    } catch (err) {
      this.message = { text: "儲存失敗：" + err.message, tone: "err" };
    } finally {
      this.saving = false;
      if (!this.els.panel.hidden) this.render();
    }
  }

  render() {
    const panel = this.els.panel;
    const opts = this.store.llmOptions;
    const title = el("h3", "llm-panel-title", "LLM 設定");
    const closeBtn = el("button", "btn btn-sm", "關閉");
    closeBtn.type = "button";
    closeBtn.addEventListener("click", () => this.close());
    const head = el("div", "llm-panel-head");
    head.append(title, closeBtn);

    if (!opts) {
      panel.replaceChildren(head, el("p", "llm-panel-note", "載入 LLM 設定中…"));
      return;
    }
    if (opts.reasoner_mode !== "llm" || !this.draft) {
      panel.replaceChildren(
        head,
        el(
          "p",
          "llm-panel-note",
          "目前使用規則推理器（EVOSKILL_REASONER=rule），不提供 LLM 切換；改為 llm 模式並重啟 API 後即可在此切換。"
        )
      );
      return;
    }

    const draft = this.draft;
    const provider = this._provider(draft.provider) || opts.providers[0];
    const providerItems = opts.providers.map((p) => ({
      value: p.name,
      label: p.label + (p.available ? "" : "（未安裝 CLI，不可用）"),
      disabled: !p.available && p.name !== draft.provider,
    }));

    const form = el("div", "form-grid llm-panel-form");
    form.append(
      this._select("llm-provider", "供應商", providerItems, draft.provider, (name) => {
        const next = this._provider(name);
        if (next) this.draft = { ...next.default };
        this.message = null;
        this.render();
      }),
      this._select(
        "llm-complex-model",
        "複雜任務模型",
        this._modelItems(provider, "complex"),
        draft.complex_model,
        (name) => this._setModel(provider, "complex_model", name)
      ),
      this._select(
        "llm-simple-model",
        "簡單任務模型",
        this._modelItems(provider, "simple"),
        draft.simple_model,
        (name) => this._setModel(provider, "simple_model", name)
      ),
      this._select(
        "llm-effort",
        "effort",
        this._effortsFor(provider, draft).map((e) => ({ value: e, label: e })),
        draft.effort,
        (effort) => {
          this.draft = { ...this.draft, effort };
        }
      )
    );

    const feedback = el("div", "feedback");
    const saveBtn = el("button", "btn btn-primary btn-sm", this.saving ? "儲存中…" : "儲存");
    saveBtn.type = "button";
    saveBtn.disabled = this.saving || !provider.available;
    if (!provider.available) {
      setFeedback(feedback, "此供應商的 CLI 未安裝，無法切換。", "err");
    } else if (this.message) {
      setFeedback(feedback, this.message.text, this.message.tone);
    }
    saveBtn.addEventListener("click", () => this.save());
    const actions = el("div", "form-actions");
    actions.append(saveBtn);

    panel.replaceChildren(head, form, actions, feedback);
  }
}
