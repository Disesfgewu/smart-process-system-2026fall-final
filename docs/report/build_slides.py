"""產生期末發表簡報：presentation.html（網頁版）與 presentation.pptx（PowerPoint），兩者由同一份內容產生。

設計原則：白底、黑灰文字、單一強調色；每頁標題即結論，一頁只講一件事。
所有數字與 final-report.md 一致。執行：backend/.venv/bin/python docs/report/build_slides.py
"""
from __future__ import annotations

import html
import sys
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
SHOTS = HERE.parent / "evidence" / "screenshots"
W, H = 13.333, 7.5          # 16:9，單位英吋
INK, MUTED, LINE, SOFT, ACCENT, WHITE = "111827", "6B7280", "E5E7EB", "F3F4F6", "1D4ED8", "FFFFFF"
GRAY = "9CA3AF"
BORDER = "D1D5DB"
FONT = "Microsoft JhengHei"
MX = 0.7                    # 左右邊界
FOOT = "零件檢驗助理｜P76154278 陳羿錦"


# ───────────────────────────── 繪圖抽象：同一組指令輸出到 HTML 與 PPTX ─────────────────────────────
class Canvas:
    def __init__(self):
        self.ops: list[tuple] = []

    def rect(self, x, y, w, h, fill, line=None):
        self.ops.append(("rect", x, y, w, h, fill, line))

    def text(self, x, y, w, h, s, size=16, color=INK, bold=False, align="l", valign="t"):
        self.ops.append(("text", x, y, w, h, s, size, color, bold, align, valign))

    def oval(self, x, y, w, h, fill):
        self.ops.append(("oval", x, y, w, h, fill))

    def line(self, x1, y1, x2, y2, color=LINE, width=1.0, dash=False):
        self.ops.append(("line", x1, y1, x2, y2, color, width, dash))

    def image(self, path, x, y, w, h):
        iw, ih = Image.open(path).size
        s = min(w / iw, h / ih)
        dw, dh = iw * s, ih * s
        self.ops.append(("image", path, x + (w - dw) / 2, y + (h - dh) / 2, dw, dh))


def header(c: Canvas, kicker: str, title: str):
    c.text(MX, 0.45, W - 2 * MX, 0.3, kicker, 12, ACCENT, True)
    c.text(MX, 0.78, W - 2 * MX, 0.9, title, 28, INK, True)


def footer(c: Canvas, n: int, total: int):
    c.line(MX, H - 0.5, W - MX, H - 0.5, LINE)
    c.text(MX, H - 0.43, 6, 0.3, FOOT, 10, MUTED)
    c.text(W - MX - 1, H - 0.43, 1, 0.3, f"{n} / {total}", 10, MUTED, align="r")


def note(c: Canvas, s: str, y=6.45):
    c.text(MX, y, W - 2 * MX, 0.4, s, 12, MUTED)


# ───────────────────────────── 版型 ─────────────────────────────
def hbars(c, x, y, w, rows, vmax, bar_h=0.34, gap=0.22, label_w=2.3, fmt="{:.1f}%", target=None, target_label=""):
    """橫向長條：rows = [(標籤, 數值, 是否強調, 右側附註)]。"""
    has_extra = any(r[3] for r in rows)
    bw = w - label_w - (2.6 if has_extra else 1.0)
    if target is not None:
        tx = x + label_w + bw * target / vmax
        c.line(tx, y - 0.15, tx, y + len(rows) * (bar_h + gap) - gap + 0.1, MUTED, 1, dash=True)
        c.text(tx - 1.5, y - 0.45, 3, 0.3, target_label, 11, MUTED, align="c")
    for i, (lab, v, hi, extra) in enumerate(rows):
        yy = y + i * (bar_h + gap)
        c.text(x, yy, label_w - 0.15, bar_h, lab, 13, INK if hi else MUTED, hi, align="r", valign="m")
        c.rect(x + label_w, yy, bw, bar_h, SOFT)
        c.rect(x + label_w, yy, max(0.02, bw * v / vmax), bar_h, ACCENT if hi else GRAY)
        c.text(x + label_w + bw + 0.12, yy, 0.9, bar_h, fmt.format(v), 13, INK if hi else MUTED, hi, valign="m")
        if extra:
            c.text(x + label_w + bw + 1.05, yy, 1.5, bar_h, extra, 12, MUTED, valign="m")


def s_title(c: Canvas):
    c.rect(0, 0, 0.18, H, ACCENT)
    c.text(MX + 0.3, 1.7, 11, 0.4, "智慧製程系統 2026 秋季｜期末專題", 16, ACCENT, True)
    c.text(MX + 0.3, 2.3, 11, 1.2, "零件檢驗助理", 54, INK, True)
    c.text(MX + 0.3, 3.55, 11.5, 0.8, "免訓練開放集視覺 × MCP 工具治理的人機協作零件點交", 24, MUTED)
    c.line(MX + 0.3, 4.7, MX + 3.3, 4.7, INK, 2)
    c.text(MX + 0.3, 4.9, 8, 0.4, "P76154278　陳羿錦", 18, INK, True)


def s_problem(c: Canvas):
    header(c, "01　問題", "零件點交仍靠人工目視，傳統偵測器跟不上新料號")
    cols = [("外觀相近", "金屬件與射出件多為無紋理，類別之間差異很小"),
            ("樣本極少", "新料號經常加入，每一類只有少數幾張照片"),
            ("無法重訓", "傳統偵測器每新增一類，就要重新標註與訓練")]
    cw = (W - 2 * MX - 0.8) / 3
    for i, (big, small) in enumerate(cols):
        x = MX + i * (cw + 0.4)
        c.line(x, 2.5, x + cw, 2.5, INK, 2)
        c.text(x, 2.75, cw, 0.8, big, 32, INK, True)
        c.text(x, 3.65, cw, 1.2, small, 17, MUTED)
    c.rect(MX, 5.3, W - 2 * MX, 0.85, SOFT)
    c.text(MX + 0.3, 5.3, W - 2 * MX - 0.6, 0.85, "目標：拍一張照片、說一句話，系統就能辨識零件、比對工單，並由人做最後確認。",
           18, INK, True, valign="m")


