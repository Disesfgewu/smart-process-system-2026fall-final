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
      locateCheck: el("div", "citation-item"),
      citationsContainer: byId("citations-container"),
    };

    this.els.locateCheck.style.display = "none";
    this.els.evidenceOverlayEmpty.parentNode.appendChild(this.els.locateCheck);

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

    this.renderLocateCheck(view.locate);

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

  // Locate + VLM re-check summary. All values (esp. the VLM reason) are untrusted: textContent only.
  renderLocateCheck(locate) {
    const box = this.els.locateCheck;
    if (!locate) {
      box.style.display = "none";
      box.replaceChildren();
      return;
    }
    const rows = [];
    const head = el("div", "citation-head");
    head.appendChild(
      el(
        "span",
        "",
        "定位" +
          (locate.backend ? "（" + locate.backend + "）" : "") +
          "：" +
          (locate.matched ? "命中" : "未命中")
      )
    );
    head.appendChild(
      el(
        "span",
        "",
        "分數 " +
          formatNum(locate.score, 3) +
          (locate.threshold !== null && locate.threshold !== undefined
            ? " / 門檻 " + formatNum(locate.threshold, 3)
            : "")
      )
    );
    rows.push(head);

    const check = locate.visual_check;
    if (check) {
      const vlmHead = el("div", "citation-head");
      vlmHead.appendChild(
        el(
          "span",
          "",
          "VLM 複判：" + (check.defect ? "瑕疵" : "良品") +
            (check.backend ? "（" + check.backend + "）" : "")
        )
      );
      vlmHead.appendChild(el("span", "", "信心 " + formatNum(check.confidence, 2)));
      rows.push(vlmHead);
      rows.push(el("p", "citation-text", "理由：" + String(check.reason || "未提供")));
      rows.push(...this.recheckBasisRows(locate.reference, locate.visual_decision));
    }

    const decision = locate.visual_decision;
    let source = "無（未命中）";
    if (locate.matched) source = "定位命中";
    else if (locate.visual_check_hit) source = "VLM 複判觸發命中";
    else if (check && check.defect)
      source =
        decision && decision.policy === "calibrated"
          ? "無（異常分數未超過校正門檻）"
          : "無（VLM 信心未達門檻）";
    rows.push(el("p", "citation-text", "視覺命中來源：" + source));

    box.replaceChildren(...rows);
    box.style.display = "block";
  }

  // The good image the VLM compared with and the rule that turned its answer into a call.
  recheckBasisRows(reference, decision) {
    const rows = [];
    if (reference) {
      const figure = el("div", "recheck-reference");
      const img = el("img", "recheck-reference-img");
      img.src = storageUrl(reference.image_uri);
      img.alt = "最近鄰良品參考圖";
      figure.appendChild(img);
      figure.appendChild(
        el(
          "span",
          "citation-text",
          "參考圖（最近鄰良品）：" +
            reference.category +
            " / " +
            reference.sample_id +
            "，相似度 " +
            formatNum(reference.similarity, 3)
        )
      );
      rows.push(figure);
    } else if (decision) {
      rows.push(el("p", "citation-text", "參考圖：同製程第一張良品（固定）"));
    }
    if (decision) {
      rows.push(el("p", "citation-text", "判定：" + decisionLabel(decision)));
    }
    return rows;
  }
}

const DECISION_LABELS = Object.freeze({
  calibrated: (d) => "校正門檻 " + formatNum(d.threshold, 3) + "（良品校正）",
  raw: (d) => "模型是非（信心門檻 " + formatNum(d.threshold, 2) + "）",
});

function decisionLabel(decision) {
  const label = DECISION_LABELS[decision.policy];
  return label ? label(decision) : String(decision.policy);
}
