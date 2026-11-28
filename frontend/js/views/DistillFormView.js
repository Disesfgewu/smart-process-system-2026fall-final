import { byId, el, setFeedback, storageUrl } from "../dom.js";

export class DistillFormView {
  constructor(store, { onSubmitDistill } = {}) {
    this.store = store;
    this.onSubmitDistill = onSubmitDistill;
    this._currentBBox = null;
    this._isDrawingBBox = false;
    this._dragStart = null;

    this.els = {
      bboxSizeHint: byId("bbox-size-hint"),
      bboxStage: byId("bbox-stage"),
      bboxImage: byId("bbox-image"),
      bboxCanvas: byId("bbox-canvas"),
      bboxStatusText: byId("bbox-status-text"),
      bboxClearBtn: byId("bbox-clear-btn"),
      distillForm: byId("distill-form"),
      distillName: byId("distill-name"),
      distillDesc: byId("distill-desc"),
      distillRequires: byId("distill-requires"),
      bboxX1: byId("bbox-x1"),
      bboxY1: byId("bbox-y1"),
      bboxX2: byId("bbox-x2"),
      bboxY2: byId("bbox-y2"),
      distillSubmitBtn: byId("distill-submit-btn"),
      distillFeedback: byId("distill-feedback"),
    };

    this._bindEvents();
    this.store.subscribe(() => this._onSessionChanged(), "selection");
    this.store.subscribe(() => this.renderRequiresOptions(), "skills");
    this.store.subscribe(() => this.renderBusy(), "busy");
  }

  _bindEvents() {
    this.els.bboxImage.addEventListener("load", () => this.syncCanvasDimensions());
    window.addEventListener("resize", () => this.syncCanvasDimensions());

    this.els.bboxCanvas.addEventListener("pointerdown", (evt) => {
      const pt = this.pointerToImageCoords(evt);
      if (!pt) return;
      this._isDrawingBBox = true;
      this._dragStart = pt;
      this.els.bboxCanvas.setPointerCapture(evt.pointerId);
    });

    this.els.bboxCanvas.addEventListener("pointermove", (evt) => {
      if (!this._isDrawingBBox || !this._dragStart) return;
      const pt = this.pointerToImageCoords(evt);
      if (!pt) return;
      const x1 = Math.min(this._dragStart.x, pt.x);
      const y1 = Math.min(this._dragStart.y, pt.y);
      const x2 = Math.max(this._dragStart.x, pt.x);
      const y2 = Math.max(this._dragStart.y, pt.y);
      if (x2 > x1 && y2 > y1) {
        this.updateBBox({ x1, y1, x2, y2 });
      }
    });

    this.els.bboxCanvas.addEventListener("pointerup", (evt) => {
      if (!this._isDrawingBBox) return;
      this._isDrawingBBox = false;
      this._dragStart = null;
      if (this.els.bboxCanvas.hasPointerCapture(evt.pointerId)) {
        this.els.bboxCanvas.releasePointerCapture(evt.pointerId);
      }
    });

    for (const input of [
      this.els.bboxX1,
      this.els.bboxY1,
      this.els.bboxX2,
      this.els.bboxY2,
    ]) {
      input.addEventListener("input", () => this.syncBBoxFromInputs());
    }

    this.els.bboxClearBtn.addEventListener("click", () => this.clearBBox());

    this.els.distillForm.addEventListener("submit", (evt) => {
      evt.preventDefault();
      const sess = this.store.getSelectedSession();
      if (!sess) return;

      const defectName = this.els.distillName.value.trim();
      const description = this.els.distillDesc.value.trim();
      const x1 = Number.parseInt(this.els.bboxX1.value, 10);
      const y1 = Number.parseInt(this.els.bboxY1.value, 10);
      const x2 = Number.parseInt(this.els.bboxX2.value, 10);
      const y2 = Number.parseInt(this.els.bboxY2.value, 10);
      const requires = Array.from(
        this.els.distillRequires.querySelectorAll("input[type='checkbox']:checked")
      ).map((cb) => cb.value);

      if (![x1, y1, x2, y2].every(Number.isFinite) || x2 <= x1 || y2 <= y1) {
        this.setFeedback(
          "請先在影像上拖曳框選有效的瑕疵範圍（x2 > x1 且 y2 > y1）",
          "err"
        );
        return;
      }

      this.setFeedback("已送出蒸餾請求…");
      if (this.onSubmitDistill) {
        this.onSubmitDistill(sess, {
          defectName,
          description,
          bbox: { x1, y1, x2, y2 },
          requires,
        });
      }
    });
  }

  _onSessionChanged() {
    const sess = this.store.getSelectedSession();
    if (!sess) return;
    this.clearBBox();
    this.els.bboxImage.src = storageUrl(sess.image_uri);
    if (this.els.bboxImage.complete && this.els.bboxImage.naturalWidth) {
      this.syncCanvasDimensions();
    }
  }

  renderBusy() {
    this.els.distillSubmitBtn.disabled =
      this.store.isRunning || !this.store.selectedSessionId;
  }