def s_pipeline(c: Canvas):
    header(c, "02　方法", "不訓練任何模型，四步推論就能辨識並找出沒看過的零件")
    steps = [("定位", "OWLv2", "開放詞彙找出\n照片中所有零件"), ("遮罩", "MobileSAM", "去除背景\n前景緊密裁切"),
             ("特徵", "DINOv2 ViT-S/14", "自監督特徵\n384 維向量"), ("比對", "1-NN＋LOO 門檻", "逐樣本比對\n每類自適應門檻")]
    bw, gap, y = 2.55, 0.42, 2.3
    for i, (a, b, d) in enumerate(steps):
        x = MX + i * (bw + gap)
        c.rect(x, y, bw, 2.0, WHITE, line=INK)
        c.text(x + 0.25, y + 0.2, bw - 0.5, 0.3, f"STEP {i + 1}", 11, MUTED, True)
        c.text(x + 0.25, y + 0.5, bw - 0.5, 0.5, a, 24, INK, True)
        c.text(x + 0.25, y + 1.05, bw - 0.5, 0.3, b, 13, ACCENT, True)
        c.text(x + 0.25, y + 1.35, bw - 0.5, 0.6, d, 12, MUTED)
        if i < 3:
            c.text(x + bw, y + 0.75, gap, 0.5, "→", 22, MUTED, align="c")
    c.text(MX, 4.75, 2.2, 0.4, "輸出", 13, MUTED, True)
    outs = [("已知類別", True), ("不確定", False), ("未見零件", False)]
    for i, (o, hi) in enumerate(outs):
        x = MX + 0.9 + i * 2.1
        c.rect(x, 4.68, 1.9, 0.52, ACCENT if hi else WHITE, line=None if hi else INK)
        c.text(x, 4.68, 1.9, 0.52, o, 15, WHITE if hi else INK, True, align="c", valign="m")
    c.text(MX + 7.4, 4.68, 4.5, 0.52, "→ 全部交由現場人員確認", 15, INK, True, valign="m")
    c.rect(MX, 5.6, W - 2 * MX, 0.7, SOFT)
    c.text(MX + 0.3, 5.6, W - 2 * MX - 0.6, 0.7, "新增料號 ＝ 拍少量樣本 ＋ 人工核准，不需要標註，也不需要訓練。", 16, INK, True, valign="m")


def _box(c, x, y, w, h, name, sub="", style="n"):
    """藍圖方塊：n 一般、a 強調外框、f 強調實心。"""
    fill = ACCENT if style == "f" else WHITE
    c.rect(x, y, w, h, fill, line=None if style == "f" else (ACCENT if style == "a" else BORDER))
    tc, sc = (WHITE, "DBEAFE") if style == "f" else (INK, MUTED)
    if sub:
        c.text(x + 0.05, y + 0.08, w - 0.1, 0.25, name, 11.5, tc, True, align="c")
        c.text(x + 0.05, y + 0.35, w - 0.1, 0.22, sub, 9, sc, align="c")
    else:
        c.text(x + 0.05, y, w - 0.1, h, name, 11.5, tc, True, align="c", valign="m")
    return (x, y, w, h)


def _row(c, x, y, w, h, items, arrow=None):
    g = 0.32 if arrow else 0.12
    bw = (w - (len(items) - 1) * g) / len(items)
    boxes = []
    for i, it in enumerate(items):
        bx = x + i * (bw + g)
        boxes.append(_box(c, bx, y, bw, h, *it))
        if arrow and i < len(items) - 1:
            c.text(bx + bw, y, g, h, arrow, 13, MUTED, align="c", valign="m")
    return boxes


def _badge(c, cx, cy, n, d=0.27):
    c.oval(cx - d / 2, cy - d / 2, d, d, ACCENT)
    c.text(cx - d / 2, cy - d / 2, d, d, str(n), 10, WHITE, True, align="c", valign="m")


def _link(c, a, b):
    """由方塊 a 底部連到方塊 b 頂部；左右範圍重疊時畫直線，否則在兩列之間折線。"""
    ay, by = a[1] + a[3], b[1]
    lo, hi = max(a[0], b[0]), min(a[0] + a[2], b[0] + b[2])
    if hi - lo > 0.2:
        ax = bx = (lo + hi) / 2
        pts = [(ax, ay), (bx, by)]
    else:
        ax, bx, my = a[0] + a[2] / 2, b[0] + b[2] / 2, (ay + by) / 2
        pts = [(ax, ay), (ax, my), (bx, my), (bx, by)]
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        c.line(x1, y1, x2, y2, ACCENT, 1.5)
    c.line(bx - 0.06, by - 0.09, bx, by, ACCENT, 1.5)
    c.line(bx + 0.06, by - 0.09, bx, by, ACCENT, 1.5)


BLUEPRINT_H = 5.02


