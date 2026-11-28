import {
  VERDICT_LABELS,
  badgeClassForVerdict,
  byId,
  el,
  formatNum,
  storageUrl,
} from "../dom.js";

export class EvidenceCanvasView {
  constructor(store) {
    this.store = store;
    this.els = {
      evidenceVerdictBadge: byId("evidence-verdict-badge"),
      origImgMeta: byId("orig-img-meta"),
      evidenceOrigImg: byId("evidence-orig-img"),
      evidenceOrigEmpty: byId("evidence-orig-empty"),
      overlayImgMeta: byId("overlay-img-meta"),
      evidenceOverlayImg: byId("evidence-overlay-img"),
      evidenceOverlayEmpty: byId("evidence-overlay-empty"),
      citationCountMeta: byId("citation-count-meta"),
      citationsContainer: byId("citations-container"),
    };

    this.store.subscribe(() => {
      this.renderOriginalImage();
      this.render();
    }, "selection");
    this.store.subscribe(() => this.render(), "evidence");
  }

  renderOriginalImage() {
    const sess = this.store.getSelectedSession();
    if (!sess) {
      this.els.evidenceOrigImg.style.display = "none";
      this.els.evidenceOrigEmpty.style.display = "block";
      this.els.origImgMeta.textContent = "-";
      return;
    }
    this.els.evidenceOrigImg.src = storageUrl(sess.image_uri);
    this.els.evidenceOrigImg.style.display = "block";
    this.els.evidenceOrigEmpty.style.display = "none";
    this.els.origImgMeta.textContent = sess.asset_code;
  }

  render() {
    const view = this.store.viewedResult();

    if (view.verdict) {
      this.els.evidenceVerdictBadge.className = badgeClassForVerdict(view.verdict);
      this.els.evidenceVerdictBadge.textContent =
        (VERDICT_LABELS[view.verdict] || view.verdict) +
        " (" +
        view.verdict +
        ")";
    } else {
      this.els.evidenceVerdictBadge.className = "badge";
      this.els.evidenceVerdictBadge.textContent = "尚無檢驗結果";
    }

    if (view.overlay && view.overlay.overlay_uri) {
      this.els.evidenceOverlayImg.src = storageUrl(view.overlay.overlay_uri);
      this.els.evidenceOverlayImg.style.display = "block";
      this.els.evidenceOverlayEmpty.style.display = "none";
      const bbox = view.overlay.bbox;
      const bboxLabel = bbox
        ? " (" + bbox.x1 + "," + bbox.y1 + "," + bbox.x2 + "," + bbox.y2 + ")"
        : "";
      this.els.overlayImgMeta.textContent =
        "score=" + formatNum(view.overlay.score, 3) + bboxLabel;
    } else {
      this.els.evidenceOverlayImg.style.display = "none";
      this.els.evidenceOverlayEmpty.style.display = "block";
      this.els.overlayImgMeta.textContent = "-";
    }

    const hits = view.citations || [];
    this.els.citationCountMeta.textContent = hits.length + " 筆引用";
    if (hits.length === 0) {
      this.els.citationsContainer.replaceChildren(
        el("div", "empty-note", "尚無文件引用紀錄")
      );
    } else {
      const items = hits.map((hit) => {
        const card = el("div", "citation-item");
        const head = el("div", "citation-head");
        const docTitle = hit.chunk ? hit.chunk.doc_title : "-";
        const pageNo = hit.chunk ? hit.chunk.page_no : "-";
        head.appendChild(el("span", "", docTitle + " · 第 " + pageNo + " 頁"));
        head.appendChild(
          el("span", "", "相似度 " + formatNum(hit.similarity, 3))
        );
        card.appendChild(head);
        card.appendChild(
          el("p", "citation-text", hit.chunk ? hit.chunk.content_text : "")
        );
        return card;
      });
      this.els.citationsContainer.replaceChildren(...items);
    }
  }
}
