import { buildTable, byId, el, formatNum } from "../dom.js";

export class SensorTableView {
  constructor(store) {
    this.store = store;
    this.els = {
      sensorCountMeta: byId("sensor-count-meta"),
      sensorSummaryContainer: byId("sensor-summary-container"),
    };

    this.store.subscribe(() => this.render(), ["selection", "evidence"]);
  }

  render() {
    const sensor = this.store.viewedResult().sensor;
    if (!sensor || !Array.isArray(sensor.metrics) || sensor.metrics.length === 0) {
      this.els.sensorCountMeta.textContent = sensor
        ? sensor.n_readings + " 筆讀值"
        : "0 筆讀值";
      this.els.sensorSummaryContainer.replaceChildren(
        el(
          "div",
          "empty-note",
          "尚無感測摘要資料（執行檢驗或選擇具感測值之批次後顯示）"
        )
      );
      return;
    }

    this.els.sensorCountMeta.textContent = sensor.n_readings + " 筆讀值";
    const rows = sensor.metrics.map((m) => {
      const tr = el("tr");
      tr.appendChild(el("td", "mono", m.metric));
      tr.appendChild(el("td", "mono", formatNum(m.mean, 2)));
      tr.appendChild(
        el("td", "mono", formatNum(m.min, 2) + " / " + formatNum(m.max, 2))
      );
      const rangeStr =
        m.normal_low !== null && m.normal_high !== null
          ? formatNum(m.normal_low, 2) + " – " + formatNum(m.normal_high, 2)
          : "無基準";
      tr.appendChild(el("td", "mono", rangeStr));
      const stTd = el("td");
      stTd.appendChild(
        el(
          "span",
          m.anomalous ? "badge badge-danger" : "badge badge-teal",
          m.anomalous ? "異常" : "正常"
        )
      );
      tr.appendChild(stTd);
      return tr;
    });

    const table = buildTable(
      ["指標", "均值", "最小 / 最大", "參考正常區間", "狀態"],
      rows
    );
    this.els.sensorSummaryContainer.replaceChildren(table);
  }
}