def blueprint(c: Canvas, X: float, Y: float, Wd: float) -> None:
    """系統架構藍圖：六層＋外部模型服務，編號 1–7 為一次點交請求的路徑（簡報與報告書共用）。"""
    rh, g, lw, ew = 0.62, 0.26, 1.55, 2.1
    mx, mw = X + lw + 0.12, Wd - lw - 0.12 - 0.4 - ew
    layers = [("使用者", "現場與管理"), ("前端介面", "React 18＋TypeScript"), ("後端服務", "FastAPI＋SQLAlchemy"),
              ("代理與治理", "MCP（JSON-RPC 2.0）"), ("視覺引擎", "純推論，不訓練"), ("資料儲存", "PostgreSQL＋pgvector")]
    ys = [Y + i * (rh + g) for i in range(6)]
    for i, (a, b) in enumerate(layers):
        c.text(X, ys[i] + 0.09, lw, 0.28, a, 12.5, ACCENT if i == 3 else INK, True)
        c.text(X, ys[i] + 0.36, lw, 0.22, b, 9, MUTED)
    c.line(X + lw + 0.02, Y, X + lw + 0.02, Y + BLUEPRINT_H, LINE)
    r1 = _row(c, mx, ys[0], mw, rh, [("現場人員", "拍照、提問、確認數量"), ("核准與管理", "核准寫入、工具開關、模型設定")])
    r2 = _row(c, mx, ys[1], mw, rh, [("問助理",), ("零件類別",), ("新類別核准",), ("檢驗紀錄",), ("助理能做的事",), ("模型設定",)])
    r3 = _row(c, mx, ys[2], mw, rh, [("API 路由", "6 組"), ("業務服務", "交易與規則"), ("即時步驟推送", "串流回應"),
                                     ("結構化日誌", "request_id")])
    r4 = _row(c, mx, ys[3], mw, rh, [("人工核准閘門", "寫入先暫停", "f"), ("工具協調守衛", "停用、依賴、重試", "a"),
                                     ("MCP 伺服器", "8 個工具", "a"), ("代理執行器", "系統提示＋Skills", "a")], arrow="←")
    r5 = _row(c, mx, ys[4], mw, rh, [("定位", "OWLv2"), ("遮罩", "MobileSAM"), ("特徵", "DINOv2 ViT-S/14"),
                                     ("判定", "1-NN＋LOO 門檻"), ("未見聚類", "候選分群")], arrow="→")
    r6 = _row(c, mx, ys[5], mw, rh, [("關聯表", "19 張業務表"), ("向量表", "6 張，HNSW 索引"), ("影像檔案", "上傳照片與遮罩"),
                                     ("版本遷移", "Alembic")])
    for a, b in [(r1[0], r2[0]), (r2[0], r3[0]), (r3[0], r4[3]), (r4[1], r5[0]), (r5[3], r6[0])]:
        _link(c, a, b)
    for n, bx in enumerate([r1[0], r3[0], r4[3], r4[2], r5[0], r6[0], r4[0]], 1):
        _badge(c, bx[0] + 0.16, bx[1], n)
    ex = X + Wd - ew
    c.text(ex, ys[2], ew, 0.3, "外部模型服務", 12.5, INK, True)
    top, bh = ys[2] + 0.38, 0.42
    step = (ys[4] + rh - top - bh) / 3
    for i, name in enumerate(["Anthropic（雲端）", "Google（雲端）", "NVIDIA（雲端）", "Ollama（本機）"]):
        _box(c, ex, top + i * step, ew, bh, name)
    vx, mid = ex - 0.16, ys[3] + rh / 2
    c.line(vx, top + bh / 2, vx, top + 3 * step + bh / 2, GRAY, 1.25)
    for i in range(4):
        c.line(vx, top + i * step + bh / 2, ex, top + i * step + bh / 2, GRAY, 1.25)
    c.line(mx + mw, mid, vx, mid, GRAY, 1.25)
    c.text(ex, ys[5] + 0.02, ew, 0.6, "金鑰以 Fernet 加密保存，\n不經 MCP 回傳給模型", 9.5, MUTED)


def s_blueprint(c: Canvas):
    header(c, "03　系統", "系統架構藍圖：六層分工，代理只能經由 MCP 工具存取視覺與資料")
    blueprint(c, MX, 1.78, W - 2 * MX)


def s_request(c: Canvas):
    header(c, "03　系統", "一次點交請求的路徑：每一步都經過工具與守衛")
    steps = ["現場人員在「問助理」上傳照片並輸入一句話（可附工單）",
             "後端 API 建立對話，並把執行步驟即時推送到畫面",
             "代理執行器組裝系統提示與 Skills，由雲端或本機模型選擇工具",
             "MCP 伺服器執行工具；守衛先檢查停用、依賴與重試上限",
             "視覺引擎推論：定位 → 遮罩 → 特徵 → 1-NN 判定",
             "檢驗結果與特徵向量寫入資料庫，回覆後等待人員確認數量",
             "寫入類工具停在人工核准閘門，人員按下核准後才執行"]
    for i, t in enumerate(steps):
        y = 1.95 + i * 0.62
        _badge(c, MX + 0.17, y + 0.2, i + 1, d=0.34)
        c.text(MX + 0.55, y + 0.02, 6.9, 0.4, t, 15, INK if i not in (3, 6) else ACCENT, i in (3, 6))
    x = MX + 7.95
    c.line(x - 0.35, 1.95, x - 0.35, 6.25, LINE)
    c.text(x, 1.95, 4, 0.35, "唯讀工具（6）", 14, MUTED, True)
    ro = ["locate_parts　找零件", "classify_parts　辨識並比對工單", "find_similar　找相似樣本",
          "get_expected_list　查工單", "generate_report　產生報表", "query_tool_calls　查執行紀錄"]
    for i, t in enumerate(ro):
        c.text(x, 2.35 + i * 0.4, 4.7, 0.38, t, 13, INK)
    c.text(x, 4.95, 4.7, 0.35, "寫入工具（2）：一律等人工核准", 14, ACCENT, True)
    for i, t in enumerate(["propose_class　送審建立新類別", "add_sample　新增樣本"]):
        c.text(x, 5.35 + i * 0.4, 4.7, 0.38, t, 13, INK)


