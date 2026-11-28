export const SVG_NS = "http://www.w3.org/2000/svg";

export const STATUS_LABELS = Object.freeze({
  pending: "待檢驗",
  good: "良品",
  defect: "瑕疵",
});

export const VERDICT_LABELS = Object.freeze({
  inconclusive: "無法判定",
  not_detected: "未檢出",
  suspected: "疑似瑕疵",
  defect_confirmed: "確認瑕疵",
});

export function byId(id) {
  return document.getElementById(id);
}

export function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

export function svgEl(tag, attrs, text) {
  const node = document.createElementNS(SVG_NS, tag);
  if (attrs) {
    for (const [key, val] of Object.entries(attrs)) {
      node.setAttribute(key, String(val));
    }
  }
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

export function buildTable(headers, rows) {
  const table = el("table");
  const thead = el("thead");
  const headRow = el("tr");
  for (const h of headers) {
    headRow.appendChild(el("th", "", h));
  }
  thead.appendChild(headRow);
  table.appendChild(thead);

  const tbody = el("tbody");
  for (const row of rows) {
    tbody.appendChild(row);
  }
  table.appendChild(tbody);
  return table;
}

export function setFeedback(node, text, tone = "") {
  node.className = "feedback" + (tone ? " " + tone : "");
  node.textContent = text;
}

export function storageUrl(uri) {
  if (!uri || typeof uri !== "string" || !uri.startsWith("storage://")) return "";
  const rel = uri.slice("storage://".length);
  return "/storage/" + rel.split("/").map(encodeURIComponent).join("/");
}

export function formatTime(iso) {
  if (!iso) return "-";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  return d.toLocaleTimeString("zh-Hant", { hour12: false });
}

export function formatNum(val, digits = 2) {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return "-";
  return Number(val).toFixed(digits);
}

export function slugPreview(raw) {
  return (
    String(raw || "")
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-+|-+$/g, "") || "new-skill"
  );
}

export function badgeClassForStatus(status) {
  if (status === "defect") return "badge badge-danger";
  if (status === "good") return "badge badge-teal";
  return "badge";
}

export function badgeClassForVerdict(verdict) {
  if (verdict === "defect_confirmed") return "badge badge-danger";
  if (verdict === "suspected") return "badge badge-warn";
  if (verdict === "not_detected") return "badge badge-teal";
  return "badge";
}

export function badgeClassForRisk(level) {
  if (level === "L3") return "badge badge-danger";
  if (level === "L2") return "badge badge-warn";
  return "badge badge-primary";
}
