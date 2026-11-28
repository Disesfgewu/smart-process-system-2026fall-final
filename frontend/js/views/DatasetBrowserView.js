import { byId, el, setFeedback } from "../dom.js";

export const SPLIT_LABELS = Object.freeze({
  train: "train（良品參考）",
  dev: "dev（訓練用）",
  holdout: "holdout（最終評分）",
});

export const SAMPLE_LABELS = Object.freeze({
  good: "良品",
  defect: "瑕疵",
});

export const ANOMALY_LABELS = Object.freeze({
  none: "無異常",
  logical: "邏輯異常",
  structural: "結構異常",
});

function badgeClassForSplit(split) {
  if (split === "dev") return "badge badge-primary";
  if (split === "holdout") return "badge badge-warn";
  return "badge";
}

function fillSelect(select, options, value) {
  const nodes = options.map(([val, text]) => {
    const opt = document.createElement("option");
    opt.value = val;
    opt.textContent = text;
    return opt;
  });
  select.replaceChildren(...nodes);
  select.value = value;
}

export class DatasetBrowserView {
  constructor(
    store,
    { imageUrl, onDatasetChange, onFiltersChange, onPageChange, onImport } = {}
  ) {
    this.store = store;
    this.imageUrl = imageUrl;
    this.onDatasetChange = onDatasetChange;
    this.onFiltersChange = onFiltersChange;
    this.onPageChange = onPageChange;
    this.onImport = onImport;
    this.els = {
      datasetSelect: byId("dataset-select"),
      summary: byId("dataset-summary"),
      filterCategory: byId("dataset-filter-category"),
      filterSplit: byId("dataset-filter-split"),
      filterLabel: byId("dataset-filter-label"),
      filterAnomaly: byId("dataset-filter-anomaly"),
      grid: byId("dataset-grid"),
      prevBtn: byId("dataset-prev-btn"),
      nextBtn: byId("dataset-next-btn"),
      pageInfo: byId("dataset-page-info"),
      feedback: byId("dataset-feedback"),
      lightbox: byId("dataset-lightbox"),
      lightboxTitle: byId("dataset-lightbox-title"),
      lightboxImg: byId("dataset-lightbox-img"),
      lightboxMeta: byId("dataset-lightbox-meta"),
      lightboxPath: byId("dataset-lightbox-path"),
      lightboxClose: byId("dataset-lightbox-close"),
      importBtn: byId("dataset-import-btn"),
      importFeedback: byId("dataset-import-feedback"),
    };
    this._bindEvents();
    this.store.subscribe(() => {
      this.renderDatasetSelect();
      this.renderSummary();
      this.renderFilters();
    }, "datasets");
    this.store.subscribe(() => this.renderFilters(), "datasetFilters");
    this.store.subscribe(() => this.renderGrid(), "datasetPage");
    this.store.subscribe(() => this.renderLightbox(), "datasetLightbox");
  }

  _bindEvents() {
    this.els.datasetSelect.addEventListener("change", () => {
      if (this.onDatasetChange) this.onDatasetChange(this.els.datasetSelect.value);
    });
    const filterInputs = [
      ["category", this.els.filterCategory],
      ["split", this.els.filterSplit],
      ["label", this.els.filterLabel],
      ["anomaly_kind", this.els.filterAnomaly],
    ];
    for (const [key, select] of filterInputs) {
      select.addEventListener("change", () => {
        this.store.setDatasetFilter(key, select.value);
        if (this.onFiltersChange) this.onFiltersChange();
      });
    }
    this.els.prevBtn.addEventListener("click", () => this._shiftPage(-1));
    this.els.nextBtn.addEventListener("click", () => this._shiftPage(1));
    this.els.lightboxClose.addEventListener("click", () =>
      this.store.setDatasetSelectedSample(null)
    );
    this.els.lightbox.addEventListener("click", (evt) => {
      if (evt.target === this.els.lightbox) this.store.setDatasetSelectedSample(null);
    });
    document.addEventListener("keydown", (evt) => {
      if (evt.key === "Escape" && this.store.datasetSelectedSample) {
        this.store.setDatasetSelectedSample(null);
      }
    });
    this.els.importBtn.addEventListener("click", () => {
      const sample = this.store.datasetSelectedSample;
      if (sample) this._import(sample, this.els.importBtn, this.els.importFeedback);
    });
  }

  _shiftPage(direction) {
    const { offset, limit, total } = this.store.datasetPage;
    const next = offset + direction * limit;
    if (next < 0 || next >= total) return;
    if (this.onPageChange) this.onPageChange(next);
  }

  async _import(sample, button, feedbackNode) {
    if (!this.onImport) return;
    button.disabled = true;
    setFeedback(feedbackNode, "匯入中…");
    try {
      const created = await this.onImport(sample);
      setFeedback(feedbackNode, "已匯入：" + created.asset_code, "ok");
      this.store.setDatasetSelectedSample(null);
    } catch (err) {
      setFeedback(feedbackNode, "匯入失敗：" + err.message, "err");
    } finally {
      button.disabled = false;
    }
  }

  setFeedback(text, tone = "") {
    setFeedback(this.els.feedback, text, tone);
  }