def s_governance(c: Canvas):
    header(c, "03　系統", "四道安全機制：寫入要人核准，停用的功能無法繞過")
    items = [("寫入強制核准", "送審與新增樣本先建立待核准紀錄，人員按下核准才寫入資料庫。"),
             ("跨工具停用阻斷", "某工具停用後，依賴它的其他工具也一併擋下，代理無法繞路完成。"),
             ("失敗重試上限", "同一操作連續失敗 3 次即停止，並向使用者說明原因與下一步。"),
             ("金鑰不外洩", "服務金鑰以 Fernet 加密保存；代理被要求提供金鑰時一律拒絕。")]
    cw, ch = (W - 2 * MX - 0.5) / 2, 1.85
    for i, (a, b) in enumerate(items):
        x = MX + (i % 2) * (cw + 0.5)
        y = 2.0 + (i // 2) * (ch + 0.35)
        c.line(x, y, x + cw, y, INK, 2)
        c.text(x, y + 0.2, 0.6, 0.6, f"{i + 1}", 28, ACCENT, True)
        c.text(x + 0.65, y + 0.25, cw - 0.7, 0.5, a, 22, INK, True)
        c.text(x + 0.65, y + 0.85, cw - 0.7, 0.9, b, 15, MUTED)


def s_demo(c: Canvas):
    header(c, "04　展示", "拍一張照片，系統比對工單，最後由人確認")
    iw = (W - 2 * MX - 0.5) / 2
    for i, (f, cap) in enumerate([("t02.png", "場景照片與工單 W-0006 比對，逐類列出差異"),
                                  ("stage-6-approval-pending.png", "未見零件送審：人員按下核准才會建立新類別")]):
        x = MX + i * (iw + 0.5)
        c.image(SHOTS / f, x, 1.85, iw, 4.1)
        c.text(x, 6.05, iw, 0.4, cap, 14, INK, align="c")


def s_kpis(c: Canvas):
    header(c, "05　結果", "計畫書表 7 六項量測目標，全數達成")
    k = [("95.63%", "5 張樣本分類準確率", "目標 ≥ 85%，且高於 ResNet50（95.42%）"),
         ("97.71%", "相似檢索第一名同類", "目標 ≥ 90%"),
         ("0.83%", "已知零件誤判為未見", "目標 ≤ 10%"),
         ("63.10%", "零件定位召回率", "目標 ≥ 60%（報告用 150 張場景）"),
         ("1.33 秒", "每張影像推論（p95 1.42 秒）", "目標 ≤ 2 秒；GTX 1060 6 GB"),
         ("95.0%／90.0%", "雲端助理工具選對／任務完成", "目標 ≥ 85%／≥ 80%；兩輪皆達標")]
    cw, ch = (W - 2 * MX - 0.8) / 3, 2.0
    for i, (big, lab, tgt) in enumerate(k):
        x = MX + (i % 3) * (cw + 0.4)
        y = 1.95 + (i // 3) * (ch + 0.3)
        c.line(x, y, x + cw, y, LINE, 1)
        c.text(x, y + 0.15, cw, 0.8, big, 36, ACCENT, True)
        c.text(x, y + 1.0, cw, 0.4, lab, 16, INK, True)
        c.text(x, y + 1.42, cw, 0.5, tgt, 12, MUTED)


def s_kshot(c: Canvas):
    header(c, "05　結果｜E1 少樣本分類", "樣本越少，DINOv2 的優勢越明顯")
    xs = ["1", "3", "5", "10", "24"]
    ser = [("DINOv2 ViT-S/14（採用）", [53.96, 92.92, 95.63, 96.25, 97.71], ACCENT),
           ("ResNet50（ImageNet 監督式）", [45.83, 88.33, 95.42, 95.63, 98.13], GRAY)]
    px, py, pw, ph, lo, hi = MX + 0.8, 1.95, 6.5, 3.9, 40, 100
    for v in (40, 60, 80, 100):
        yy = py + ph - (v - lo) / (hi - lo) * ph
        c.line(px, yy, px + pw, yy, LINE)
        c.text(px - 0.7, yy - 0.15, 0.6, 0.3, f"{v}%", 11, MUTED, align="r")
    step = pw / (len(xs) - 1)
    for i, xl in enumerate(xs):
        c.text(px + i * step - 0.5, py + ph + 0.1, 1, 0.3, xl + " 張", 12, MUTED, align="c")
    for name, vals, col in ser:
        pts = [(px + i * step, py + ph - (v - lo) / (hi - lo) * ph) for i, v in enumerate(vals)]
        for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
            c.line(x1, y1, x2, y2, col, 3)
        for (x1, y1) in pts:
            c.rect(x1 - 0.06, y1 - 0.06, 0.12, 0.12, col)
    x = px + pw + 0.6
    c.rect(x, 2.0, 0.3, 0.06, ACCENT); c.text(x + 0.4, 1.86, 4, 0.35, ser[0][0], 13, INK, True)
    c.rect(x, 2.45, 0.3, 0.06, GRAY); c.text(x + 0.4, 2.31, 4, 0.35, ser[1][0], 13, MUTED)
    for i, (a, b) in enumerate([("1 張", "53.96% 對 45.83%，領先 8.1 個百分點"), ("5 張", "95.63% 對 95.42%，只差 1 張"),
                                ("24 張", "ResNet50 反而較高（98.13%）")]):
        y = 3.2 + i * 0.8
        c.text(x, y, 1.0, 0.4, a, 16, INK, True)
        c.text(x + 1.0, y, W - MX - x - 1.0, 0.75, b, 14, MUTED)
    note(c, "480 張已知單件測試圖；不宣稱 DINOv2 全面勝出，優勢集中在新料號剛上線、樣本最少的時候。")


def s_improve(c: Canvas):
    header(c, "05　結果｜分類設定比較", "前景緊密裁切＋逐樣本比對，讓辨識大幅提升")
    rows = [("單件辨識準確率", 89.4, 97.7, "{:.1f}%"), ("場景裁切辨識準確率", 47.4, 70.1, "{:.1f}%"),
            ("未見零件辨識 AUROC", 0.761, 0.967, "{:.3f}")]
    lx, bx, bw = MX, MX + 3.3, 6.6
    c.rect(bx, 1.85, 0.3, 0.16, GRAY); c.text(bx + 0.4, 1.78, 3, 0.3, "原設定：原圖＋類別平均比對", 12, MUTED)
    c.rect(bx + 3.6, 1.85, 0.3, 0.16, ACCENT); c.text(bx + 4.0, 1.78, 3.5, 0.3, "採用：緊密裁切＋1-NN", 12, INK, True)
    for i, (lab, a, b, f) in enumerate(rows):
        y = 2.55 + i * 1.2
        vmax = 1.0 if b < 1.5 else 100.0
        c.text(lx, y, 3.1, 0.75, lab, 16, INK, True, valign="m")
        c.rect(bx, y, bw, 0.32, SOFT); c.rect(bx, y, bw * a / vmax, 0.32, GRAY)
        c.text(bx + bw + 0.1, y - 0.02, 1.4, 0.36, f.format(a), 13, MUTED, valign="m")
        c.rect(bx, y + 0.42, bw, 0.32, SOFT); c.rect(bx, y + 0.42, bw * b / vmax, 0.32, ACCENT)
        c.text(bx + bw + 0.1, y + 0.4, 1.4, 0.36, f.format(b), 13, ACCENT, True, valign="m")
    note(c, "比較 64 組設定（骨幹、裁切、比對方式、翻轉）；設定於同一實驗集選定，非獨立保留集，可能偏樂觀。", 6.25)


def s_locate(c: Canvas):
    header(c, "05　結果｜E5 定位做法", "OWLv2 召回與精確率兼顧，誤報最少")
    m = ["OWL-ViT", "MobileSAM 自動遮罩", "OWLv2（採用）"]
    rec, pre, fp = [56.55, 62.60, 63.10], [69.43, 13.39, 80.10], [1.67, 27.21, 1.05]
    half = (W - 2 * MX - 0.6) / 2
    for j, (title, vals) in enumerate([("召回率", rec), ("精確率", pre)]):
        x = MX + j * (half + 0.6)
        c.text(x, 1.95, half, 0.4, title, 18, INK, True)
        hbars(c, x, 2.55, half, [(m[i], vals[i], i == 2, "") for i in range(3)], 100, label_w=2.5)
    c.text(MX, 4.55, 3, 0.4, "每張誤報數", 18, INK, True)
    for i in range(3):
        x = MX + i * 3.9
        c.text(x, 5.0, 3.6, 0.7, f"{fp[i]:.2f}", 30, ACCENT if i == 2 else MUTED, True)
        c.text(x, 5.65, 3.6, 0.35, m[i], 13, INK if i == 2 else MUTED, i == 2)
    note(c, "門檻只用調整用 50 張場景選定（OWLv2 為 0.24），數值來自另外 150 張報告用場景；不使用包含抑制，只移除包住多個零件的大框。", 6.25)


def s_latency(c: Canvas):
    header(c, "05　結果｜E8 速度與記憶體", "每張 1.33 秒，6 GB 消費級顯示卡就能執行")
    segs = [("定位 OWLv2", 1144.5, ACCENT), ("遮罩", 133.5, INK), ("特徵", 46.1, MUTED), ("分類", 3.7, GRAY)]
    x0, y0, bw, vmax = MX, 2.55, W - 2 * MX - 0.2, 2000
    c.text(x0, 1.95, 8, 0.4, "每張平均耗時（毫秒）", 16, INK, True)
    c.rect(x0, y0, bw, 0.7, SOFT)
    x = x0
    for lab, v, col in segs:
        w = max(0.04, bw * v / vmax)
        c.rect(x, y0, w, 0.7, col)
        x += w
    c.text(x0 + 0.2, y0, 4, 0.7, "平均 1328 ms", 18, WHITE, True, valign="m")
    p95 = x0 + bw * 1417 / vmax
    c.line(p95, y0 - 0.2, p95, y0 + 0.9, INK, 2)
    c.text(p95 - 1, y0 - 0.5, 2, 0.3, "p95 1417 ms", 12, INK, True, align="c")
    c.line(x0 + bw, y0 - 0.2, x0 + bw, y0 + 0.9, MUTED, 1, dash=True)
    c.text(x0 + bw - 2, y0 + 0.95, 2, 0.3, "目標 2000 ms", 12, MUTED, align="r")
    for i, (lab, v, col) in enumerate(segs):
        xx = x0 + i * 2.6
        c.rect(xx, y0 + 1.05, 0.2, 0.2, col)
        c.text(xx + 0.3, y0 + 0.98, 2.3, 0.35, f"{lab} {v:g}", 12, MUTED)
    c.text(MX, 4.4, 8, 0.4, "顯示記憶體", 16, INK, True)
    for i, (big, lab) in enumerate([("727.88 MiB", "三個模型同時常駐"), ("2596.17 MiB", "完整評測峰值"), ("6143.88 MiB", "顯示卡總量")]):
        xx = MX + i * 3.9
        c.text(xx, 4.85, 3.6, 0.6, big, 26, ACCENT if i == 0 else INK, True)
        c.text(xx, 5.45, 3.6, 0.35, lab, 13, MUTED)
    note(c, "與其他服務共用顯示卡、CPU 同時滿載時，p95 升到 3.99 秒，超過目標；部署時顯示卡宜專供本系統使用。", 6.25)


def s_agent(c: Canvas):
    header(c, "05　結果｜對話代理 40 題評測", "雲端 Claude 兩輪皆達標，本機 3B 模型串不起多工具")
    rows = [("Haiku　第一輪", 90.0, True, "工具 95.0%"), ("Haiku　第二輪", 82.5, True, "工具 92.5%"),
            ("Sonnet　第一輪", 82.5, True, "工具 95.0%"), ("Sonnet　第二輪", 90.0, True, "工具 95.0%"),
            ("qwen2.5:3b　第二輪", 32.5, False, "工具 50.0%"), ("qwen2.5:3b　重複", 35.0, False, "工具 55.0%")]
    c.text(MX, 1.95, 8, 0.4, "任務完成率", 16, INK, True)
    hbars(c, MX, 2.75, 8.8, rows, 100, bar_h=0.3, gap=0.2, label_w=2.6, target=80, target_label="門檻 80%")
    x = MX + 9.3
    for i, (a, b) in enumerate([("名次互換", "兩模型兩輪合計完成皆為 69/80，分不出優劣"),
                                ("多工具串接", "3B 模型的 multi 類兩次皆 0/8"),
                                ("服務限制", "Gemini、Gemma 兩輪皆遇 HTTP 429／503，分數不代表能力")]):
        y = 2.0 + i * 1.25
        c.text(x, y, W - MX - x, 0.4, a, 16, INK, True)
        c.text(x, y + 0.4, W - MX - x, 0.8, b, 13, MUTED)
    note(c, "40 題自建題庫（五類各 8 題），題目不含工具名稱與答案提示；規則式自動評分，不使用語言模型當評審。", 6.25)


def s_human(c: Canvas):
    header(c, "06　討論", "工單比對只有 40.67%，所以最後一步交給人")
    c.text(MX, 2.0, 5, 1.2, "40.67%", 64, ACCENT, True)
    c.text(MX, 3.25, 5, 0.4, "密集遮擋場景的工單比對正確率", 16, INK, True)
    c.text(MX, 3.7, 5, 0.8, "150 張場景中 61 張正確；只要漏框或多框一個零件，整張工單就判錯。", 14, MUTED)
    x = MX + 5.9
    for i, (a, b) in enumerate([("系統負責", "高召回找出候選、標示不確定、提示可能遺漏"),
                                ("人員負責", "確認、更正、補登數量，系統留存時間戳以供稽核")]):
        y = 2.05 + i * 1.35
        c.line(x, y, W - MX, y, INK, 2)
        c.text(x, y + 0.15, 2, 0.5, a, 20, INK, True)
        c.text(x + 2.0, y + 0.2, W - MX - x - 2.0, 0.9, b, 15, MUTED)
    c.rect(MX, 5.15, W - 2 * MX, 1.0, SOFT)
    c.text(MX + 0.3, 5.15, W - 2 * MX - 0.6, 1.0,
           "其他限制：分類設定在實驗集上選定；單件測試與樣本為轉盤近鄰視角；對話題庫為自建；尚未以真實產線照片驗證。",
           14, INK, valign="m")


def s_end(c: Canvas):
    c.rect(0, 0, 0.18, H, ACCENT)
    c.text(MX + 0.3, 1.5, 11, 0.4, "07　結論", 14, ACCENT, True)
    c.text(MX + 0.3, 1.95, 11.5, 1.0, "不訓練也能上線：系統找候選，人來做決定", 34, INK, True)
    pts = ["免訓練管線達成計畫書表 7 全部六項目標，6 GB 顯示卡每張 1.33 秒",
           "MCP 工具治理：寫入必經人工核准、停用不可繞過、金鑰不外洩",
           "未來：以真實產線照片驗證、建立獨立保留集、用人工更正回饋補充樣本"]
    for i, p in enumerate(pts):
        y = 3.35 + i * 0.75
        c.rect(MX + 0.3, y + 0.14, 0.12, 0.12, ACCENT)
        c.text(MX + 0.65, y, 11, 0.6, p, 18, INK)
    c.text(MX + 0.3, 5.75, 6, 0.9, "Q & A", 40, INK, True)


SLIDES = [s_title, s_problem, s_pipeline, s_blueprint, s_request, s_governance, s_demo, s_kpis, s_kshot, s_improve,
          s_locate, s_latency, s_agent, s_human, s_end]
NOTES = {
    "s_title": "開場：一句話說明系統——拍照加自然語言完成零件點交，不需要訓練模型。",
    "s_problem": "三個痛點對應三個設計：開放集辨識、少樣本、免訓練。",
    "s_pipeline": "四步皆為推論，新增類別只要拍樣本並經人工核准。",
    "s_blueprint": "由上而下六層：使用者、前端、後端、代理與治理、視覺引擎、資料儲存；右側為可切換的外部模型服務。藍色編號 1–7 是一次點交請求的路徑，下一頁逐步說明。視覺引擎不匯入資料庫與 API，評測與上線共用同一份程式。",
    "s_request": "代理沒有直接存取資料庫的能力，所有操作都經過 8 個 MCP 工具，便於稽核與停用；第 4 步與第 7 步是治理的關鍵。",
    "s_governance": "評測中以 A17–A24、A27–A29、A40、A30 分別檢驗這四項機制。",
    "s_demo": "左：場景比對工單；右：送審卡，人員核准後才建立新類別。",
    "s_kpis": "六項目標都達成，但目標 3 只代表已知零件很少被誤判，不保證能抓到所有新零件（未見直接檢出 51.67%）。",
    "s_kshot": "DINOv2 ViT-B/14 結果與 ViT-S/14 幾乎相同，預設採較快的 ViT-S/14。",
    "s_improve": "改良來自兩點：樣本前景裁緊使外觀與實際裁切一致；1-NN 取最像的那張而非類別平均。",
    "s_locate": "MobileSAM 自動遮罩召回接近，但每張 27 個誤報、每張近 8 秒，不適合當定位器。",
    "s_latency": "量測時顯示卡上沒有其他常駐服務；先前紀錄 1.285 秒已被覆寫，故採本次重測值。",
    "s_agent": "第一輪 qwen 因本機服務未啟動而全失敗；第二輪確認服務正常後重測，取得真實分數。",
    "s_human": "這是設計取捨：視覺尚無法取代人工判斷時，讓系統做高召回，讓人負責最終數量。",
    "s_end": "謝謝，歡迎提問。",
}


# ───────────────────────────── HTML 輸出 ─────────────────────────────
PX = 96  # 每英吋畫素


def _esc(s):
    return html.escape(s).replace("\n", "<br>")


def section_markup(c: Canvas, cw: float = W, ch: float = H, on: bool = False) -> str:
    parts, svg = [], []
    for op in c.ops:
        k = op[0]
        if k in ("rect", "oval"):
            _, x, y, w, h, fill, *rest = op
            line = rest[0] if rest else None
            b = f"border:1.5px solid #{line};" if line else ""
            r = "border-radius:50%;" if k == "oval" else ""
            parts.append(f'<div style="left:{x*PX:.1f}px;top:{y*PX:.1f}px;width:{w*PX:.1f}px;height:{h*PX:.1f}px;background:#{fill};{b}{r}box-sizing:border-box"></div>')
        elif k == "text":
            _, x, y, w, h, s, size, color, bold, align, valign = op
            ta = {"l": "left", "c": "center", "r": "right"}[align]
            jc = {"t": "flex-start", "m": "center", "b": "flex-end"}[valign]
            parts.append(f'<div class="t" style="left:{x*PX:.1f}px;top:{y*PX:.1f}px;width:{w*PX:.1f}px;min-height:{h*PX:.1f}px;'
                         f'font-size:{size*96/72:.1f}px;color:#{color};font-weight:{700 if bold else 400};text-align:{ta};justify-content:{jc}">'
                         f'<span>{_esc(s)}</span></div>')
        elif k == "line":
            _, x1, y1, x2, y2, color, width, dash = op
            d = ' stroke-dasharray="6 5"' if dash else ""
            svg.append(f'<line x1="{x1*PX:.1f}" y1="{y1*PX:.1f}" x2="{x2*PX:.1f}" y2="{y2*PX:.1f}" stroke="#{color}" stroke-width="{width*1.33:.2f}"{d} stroke-linecap="round"/>')
        elif k == "image":
            _, path, x, y, w, h = op
            rel = Path(path).resolve().relative_to(HERE.parent).as_posix()
            parts.append(f'<img src="../{rel}" style="left:{x*PX:.1f}px;top:{y*PX:.1f}px;width:{w*PX:.1f}px;height:{h*PX:.1f}px;border:1px solid #{LINE}" alt="">')
    svg_el = f'<svg width="{cw*PX:.0f}" height="{ch*PX:.0f}">{"".join(svg)}</svg>'
    # 線條置於最上層，連接線才不會被方塊蓋住
    return f'<section class="s{" on" if on else ""}">{"".join(parts)}{svg_el}</section>'


SECTION_CSS = """section.s{position:absolute;inset:0;background:#fff;display:none;font-family:"Microsoft JhengHei","Noto Sans TC","PingFang TC",sans-serif}
section.s.on{display:block}
section.s>div,section.s>img,section.s>svg{position:absolute}
section.s>svg{left:0;top:0;pointer-events:none}
.t{display:flex;flex-direction:column;line-height:1.35;letter-spacing:.01em}
img{object-fit:contain;background:#fff}"""


def to_html(slides: list[Canvas]) -> str:
    secs = [section_markup(c, on=(n == 0)) for n, c in enumerate(slides)]
    return f"""<!doctype html>
<html lang="zh-Hant"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>零件檢驗助理｜期末發表</title>
<style>
html,body{{margin:0;height:100%;background:#E5E7EB;overflow:hidden}}
#stage{{position:absolute;left:50%;top:50%;width:{W*PX:.0f}px;height:{H*PX:.0f}px;transform-origin:0 0}}
{SECTION_CSS}
@media print{{html,body{{overflow:visible;background:#fff}}#stage{{position:static;transform:none!important}}section.s{{display:block;position:relative;page-break-after:always}}}}
</style></head><body><div id="stage">{''.join(secs)}</div>
<script>
(function(){{var S=[].slice.call(document.querySelectorAll('section.s')),i=0,st=document.getElementById('stage');
function fit(){{var k=Math.min(innerWidth/{W*PX:.0f},innerHeight/{H*PX:.0f});st.style.transform='scale('+k+') translate(-50%,-50%)';}}
function go(n){{i=Math.max(0,Math.min(S.length-1,n));S.forEach(function(s,j){{s.classList.toggle('on',j===i)}});history.replaceState(null,'','#'+(i+1));}}
addEventListener('resize',fit);fit();
addEventListener('keydown',function(e){{if(['ArrowRight','PageDown',' '].indexOf(e.key)>=0)go(i+1);else if(['ArrowLeft','PageUp'].indexOf(e.key)>=0)go(i-1);else if(e.key==='Home')go(0);else if(e.key==='End')go(S.length-1);else if(e.key==='f')document.documentElement.requestFullscreen&&document.documentElement.requestFullscreen();}});
addEventListener('click',function(e){{go(e.clientX>innerWidth/2?i+1:i-1)}});
var h=parseInt(location.hash.slice(1),10);go(isNaN(h)?0:h-1);}})();
</script></body></html>
"""


# ───────────────────────────── PPTX 輸出 ─────────────────────────────
def _in_oval(t, c: Canvas) -> bool:
    """編號文字與圓形同框時一起移到最上層，避免被連接線壓住。"""
    return any(o[0] == "oval" and abs(o[1] - t[1]) < 1e-6 and abs(o[2] - t[2]) < 1e-6 for o in c.ops)


def to_pptx(slides: list[Canvas], names: list[str], out: Path) -> None:
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.oxml.ns import qn
    from pptx.util import Emu, Inches, Pt

    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(W), Inches(H)
    blank = prs.slide_layouts[6]

    def font(run, size, color, bold):
        run.font.size, run.font.bold = Pt(size), bold
        run.font.color.rgb = RGBColor.from_string(color)
        run.font.name = FONT
        rpr = run._r.get_or_add_rPr()
        for tag in ("a:ea", "a:cs"):
            el = rpr.find(qn(tag))
            if el is None:
                el = rpr.makeelement(qn(tag), {})
                rpr.append(el)
            el.set("typeface", FONT)

    for c, name in zip(slides, names):
        sl = prs.slides.add_slide(blank)
        ops = [o for o in c.ops if o[0] != "line"] + [o for o in c.ops if o[0] == "line"]
        ops = [o for o in ops if o[0] != "oval" and not (o[0] == "text" and _in_oval(o, c))] + \
              [o for o in ops if o[0] == "oval" or (o[0] == "text" and _in_oval(o, c))]
        for op in ops:
            k = op[0]
            if k in ("rect", "oval"):
                _, x, y, w, h, fill, *rest = op
                line = rest[0] if rest else None
                shape = MSO_SHAPE.OVAL if k == "oval" else MSO_SHAPE.RECTANGLE
                sh = sl.shapes.add_shape(shape, Inches(x), Inches(y), Inches(w), Inches(h))
                sh.shadow.inherit = False
                sh.fill.solid(); sh.fill.fore_color.rgb = RGBColor.from_string(fill)
                if line:
                    sh.line.color.rgb = RGBColor.from_string(line); sh.line.width = Pt(1.25)
                else:
                    sh.line.fill.background()
            elif k == "text":
                _, x, y, w, h, s, size, color, bold, align, valign = op
                tb = sl.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
                tf = tb.text_frame
                tf.word_wrap = True
                tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = Emu(0)
                tf.vertical_anchor = {"t": MSO_ANCHOR.TOP, "m": MSO_ANCHOR.MIDDLE, "b": MSO_ANCHOR.BOTTOM}[valign]
                for j, para in enumerate(s.split("\n")):
                    p = tf.paragraphs[0] if j == 0 else tf.add_paragraph()
                    p.alignment = {"l": PP_ALIGN.LEFT, "c": PP_ALIGN.CENTER, "r": PP_ALIGN.RIGHT}[align]
                    p.line_spacing = 1.15
                    r = p.add_run(); r.text = para; font(r, size, color, bold)
            elif k == "line":
                _, x1, y1, x2, y2, color, width, dash = op
                ln = sl.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1), Inches(x2), Inches(y2))
                ln.line.color.rgb = RGBColor.from_string(color); ln.line.width = Pt(width)
                if dash:
                    from pptx.enum.dml import MSO_LINE
                    ln.line.dash_style = MSO_LINE.DASH
            elif k == "image":
                _, path, x, y, w, h = op
                pic = sl.shapes.add_picture(str(path), Inches(x), Inches(y), Inches(w), Inches(h))
                pic.line.color.rgb = RGBColor.from_string(LINE); pic.line.width = Pt(0.75)
        if NOTES.get(name):
            sl.notes_slide.notes_text_frame.text = NOTES[name]
    prs.save(out)


