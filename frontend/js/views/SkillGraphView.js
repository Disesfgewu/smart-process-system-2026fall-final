import { VERDICT_LABELS, byId, el, svgEl } from "../dom.js";

const DAG_STATE_STYLE = Object.freeze({
  idle: { fill: "#FFFFFF", stroke: "#94A3B8", text: "#334155", tag: "待執行" },
  running: { fill: "#EFF6FF", stroke: "#1D4ED8", text: "#1E3A8A", tag: "執行中" },
  waiting: { fill: "#FFFBEB", stroke: "#B45309", text: "#B45309", tag: "等待核准" },
  done: { fill: "#F0FDFA", stroke: "#0D9488", text: "#0F766E", tag: "完成" },
  error: { fill: "#FEF2F2", stroke: "#B91C1C", text: "#B91C1C", tag: "未通過" },
});

export class SkillGraphView {
  constructor(store) {
    this.store = store;
    this.container = byId("dag-container");
    this.store.subscribe(() => this.render(), ["selection", "dag"]);
  }

  _computeColumns(nodes, edges) {
    const nodeMap = new Map(nodes.map((n) => [n.name, n]));
    const depsOf = new Map(nodes.map((n) => [n.name, []]));
    for (const edge of edges) {
      if (Array.isArray(edge) && edge.length === 2) {
        const [dependent, dependency] = edge;
        if (depsOf.has(dependent) && nodeMap.has(dependency)) {
          depsOf.get(dependent).push(dependency);
        }
      }
    }

    const depthMemo = new Map();
    const depthOf = (name, visiting) => {
      if (depthMemo.has(name)) return depthMemo.get(name);
      if (visiting.has(name)) return 0;
      visiting.add(name);
      const deps = depsOf.get(name) || [];
      let d = 0;
      for (const dep of deps) {
        d = Math.max(d, depthOf(dep, visiting) + 1);
      }
      visiting.delete(name);
      depthMemo.set(name, d);
      return d;
    };

    const columns = new Map();
    for (const n of nodes) {
      const col = depthOf(n.name, new Set());
      if (!columns.has(col)) columns.set(col, []);
      columns.get(col).push(n);
    }
    return columns;
  }

  render() {
    const view = this.store.viewedResult();
    const nodes = view.dagNodes;
    const edges = view.dagEdges;

    if (!nodes || nodes.length === 0) {
      this.container.replaceChildren(
        el(
          "div",
          "empty-note",
          "送出檢驗或開始蒸餾後，此處將即時顯示 Skill 執行拓撲與節點狀態"
        )
      );
      return;
    }

    const columns = this._computeColumns(nodes, edges);
    const colIndices = Array.from(columns.keys()).sort((a, b) => a - b);
    const nodeW = 196;
    const nodeH = 68;
    const colGap = 54;
    const rowGap = 20;
    const padX = 20;
    const padY = 18;

    const maxRows = Math.max(...colIndices.map((c) => columns.get(c).length), 1);
    const svgW = Math.max(
      460,
      padX * 2 + colIndices.length * nodeW + Math.max(0, colIndices.length - 1) * colGap
    );
    const svgH = Math.max(
      120,
      padY * 2 + maxRows * nodeH + Math.max(0, maxRows - 1) * rowGap
    );

    const pos = new Map();
    colIndices.forEach((col, ci) => {
      const list = columns.get(col);
      const totalH = list.length * nodeH + Math.max(0, list.length - 1) * rowGap;
      const startY = (svgH - totalH) / 2;
      list.forEach((n, ri) => {
        pos.set(n.name, {
          x: padX + ci * (nodeW + colGap),
          y: startY + ri * (nodeH + rowGap),
        });
      });
    });

    const svg = svgEl("svg", {
      viewBox: "0 0 " + svgW + " " + svgH,
      width: "100%",
      role: "img",
      "aria-label": "Skill 執行依賴圖",
    });

    const defs = svgEl("defs");
    const marker = svgEl("marker", {
      id: "dag-arrow",
      viewBox: "0 0 10 10",
      refX: "8",
      refY: "5",
      markerWidth: "6",
      markerHeight: "6",
      orient: "auto",
    });
    marker.appendChild(svgEl("path", { d: "M 0 1 L 10 5 L 0 9 z", fill: "#1E3A8A" }));
    defs.appendChild(marker);
    svg.appendChild(defs);

    // Draw edges from dependency -> dependent (execution order)
    for (const edge of edges) {
      if (!Array.isArray(edge) || edge.length !== 2) continue;
      const [dependent, dependency] = edge;
      const from = pos.get(dependency);
      const to = pos.get(dependent);
      if (!from || !to) continue;
      svg.appendChild(
        svgEl("line", {
          x1: from.x + nodeW,
          y1: from.y + nodeH / 2,
          x2: to.x - 4,
          y2: to.y + nodeH / 2,
          stroke: "#1E3A8A",
          "stroke-width": "1.5",
          "marker-end": "url(#dag-arrow)",
        })
      );
    }

    for (const n of nodes) {
      const p = pos.get(n.name);
      const stKey = view.dagNodeStates.get(n.name) || "idle";
      const st = DAG_STATE_STYLE[stKey] || DAG_STATE_STYLE.idle;
      const verdict = view.dagNodeVerdicts.get(n.name);

      const g = svgEl("g");
      g.appendChild(
        svgEl("rect", {
          x: p.x,
          y: p.y,
          width: nodeW,
          height: nodeH,
          fill: st.fill,
          stroke: st.stroke,
          "stroke-width": stKey === "idle" ? "1.2" : "2",
        })
      );

      g.appendChild(
        svgEl(
          "text",
          {
            x: p.x + 10,
            y: p.y + 22,
            "font-family": "IBM Plex Mono, monospace",
            "font-size": "12",
            "font-weight": "600",
            fill: "#0F172A",
          },
          n.name
        )
      );

      const metaLine =
        "v" +
        (n.version || "draft") +
        " · " +
        (n.risk_level || "L0") +
        (n.has_exemplar ? " · 視覺" : "");
      g.appendChild(
        svgEl(
          "text",
          {
            x: p.x + 10,
            y: p.y + 40,
            "font-family": "IBM Plex Mono, monospace",
            "font-size": "10.5",
            fill: "#475569",
          },
          metaLine
        )
      );

      const statusText = verdict
        ? st.tag + " · " + (VERDICT_LABELS[verdict] || verdict)
        : st.tag;
      g.appendChild(
        svgEl(
          "text",
          {
            x: p.x + 10,
            y: p.y + 57,
            "font-family": "IBM Plex Mono, monospace",
            "font-size": "11",
            "font-weight": "600",
            fill: st.text,
          },
          statusText
        )
      );

      svg.appendChild(g);
    }

    this.container.replaceChildren(svg);
  }
}