  setFeedback(text, tone = "") {
    setFeedback(this.els.distillFeedback, text, tone);
  }

  syncCanvasDimensions() {
    const w = this.els.bboxImage.clientWidth;
    const h = this.els.bboxImage.clientHeight;
    if (w > 0 && h > 0) {
      this.els.bboxCanvas.width = w;
      this.els.bboxCanvas.height = h;
      this.els.bboxSizeHint.textContent =
        "原始解析度 " +
        this.els.bboxImage.naturalWidth +
        " × " +
        this.els.bboxImage.naturalHeight +
        " px（拖曳框選）";
      this.redrawBBox();
    }
  }

  redrawBBox() {
    const ctx = this.els.bboxCanvas.getContext("2d");
    if (!ctx) return;
    ctx.clearRect(0, 0, this.els.bboxCanvas.width, this.els.bboxCanvas.height);

    const bbox = this._currentBBox;
    const natW = this.els.bboxImage.naturalWidth;
    const natH = this.els.bboxImage.naturalHeight;
    if (!bbox || !natW || !natH) return;

    const sx = this.els.bboxCanvas.width / natW;
    const sy = this.els.bboxCanvas.height / natH;
    const x = bbox.x1 * sx;
    const y = bbox.y1 * sy;
    const w = (bbox.x2 - bbox.x1) * sx;
    const h = (bbox.y2 - bbox.y1) * sy;

    ctx.fillStyle = "rgba(13, 148, 136, 0.16)";
    ctx.fillRect(x, y, w, h);
    ctx.strokeStyle = "#0D9488";
    ctx.lineWidth = 2;
    ctx.strokeRect(x, y, w, h);
  }

  updateBBox(bbox) {
    this._currentBBox = bbox;
    if (bbox) {
      this.els.bboxX1.value = String(bbox.x1);
      this.els.bboxY1.value = String(bbox.y1);
      this.els.bboxX2.value = String(bbox.x2);
      this.els.bboxY2.value = String(bbox.y2);
      this.els.bboxStatusText.textContent =
        "已框選 (" +
        bbox.x1 +
        ", " +
        bbox.y1 +
        ") → (" +
        bbox.x2 +
        ", " +
        bbox.y2 +
        ")，尺寸 " +
        (bbox.x2 - bbox.x1) +
        "×" +
        (bbox.y2 - bbox.y1) +
        " px";
    } else {
      this.els.bboxX1.value = "";
      this.els.bboxY1.value = "";
      this.els.bboxX2.value = "";
      this.els.bboxY2.value = "";
      this.els.bboxStatusText.textContent = "尚未框選";
    }
    this.redrawBBox();
  }

  clearBBox() {
    this._isDrawingBBox = false;
    this._dragStart = null;
    this.updateBBox(null);
  }

  pointerToImageCoords(evt) {
    const rect = this.els.bboxCanvas.getBoundingClientRect();
    const natW = this.els.bboxImage.naturalWidth;
    const natH = this.els.bboxImage.naturalHeight;
    if (!rect.width || !rect.height || !natW || !natH) return null;
    const relX = Math.max(0, Math.min(1, (evt.clientX - rect.left) / rect.width));
    const relY = Math.max(0, Math.min(1, (evt.clientY - rect.top) / rect.height));
    return {
      x: Math.round(relX * natW),
      y: Math.round(relY * natH),
    };
  }

  syncBBoxFromInputs() {
    const x1 = Number.parseInt(this.els.bboxX1.value, 10);
    const y1 = Number.parseInt(this.els.bboxY1.value, 10);
    const x2 = Number.parseInt(this.els.bboxX2.value, 10);
    const y2 = Number.parseInt(this.els.bboxY2.value, 10);
    if (
      [x1, y1, x2, y2].every(Number.isFinite) &&
      x1 >= 0 &&
      y1 >= 0 &&
      x2 > x1 &&
      y2 > y1
    ) {
      this._currentBBox = { x1, y1, x2, y2 };
      this.els.bboxStatusText.textContent =
        "已框選 (" + x1 + ", " + y1 + ") → (" + x2 + ", " + y2 + ")";
      this.redrawBBox();
    }
  }

  renderRequiresOptions() {
    const previouslyChecked = new Set(
      Array.from(
        this.els.distillRequires.querySelectorAll("input[type='checkbox']:checked")
      ).map((input) => input.value)
    );
    const shouldPrecheckDefault = previouslyChecked.size === 0;

    if (this.store.skills.length === 0) {
      this.els.distillRequires.replaceChildren(
        el("span", "panel-meta", "目前無已發佈技能")
      );
      return;
    }

    const chips = this.store.skills.map((skill) => {
      const name = skill.spec.name;
      const label = el("label", "req-chip");
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.value = name;
      cb.checked =
        previouslyChecked.has(name) ||
        (shouldPrecheckDefault && name === "general-inspection");
      label.appendChild(cb);
      label.appendChild(el("span", "", name));
      return label;
    });
    this.els.distillRequires.replaceChildren(...chips);
  }
}