def export_png(c: Canvas, cw: float, ch: float, out: Path, scale: float = 2.5) -> None:
    """把一張畫布輸出成 PNG（報告書插圖用），版面與簡報完全相同。"""
    from playwright.sync_api import sync_playwright
    doc = (f'<!doctype html><html><head><meta charset="utf-8"><style>html,body{{margin:0;background:#fff}}'
           f'#st{{position:relative;width:{cw*PX:.0f}px;height:{ch*PX:.0f}px}}{SECTION_CSS}</style></head>'
           f'<body><div id="st">{section_markup(c, cw, ch, on=True)}</div></body></html>')
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        pg = b.new_page(viewport={"width": int(cw * PX), "height": int(ch * PX)}, device_scale_factor=scale)
        pg.set_content(doc)
        pg.wait_for_timeout(300)
        pg.locator("#st").screenshot(path=str(out))
        b.close()


def export_figures() -> None:
    c = Canvas()
    blueprint(c, 0.25, 0.3, W - 2 * MX)
    export_png(c, W - 2 * MX + 0.5, BLUEPRINT_H + 0.6, HERE / "figures" / "architecture.png")


def main() -> None:
    out_pptx = Path(sys.argv[sys.argv.index("--out") + 1]) if "--out" in sys.argv else HERE / "presentation.pptx"
    canvases, names = [], []
    total = len(SLIDES)
    for n, fn in enumerate(SLIDES, 1):
        c = Canvas()
        fn(c)
        if fn not in (s_title, s_end):
            footer(c, n, total)
        canvases.append(c); names.append(fn.__name__)
    (HERE / "presentation.html").write_text(to_html(canvases), encoding="utf-8")
    to_pptx(canvases, names, out_pptx)
    export_figures()
    print(f"已輸出 presentation.html、{out_pptx.name}（共 {total} 頁）與報告書圖 1 架構藍圖")


if __name__ == "__main__":
    main()