  renderDatasetSelect() {
    fillSelect(
      this.els.datasetSelect,
      this.store.datasets.map((d) => [d.name, d.name + "（" + d.total + "）"]),
      this.store.datasetName || ""
    );
  }

  renderSummary() {
    const summary = this.store.getActiveDataset();
    if (!summary) {
      this.els.summary.replaceChildren(el("div", "empty-note", "尚未找到本機資料集"));
      return;
    }
    const boxes = [["總樣本數", String(summary.total)]];
    for (const [category, count] of Object.entries(summary.by_category)) {
      boxes.push([category, String(count)]);
    }
    for (const split of ["train", "dev", "holdout"]) {
      const counts = summary.by_split_label[split] || {};
      boxes.push([
        SPLIT_LABELS[split],
        (summary.by_split[split] || 0) +
          "（良品 " +
          (counts.good || 0) +
          "／瑕疵 " +
          (counts.defect || 0) +
          "）",
      ]);
    }
    for (const [kind, count] of Object.entries(summary.by_anomaly_kind)) {
      boxes.push([ANOMALY_LABELS[kind] || kind, String(count)]);
    }
    boxes.push(["已在 seed 切片", String(summary.in_seed_slice)]);
    this.els.summary.replaceChildren(
      ...boxes.map(([label, val]) => {
        const box = el("div", "metric-box");
        box.appendChild(el("span", "metric-label", label));
        box.appendChild(el("span", "metric-val", val));
        return box;
      })
    );
  }

  renderFilters() {
    const summary = this.store.getActiveDataset();
    const f = this.store.datasetFilters;
    const categories = summary ? summary.categories : [];
    fillSelect(
      this.els.filterCategory,
      [["", "全部類別"], ...categories.map((c) => [c, c])],
      f.category
    );
    fillSelect(
      this.els.filterSplit,
      [["", "全部切分"], ...Object.entries(SPLIT_LABELS)],
      f.split
    );
    fillSelect(
      this.els.filterLabel,
      [["", "全部標籤"], ...Object.entries(SAMPLE_LABELS)],
      f.label
    );
    fillSelect(
      this.els.filterAnomaly,
      [["", "全部異常類型"], ...Object.entries(ANOMALY_LABELS)],
      f.anomaly_kind
    );
  }

  _tags(sample) {
    const tags = [
      el("span", badgeClassForSplit(sample.split), sample.split),
      el(
        "span",
        sample.label === "defect" ? "badge badge-danger" : "badge badge-teal",
        SAMPLE_LABELS[sample.label] || sample.label
      ),
    ];
    if (sample.anomaly_kind !== "none") {
      tags.push(el("span", "badge", ANOMALY_LABELS[sample.anomaly_kind] || sample.anomaly_kind));
    }
    if (sample.in_seed_slice) {
      tags.push(el("span", "badge badge-warn", "seed 切片"));
    }
    return tags;
  }

  renderGrid() {
    const { items, total, limit, offset } = this.store.datasetPage;
    const name = this.store.datasetName;
    const start = total === 0 ? 0 : offset + 1;
    const end = Math.min(offset + limit, total);
    this.els.pageInfo.textContent = start + "–" + end + " / " + total;
    this.els.prevBtn.disabled = offset <= 0;
    this.els.nextBtn.disabled = offset + limit >= total;

    if (!items.length) {
      this.els.grid.replaceChildren(el("div", "empty-note", "沒有符合篩選條件的樣本"));
      return;
    }

    const cards = items.map((sample) => {
      const card = el("div", "dataset-card");
      const thumbBtn = el("button", "dataset-thumb-btn");
      thumbBtn.type = "button";
      thumbBtn.title = "點選放大";
      const img = el("img");
      img.loading = "lazy";
      img.alt = sample.sample_id;
      img.src = this.imageUrl(name, sample.sample_id, "thumb");
      thumbBtn.appendChild(img);
      thumbBtn.addEventListener("click", () => this.store.setDatasetSelectedSample(sample));

      const tags = el("div", "dataset-tags");
      tags.replaceChildren(...this._tags(sample));

      const importBtn = el("button", "btn btn-sm", "匯入為待測");
      importBtn.type = "button";
      importBtn.addEventListener("click", () =>
        this._import(sample, importBtn, this.els.feedback)
      );

      card.appendChild(thumbBtn);
      card.appendChild(el("div", "dataset-card-id", sample.sample_id));
      card.appendChild(tags);
      card.appendChild(importBtn);
      return card;
    });
    this.els.grid.replaceChildren(...cards);
  }

  renderLightbox() {
    const sample = this.store.datasetSelectedSample;
    if (!sample) {
      this.els.lightbox.hidden = true;
      this.els.lightboxImg.removeAttribute("src");
      return;
    }
    this.els.lightboxTitle.textContent = sample.category + " · " + sample.sample_id;
    this.els.lightboxImg.src = this.imageUrl(sample.dataset, sample.sample_id, "original");
    this.els.lightboxImg.alt = sample.sample_id;
    this.els.lightboxMeta.replaceChildren(...this._tags(sample));
    this.els.lightboxPath.textContent = sample.relative_path;
    setFeedback(this.els.importFeedback, "");
    this.els.lightbox.hidden = false;
    this.els.lightboxClose.focus();
  }
}
