import { byId, el } from "../dom.js";

/**
 * Top-level tab switcher. Tabs are a registry of { id, label, panelId }; adding a tab
 * (e.g. batch tests, prompt training) only means adding an entry and its panel element.
 */
export class TabsView {
  constructor(store, { tabs = [], onActivate } = {}) {
    this.store = store;
    this.tabs = tabs;
    this.onActivate = onActivate;
    this.els = { nav: byId("app-tabs") };
    this.store.subscribe(() => this.render(), "tab");
  }

  activate(tabId) {
    if (!this.tabs.some((t) => t.id === tabId)) return;
    this.store.setActiveTab(tabId);
  }

  render() {
    const active = this.store.activeTab;
    const buttons = this.tabs.map((tab) => {
      const isActive = tab.id === active;
      const btn = el("button", "app-tab-btn" + (isActive ? " active" : ""), tab.label);
      btn.type = "button";
      btn.setAttribute("role", "tab");
      btn.setAttribute("aria-selected", String(isActive));
      btn.setAttribute("aria-controls", tab.panelId);
      btn.addEventListener("click", () => this.activate(tab.id));
      return btn;
    });
    this.els.nav.replaceChildren(...buttons);

    for (const tab of this.tabs) {
      const panel = byId(tab.panelId);
      if (panel) panel.hidden = tab.id !== active;
    }
    if (this.onActivate) this.onActivate(active);
  }
}
