"""產生期末發表簡報：presentation.html（互動網頁版）與 presentation.pptx（PowerPoint），兩者由同一份內容產生。

設計原則：白底、黑灰文字、單一強調色；每頁標題即結論，一頁只講一件事，圖表大而清晰。
網頁版提供章節跳轉、縮圖總覽（G）、講者備忘稿（N）、圖片點擊放大（Lightbox）與流程分頁切換。
所有數字與 final-report.md 一致。執行：backend/.venv/bin/python docs/report/build_slides.py
"""
from __future__ import annotations

import html
import json
import sys
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
FIGS = HERE / "figures"
SAMPLES = FIGS / "demo_samples"
SHOTS = HERE.parent / "evidence" / "screenshots"
W, H = 13.333, 7.5          # 16:9，單位英吋
INK, MUTED, LINE, SOFT, ACCENT, WHITE = "111827", "6B7280", "E5E7EB", "F3F4F6", "1D4ED8", "FFFFFF"
GRAY = "9CA3AF"
BORDER = "D1D5DB"
TEAL, AMBER, VIOLET = "0F766E", "B45309", "6D28D9"
FONT = "Microsoft JhengHei"
MX = 0.7                    # 左右邊界
FOOT = "零件檢驗助理｜P76154278 陳羿錦"


# ───────────────────────────── 繪圖抽象：同一組指令輸出到 HTML 與 PPTX ─────────────────────────────
class Canvas:
    def __init__(self):
        self.ops: list[tuple] = []

    def rect(self, x, y, w, h, fill, line=None, line_w=1.25):
        self.ops.append(("rect", x, y, w, h, fill, line, line_w))

    def text(self, x, y, w, h, s, size=16, color=INK, bold=False, align="l", valign="t"):
        self.ops.append(("text", x, y, w, h, s, size, color, bold, align, valign))

    def oval(self, x, y, w, h, fill):
        self.ops.append(("oval", x, y, w, h, fill))

    def line(self, x1, y1, x2, y2, color=LINE, width=1.0, dash=False):
        self.ops.append(("line", x1, y1, x2, y2, color, width, dash))

    def image(self, path, x, y, w, h, caption="", border=LINE, data_id=""):
        iw, ih = Image.open(path).size
        s = min(w / iw, h / ih)
        dw, dh = iw * s, ih * s
        self.ops.append(("image", path, x + (w - dw) / 2, y + (h - dh) / 2, dw, dh, caption, border, data_id))


def header(c: Canvas, kicker: str, title: str):
    c.text(MX, 0.42, W - 2 * MX, 0.3, kicker, 12, ACCENT, True)
    c.text(MX, 0.75, W - 2 * MX, 0.85, title, 27, INK, True)


def footer(c: Canvas, n: int, total: int):
    c.line(MX, H - 0.5, W - MX, H - 0.5, LINE)
    c.text(MX, H - 0.43, 6, 0.3, FOOT, 10, MUTED)
    c.text(W - MX - 1, H - 0.43, 1, 0.3, f"{n} / {total}", 10, MUTED, align="r")


def note(c: Canvas, s: str, y=6.42):
    c.text(MX, y, W - 2 * MX, 0.42, s, 11.5, MUTED)


# ───────────────────────────── 版型 ─────────────────────────────
def hbars(c, x, y, w, rows, vmax, bar_h=0.34, gap=0.22, label_w=2.3, fmt="{:.1f}%", target=None, target_label=""):
    """橫向長條：rows = [(標籤, 數值, 是否強調, 右側附註)]。"""
    has_extra = any(r[3] for r in rows)
    bw = w - label_w - (2.6 if has_extra else 1.0)
    if target is not None:
        tx = x + label_w + bw * target / vmax
        c.line(tx, y - 0.14, tx, y + len(rows) * (bar_h + gap) - gap + 0.1, MUTED, 1, dash=True)
        c.text(tx - 1.5, y - 0.46, 3, 0.28, target_label, 11, MUTED, align="c")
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
    bw, gap, y = 2.55, 0.42, 2.25
    for i, (a, b, d) in enumerate(steps):
        x = MX + i * (bw + gap)
        c.rect(x, y, bw, 2.0, WHITE, line=INK)
        c.text(x + 0.25, y + 0.2, bw - 0.5, 0.3, f"STEP {i + 1}", 11, MUTED, True)
        c.text(x + 0.25, y + 0.5, bw - 0.5, 0.5, a, 24, INK, True)
        c.text(x + 0.25, y + 1.05, bw - 0.5, 0.3, b, 13, ACCENT, True)
        c.text(x + 0.25, y + 1.35, bw - 0.5, 0.6, d, 12, MUTED)
        if i < 3:
            c.text(x + bw, y + 0.75, gap, 0.5, "→", 22, MUTED, align="c")
    c.text(MX, 4.68, 0.78, 0.52, "輸出", 13, MUTED, True, valign="m")
    outs = [("已知類別", True), ("不確定", False), ("未見零件", False)]
    for i, (o, hi) in enumerate(outs):
        x = MX + 0.92 + i * 2.1
        c.rect(x, 4.68, 1.9, 0.52, ACCENT if hi else WHITE, line=None if hi else INK)
        c.text(x, 4.68, 1.9, 0.52, o, 15, WHITE if hi else INK, True, align="c", valign="m")
    c.text(MX + 7.25, 4.68, 4.65, 0.52, "→ 全部交由現場人員確認", 15, INK, True, valign="m")
    c.rect(MX, 5.6, W - 2 * MX, 0.7, SOFT)
    c.text(MX + 0.3, 5.6, W - 2 * MX - 0.6, 0.7, "新增料號 ＝ 拍少量樣本 ＋ 人工核准，不需要標註，也不需要訓練。", 16, INK, True, valign="m")


def _box(c, x, y, w, h, name, sub="", style="n"):
    """藍圖方塊：n 一般、a 強調外框、f 強調實心。"""
    fill = ACCENT if style == "f" else WHITE
    c.rect(x, y, w, h, fill, line=None if style == "f" else (ACCENT if style == "a" else BORDER))
    tc, sc = (WHITE, "DBEAFE") if style == "f" else (INK, MUTED)
    if sub:
        c.text(x + 0.05, y + 0.12, w - 0.1, 0.24, name, 11.5, tc, True, align="c")
        c.text(x + 0.05, y + 0.37, w - 0.1, 0.21, sub, 9, sc, align="c")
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


def _badge(c, cx, cy, n, d=0.25):
    c.oval(cx - d / 2, cy - d / 2, d, d, ACCENT)
    c.text(cx - d / 2, cy - d / 2, d, d, str(n), 9.5, WHITE, True, align="c", valign="m")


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
    mx, mw = X + lw + 0.14, Wd - lw - 0.14 - 0.4 - ew
    layers = [("使用者", "現場與管理"), ("前端介面", "React 18＋TypeScript"), ("後端服務", "FastAPI＋SQLAlchemy"),
              ("代理與治理", "MCP（JSON-RPC 2.0）"), ("視覺引擎", "純推論，不訓練"), ("資料儲存", "PostgreSQL＋pgvector")]
    ys = [Y + i * (rh + g) for i in range(6)]
    for i, (a, b) in enumerate(layers):
        c.text(X, ys[i] + 0.09, lw, 0.28, a, 12.5, ACCENT if i == 3 else INK, True)
        c.text(X, ys[i] + 0.36, lw, 0.22, b, 9, MUTED)
    c.line(X + lw + 0.02, Y, X + lw + 0.02, Y + BLUEPRINT_H, LINE)
    r1 = _row(c, mx, ys[0], mw, rh, [("現場人員", "拍照、提問、確認數量"), ("核准與管理", "核准寫入、工具開關、模型設定")])
    r2 = _row(c, mx, ys[1], mw, rh, [("問助理",), ("零件類別",), ("新類別核准",), ("檢驗紀錄",), ("工單",), ("資料集",), ("助理能做的事",), ("模型設定",)])
    r3 = _row(c, mx, ys[2], mw, rh, [("API 路由", "8 組 51 條"), ("業務服務", "交易與規則"), ("即時步驟推送", "串流回應"),
                                     ("結構化日誌", "request_id")])
    r4 = _row(c, mx, ys[3], mw, rh, [("人工核准閘門", "寫入先暫停", "f"), ("工具協調守衛", "停用、依賴、重試", "a"),
                                     ("MCP 伺服器", "9 個工具", "a"), ("代理執行器", "系統提示＋Skills", "a")], arrow="←")
    r5 = _row(c, mx, ys[4], mw, rh, [("定位", "OWLv2"), ("遮罩", "MobileSAM"), ("特徵", "DINOv2 ViT-S/14"),
                                     ("判定", "1-NN＋LOO 門檻"), ("未見聚類", "候選分群")], arrow="→")
    r6 = _row(c, mx, ys[5], mw, rh, [("關聯表", "20 張業務表"), ("向量表", "6 張，HNSW 索引"), ("檔案", "照片、遮罩、PDF 報表"),
                                     ("版本遷移", "Alembic")])
    for a, b in [(r1[0], r2[0]), (r2[0], r3[0]), (r3[0], r4[3]), (r4[1], r5[0]), (r5[3], r6[0])]:
        _link(c, a, b)
    for n, bx in enumerate([r1[0], r3[0], r4[3], r4[2], r5[0], r6[0], r4[0]], 1):
        _badge(c, bx[0] + 0.16, bx[1] - 0.06, n, d=0.22)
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
    header(c, "03　架構", "系統架構藍圖：六層分工，代理只能經由 MCP 工具存取視覺與資料")
    blueprint(c, MX, 1.84, W - 2 * MX)


def s_request(c: Canvas):
    header(c, "03　架構", "一次點交請求的路徑：每一步都經過工具與守衛")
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
    rw = W - MX - x
    c.line(x - 0.35, 1.95, x - 0.35, 6.25, LINE)
    c.text(x, 1.95, rw, 0.35, "唯讀工具（6）", 14, MUTED, True)
    ro = ["locate_parts　找零件", "classify_parts　辨識並比對工單", "find_similar　找相似樣本",
          "get_expected_list　查工單", "generate_report　產生報表", "query_tool_calls　查執行紀錄"]
    for i, t in enumerate(ro):
        c.text(x, 2.35 + i * 0.4, rw, 0.38, t, 13, INK)
    c.text(x, 4.95, rw, 0.35, "寫入工具（2）：一律等人工核准", 14, ACCENT, True)
    for i, t in enumerate(["propose_class　送審建立新類別", "add_sample　新增樣本"]):
        c.text(x, 5.35 + i * 0.4, rw, 0.38, t, 13, INK)


def s_database(c: Canvas):
    header(c, "03　資料庫", "關聯資料與向量同庫：26 張表、17 項約束與 4 個 HNSW 索引")
    c.image(FIGS / "er-diagram.png", MX, 1.72, 8.65, 5.10,
            caption="資料庫實體關聯模型（PostgreSQL 16＋pgvector，共 26 張表）")
    x = MX + 8.95
    rw = W - MX - x
    cards = [
        ("19 業務表＋6 向量表", "連同 Alembic 版本表共 26 張；單一交易維持樣本、類別與門檻同步。"),
        ("17 個具名 CHECK 約束", "於資料庫層限制狀態、數量與相似度範圍，杜絕非法值寫入。"),
        ("4 個 HNSW 餘弦索引", "分表保存 384／768 維特徵，支援 1-NN 檢索與未見候選聚類。"),
        ("稽核保留與金鑰加密", "刪對話保留檢驗與工具紀錄；服務金鑰以 Fernet 加密不回傳。"),
    ]
    for i, (t, d) in enumerate(cards):
        y = 1.78 + i * 1.24
        c.line(x, y, x + rw, y, ACCENT if i == 0 else LINE, 1.5 if i == 0 else 1.0)
        c.text(x, y + 0.12, rw, 0.32, t, 14, ACCENT if i == 0 else INK, True)
        c.text(x, y + 0.46, rw, 0.68, d, 11.5, MUTED)


def s_workflows(c: Canvas):
    header(c, "04　流程", "三大核心運作流程：點交確認、未見核准與工具治理")
    c.image(FIGS / "workflow.png", MX, 1.68, W - 2 * MX, 4.25,
            caption="流程一：場景點交與人工確認（網頁版可點選下方按鈕切換三張流程圖，點圖放大）",
            data_id="wf-main")
    items = [
        ("流程一｜場景點交與人工確認", "定位 → 遮罩 → 1-NN → 工單比對 → 雙軌人工確認補登"),
        ("流程二｜未見發現與人工核准", "未見聚類（≥0.80）→ 相似預檢 → 核准卡 → 重算 LOO 門檻"),
        ("流程三｜MCP 安全治理迴圈", "tools/list 過濾 → 守衛檢查 → 寫入暫停 → 紀錄稽核"),
    ]
    cw = (W - 2 * MX - 0.36) / 3
    for i, (t, d) in enumerate(items):
        x = MX + i * (cw + 0.18)
        c.rect(x, 6.08, cw, 0.72, SOFT if i > 0 else WHITE, line=ACCENT if i == 0 else BORDER)
        c.text(x + 0.12, 6.13, cw - 0.24, 0.26, t, 11.5, ACCENT if i == 0 else INK, True)
        c.text(x + 0.12, 6.41, cw - 0.24, 0.34, d, 9.5, MUTED)


def s_governance(c: Canvas):
    header(c, "04　治理", "四道安全機制：寫入要人核准，停用的功能無法繞過")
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
    header(c, "05　展示", "拍一張照片，系統比對工單，未見零件須人工核准")
    iw = (W - 2 * MX - 0.45) / 2
    for i, (f, cap) in enumerate([("t02.png", "場景照片與工單 W-0006 比對，逐類列出差異並標示不確定"),
                                  ("stage-6-approval-pending.png", "未見零件送審：暫停等待人員按下核准才建立新類別")]):
        x = MX + i * (iw + 0.45)
        c.image(SHOTS / f, x, 1.75, iw, 4.35, caption=cap)
        c.text(x, 6.20, iw, 0.38, cap, 13.5, INK, align="c")


def s_demo2(c: Canvas):
    header(c, "05　展示", "點交結果可人工更正補登，工具開關與失敗處理全程留痕")
    iw = (W - 2 * MX - 0.45) / 2
    for i, (f, cap) in enumerate([("stage11_confirm.png", "檢驗紀錄：修改數量、補登漏檢類別並留存確認時間戳"),
                                  ("stage-8-tools-overview.png", "助理能做的事：8 個工具個別啟停與最近失敗處理紀錄")]):
        x = MX + i * (iw + 0.45)
        c.image(SHOTS / f, x, 1.75, iw, 4.35, caption=cap)
        c.text(x, 6.20, iw, 0.38, cap, 13.5, INK, align="c")


DEMO_SAMPLES = [
    ("01_known_cls25.jpg", "01 類別 25", BORDER, "已知單件｜類別 25（1-NN 0.97）"),
    ("02_known_cls26.jpg", "02 類別 26", BORDER, "已知單件｜類別 26"),
    ("03_known_cls27.jpg", "03 類別 27", BORDER, "已知單件｜類別 27"),
    ("04_known_cls28.jpg", "04 類別 28", BORDER, "已知單件｜類別 28"),
    ("05_known_cls29.jpg", "05 類別 29", BORDER, "已知單件｜類別 29"),
    ("06_known_cls30.jpg", "06 類別 30", BORDER, "已知單件｜類別 30"),
    ("07_known_cls31.jpg", "07 類別 31", BORDER, "已知單件｜類別 31"),
    ("08_known_cls32.jpg", "08 類別 32", BORDER, "已知單件｜類別 32"),
    ("09_known_cls33.jpg", "09 類別 33", BORDER, "已知單件｜類別 33"),
    ("10_known_cls34.jpg", "10 類別 34", BORDER, "已知單件｜類別 34"),
    ("11_known_cls39.jpg", "11 類別 39", BORDER, "已知單件｜類別 39"),
    ("12_known_cls43.jpg", "12 類別 43", BORDER, "已知單件｜類別 43"),
    ("13_known_cls45.jpg", "13 類別 45", BORDER, "已知單件｜類別 45"),
    ("14_known_cls47.jpg", "14 類別 47", BORDER, "已知單件｜類別 47"),
    ("15_known_cls48.jpg", "15 類別 48", BORDER, "已知單件｜類別 48"),
    ("16_unseen_A_view1.jpg", "16 未見 A-1", ACCENT, "未見 A 組（物件 18 視角 1）｜同組相似度 0.969"),
    ("17_unseen_A_view2.jpg", "17 未見 A-2", ACCENT, "未見 A 組（物件 18 視角 2）｜核准後再辨識"),
    ("18_unseen_A_view3.jpg", "18 未見 A-3", ACCENT, "未見 A 組（物件 18 視角 3）｜核准後再辨識"),
    ("19_unseen_B_view1.jpg", "19 未見 B-1", TEAL, "未見 B 組（物件 28 視角 1）｜同組相似度 0.982"),
    ("20_unseen_B_view2.jpg", "20 未見 B-2", TEAL, "未見 B 組（物件 28 視角 2）｜候選聚類同群"),
    ("21_unseen_B_view3.jpg", "21 未見 B-3", TEAL, "未見 B 組（物件 28 視角 3）｜候選聚類同群"),
    ("22_unseen_C_view1.jpg", "22 未見 C-1", AMBER, "未見 C 組（物件 30 視角 1）｜同組相似度 0.924"),
    ("23_unseen_C_view2.jpg", "23 未見 C-2", AMBER, "未見 C 組（物件 30 視角 2）｜候選聚類同群"),
    ("24_unseen_D_view1.jpg", "24 未見 D-1", VIOLET, "未見 D 組（物件 2 視角 1）｜同組相似度 0.967"),
    ("25_unseen_D_view2.jpg", "25 未見 D-2", VIOLET, "未見 D 組（物件 2 視角 2）｜候選聚類同群"),
    ("26_scene_W0002.jpg", "26 場景 W-0002", INK, "多零件場景｜工單 W-0002（類別 28、29、30 各 1）"),
    ("27_scene_W0006.jpg", "27 場景 W-0006", INK, "多零件場景｜工單 W-0006（類別 29、30、34 各 1、類別 33 共 2）"),
    ("28_scene_W0001.jpg", "28 場景 W-0001", INK, "多零件場景｜工單 W-0001（類別 45、48 各 1）"),
    ("29_edge_oversized.jpg", "29 超大照片", MUTED, "邊界情境｜2160×1620 超尺寸照片自動縮小重試"),
    ("30_edge_blank.jpg", "30 空白照片", MUTED, "邊界情境｜純灰空白照片誠實回報未找到零件"),
]


def s_samples(c: Canvas):
    header(c, "05　展示｜30 張展示樣本集", "可重現驗證樣本：15 已知、4 組未見多視角、3 場景與 2 邊界")
    # 群組圖例
    legend = [("已知單件（01–15）", BORDER), ("未見 A（16–18）", ACCENT), ("未見 B（19–21）", TEAL),
              ("未見 C（22–23）", AMBER), ("未見 D（24–25）", VIOLET), ("場景／邊界（26–30）", INK)]
    lx = MX
    for txt, col in legend:
        c.rect(lx, 1.66, 0.14, 0.14, col)
        w_est = len(txt) * 0.14 + 0.35
        c.text(lx + 0.2, 1.60, w_est, 0.26, txt, 10.5, MUTED, valign="m")
        lx += w_est + 0.18
    cols, rows = 10, 3
    gx, gy = 0.08, 0.10
    cw = (W - 2 * MX - (cols - 1) * gx) / cols
    ch = 1.38
    y0 = 1.98
    for idx, (fname, lab, col, cap) in enumerate(DEMO_SAMPLES):
        r, cl = divmod(idx, cols)
        x = MX + cl * (cw + gx)
        y = y0 + r * (ch + gy)
        c.rect(x, y, cw, ch, WHITE, line=col, line_w=1.5 if col != BORDER else 1.0)
        c.image(SAMPLES / fname, x + 0.04, y + 0.04, cw - 0.08, ch - 0.34, caption=cap, border=WHITE)
        c.text(x + 0.02, y + ch - 0.28, cw - 0.04, 0.25, lab, 8.5, INK if col != BORDER else MUTED,
               bold=(col != BORDER), align="c", valign="m")
    note(c, "未見四組同組視角相似度 0.924–0.982（高於聚類門檻 0.80），可用以展示送審核准後同類再辨識；網頁版點縮圖可放大檢視。", 6.44)


def s_kpis(c: Canvas):
    header(c, "06　結果", "計畫書表 7 六項量測目標，全數達成")
    k = [("95.63%", "5 張樣本分類準確率", "目標 ≥ 85%，且高於 ResNet50（95.42%）"),
         ("97.71%", "相似檢索第一名同類", "目標 ≥ 90%"),
         ("0.83%", "已知零件誤判為未見", "目標 ≤ 10%"),
         ("63.10%", "零件定位召回率", "目標 ≥ 60%（報告用 150 張場景）"),
         ("1.33 秒", "每張影像推論（p95 1.42 秒）", "目標 ≤ 2 秒；GTX 1060 6 GB"),
         ("95.0%／90.0%", "雲端助理工具選對／任務完成", "目標 ≥ 85%／≥ 80%；兩輪皆超過")]
    cw, ch = (W - 2 * MX - 0.8) / 3, 2.0
    for i, (big, lab, tgt) in enumerate(k):
        x = MX + (i % 3) * (cw + 0.4)
        y = 1.95 + (i // 3) * (ch + 0.3)
        c.line(x, y, x + cw, y, LINE, 1)
        c.text(x, y + 0.15, cw, 0.72, big, 36, ACCENT, True)
        c.text(x, y + 0.96, cw, 0.38, lab, 16, INK, True)
        c.text(x, y + 1.40, cw, 0.5, tgt, 12, MUTED)


def s_kshot(c: Canvas):
    header(c, "06　結果｜E1 少樣本分類", "樣本越少，DINOv2 的優勢越明顯")
    xs = ["1", "3", "5", "10", "24"]
    ser = [("DINOv2 ViT-S/14（採用）", [53.96, 92.92, 95.63, 96.25, 97.71], ACCENT),
           ("ResNet50（ImageNet 監督式）", [45.83, 88.33, 95.42, 95.63, 98.13], GRAY)]
    px, py, pw, ph, lo, hi = MX + 0.85, 1.95, 6.45, 3.85, 40, 100
    for v in (40, 60, 80, 100):
        yy = py + ph - (v - lo) / (hi - lo) * ph
        c.line(px, yy, px + pw, yy, LINE)
        c.text(px - 0.75, yy - 0.13, 0.62, 0.24, f"{v}%", 11, MUTED, align="r", valign="m")
    step = pw / (len(xs) - 1)
    for i, xl in enumerate(xs):
        c.text(px + i * step - 0.35, py + ph + 0.16, 0.7, 0.28, xl + " 張", 12, MUTED, align="c")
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
        c.text(x + 1.0, y, W - MX - x - 1.0, 0.72, b, 14, MUTED)
    note(c, "480 張已知單件測試圖；不宣稱 DINOv2 全面勝出，優勢集中在新料號剛上線、樣本最少的時候。")


def s_improve(c: Canvas):
    header(c, "06　結果｜分類設定比較", "前景緊密裁切＋逐樣本比對，讓辨識大幅提升")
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
    header(c, "06　結果｜E5 定位做法", "OWLv2 召回與精確率兼顧，誤報最少")
    m = ["OWL-ViT", "MobileSAM 自動遮罩", "OWLv2（採用）"]
    rec, pre, fp = [56.55, 62.60, 63.10], [69.43, 13.39, 80.10], [1.67, 27.21, 1.05]
    half = (W - 2 * MX - 0.6) / 2
    for j, (title, vals) in enumerate([("召回率", rec), ("精確率", pre)]):
        x = MX + j * (half + 0.6)
        c.text(x, 1.92, half, 0.38, title, 18, INK, True)
        hbars(c, x, 2.52, half, [(m[i], vals[i], i == 2, "") for i in range(3)], 100, label_w=2.5)
    c.text(MX, 4.48, 3, 0.36, "每張誤報數", 18, INK, True)
    for i in range(3):
        x = MX + i * 3.9
        c.text(x, 4.92, 3.6, 0.56, f"{fp[i]:.2f}", 30, ACCENT if i == 2 else MUTED, True)
        c.text(x, 5.60, 3.6, 0.34, m[i], 13, INK if i == 2 else MUTED, i == 2)
    note(c, "門檻只用調整用 50 張場景選定（OWLv2 為 0.24），數值來自另外 150 張報告用場景；不使用包含抑制，只移除包住多個零件的大框。", 6.25)


def s_latency(c: Canvas):
    header(c, "06　結果｜E8 速度與記憶體", "每張 1.33 秒，6 GB 消費級顯示卡就能執行")
    segs = [("定位 OWLv2", 1144.5, ACCENT), ("遮罩", 133.5, INK), ("特徵", 46.1, MUTED), ("分類", 3.7, GRAY)]
    x0, y0, bw, vmax = MX, 2.68, W - 2 * MX - 0.2, 2000
    c.text(x0, 1.78, 5.5, 0.32, "每張平均耗時（毫秒）", 16, INK, True)
    c.rect(x0, y0, bw, 0.64, SOFT)
    x = x0
    for lab, v, col in segs:
        w = max(0.04, bw * v / vmax)
        c.rect(x, y0, w, 0.64, col)
        x += w
    c.text(x0 + 0.2, y0, 4, 0.64, "平均 1328 ms", 18, WHITE, True, valign="m")
    p95 = x0 + bw * 1417 / vmax
    c.line(p95, y0 - 0.14, p95, y0 + 0.76, INK, 2)
    c.text(p95 - 1.0, 2.18, 2.0, 0.28, "p95 1417 ms", 12, INK, True, align="c")
    c.line(x0 + bw, y0 - 0.14, x0 + bw, y0 + 0.76, MUTED, 1, dash=True)
    c.text(x0 + bw - 2.0, 2.18, 2.0, 0.28, "目標 2000 ms", 12, MUTED, align="r")
    for i, (lab, v, col) in enumerate(segs):
        xx = x0 + i * 2.65
        c.rect(xx, y0 + 0.90, 0.2, 0.2, col)
        c.text(xx + 0.28, y0 + 0.85, 2.3, 0.3, f"{lab} {v:g}", 12, MUTED, valign="m")
    c.text(MX, 4.35, 8, 0.36, "顯示記憶體", 16, INK, True)
    for i, (big, lab) in enumerate([("727.88 MiB", "三個模型同時常駐"), ("2596.17 MiB", "完整評測峰值"), ("6143.88 MiB", "顯示卡總量")]):
        xx = MX + i * 3.9
        c.text(xx, 4.80, 3.6, 0.54, big, 26, ACCENT if i == 0 else INK, True)
        c.text(xx, 5.44, 3.6, 0.34, lab, 13, MUTED)
    note(c, "與其他服務共用顯示卡、CPU 同時滿載時，p95 升到 3.99 秒，超過目標；部署時顯示卡宜專供本系統使用。", 6.25)


def s_agent(c: Canvas):
    header(c, "06　結果｜對話代理 40 題評測", "雲端 Claude 兩輪皆超過門檻，本機 3B 模型串不起多工具")
    rows = [("Haiku　第一輪", 90.0, True, "工具 95.0%"), ("Haiku　第二輪", 82.5, True, "工具 92.5%"),
            ("Sonnet　第一輪", 82.5, True, "工具 95.0%"), ("Sonnet　第二輪", 90.0, True, "工具 95.0%"),
            ("qwen2.5:3b　第二輪", 32.5, False, "工具 50.0%"), ("qwen2.5:3b　重複", 35.0, False, "工具 55.0%")]
    c.text(MX, 1.80, 5.0, 0.34, "任務完成率", 16, INK, True)
    hbars(c, MX, 2.75, 8.8, rows, 100, bar_h=0.3, gap=0.2, label_w=2.6, target=80, target_label="門檻 80%")
    x = MX + 9.3
    for i, (a, b) in enumerate([("名次互換", "兩模型兩輪合計完成皆為 69/80，分不出優劣"),
                                ("多工具串接", "3B 模型的 multi 類兩次皆 0/8"),
                                ("服務限制", "Gemini、Gemma 兩輪皆遇 HTTP 429／503，分數不代表能力")]):
        y = 2.0 + i * 1.25
        c.text(x, y, W - MX - x, 0.38, a, 16, INK, True)
        c.text(x, y + 0.42, W - MX - x, 0.78, b, 13, MUTED)
    note(c, "40 題自建題庫（五類各 8 題），以固定規則自動評分；不使用語言模型評審。", 6.25)


def s_human(c: Canvas):
    header(c, "07　討論與價值", "工單比對只有 40.67%，所以最後一步交給人")
    c.text(MX, 2.0, 5, 1.15, "40.67%", 64, ACCENT, True)
    c.text(MX, 3.25, 5, 0.38, "密集遮擋場景的工單比對正確率", 16, INK, True)
    c.text(MX, 3.70, 5, 0.85, "150 張場景中 61 張正確；只要漏框或多框一個零件，整張工單就判錯。", 14, MUTED)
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
    c.text(MX + 0.3, 1.5, 11, 0.4, "08　結論", 14, ACCENT, True)
    c.text(MX + 0.3, 1.95, 11.5, 1.0, "不訓練也能上線：系統找候選，人來做決定", 34, INK, True)
    pts = ["免訓練管線達成計畫書表 7 全部六項目標，6 GB 顯示卡每張 1.33 秒",
           "MCP 工具治理：寫入必經人工核准、停用不可繞過、金鑰不外洩",
           "未來：以真實產線照片驗證、建立獨立保留集、用人工更正回饋補充樣本"]
    for i, p in enumerate(pts):
        y = 3.35 + i * 0.75
        c.rect(MX + 0.3, y + 0.14, 0.12, 0.12, ACCENT)
        c.text(MX + 0.65, y, 11, 0.6, p, 18, INK)
    c.text(MX + 0.3, 5.75, 6, 0.9, "Q & A", 40, INK, True)


SLIDES = [
    s_title, s_problem, s_pipeline, s_blueprint, s_request, s_database,
    s_workflows, s_governance, s_demo, s_demo2, s_samples,
    s_kpis, s_kshot, s_improve, s_locate, s_latency, s_agent, s_human, s_end,
]

# 網頁版互動章節導覽（對應投影片索引 0-based）
CHAPTERS = [
    ("封面", 0), ("問題", 1), ("方法", 2), ("架構與資料", 3),
    ("流程與治理", 6), ("實機展示", 8), ("實驗結果", 11), ("結論", 17),
]

SLIDE_TITLES = [
    "封面｜零件檢驗助理",
    "01 問題｜人工目視痛點",
    "02 方法｜四步免訓練視覺管線",
    "03 架構｜六層系統架構藍圖",
    "03 架構｜一次點交請求與 8 個工具",
    "03 資料庫｜26 張表與 ER 模型",
    "04 流程｜三大核心運作流程",
    "04 治理｜四大安全機制",
    "05 展示｜場景點交與核准卡",
    "05 展示｜人工確認與工具開關",
    "05 展示｜30 張可重現展示樣本",
    "06 結果｜表 7 六項目標總覽",
    "06 結果｜E1 少樣本分類",
    "06 結果｜分類設定比較",
    "06 結果｜E5 定位做法比較",
    "06 結果｜E8 推論速度與記憶體",
    "06 結果｜對話代理 40 題評測",
    "07 討論｜工單比對限制與人機協作",
    "08 結論｜總結與未來展望",
]

NOTES = {
    "s_title": "開場：一句話說明系統——拍照加自然語言完成零件點交，不需要訓練模型。",
    "s_problem": "三個痛點對應三個設計：開放集辨識、少樣本、免訓練。",
    "s_pipeline": "四步皆為推論，新增類別只要拍樣本並經人工核准。",
    "s_blueprint": "由上而下六層：使用者、前端、後端、代理與治理、視覺引擎、資料儲存；右側為可切換的外部模型服務。藍色編號 1–7 是一次點交請求的路徑，下一頁逐步說明。視覺引擎不匯入資料庫與 API，評測與上線共用同一份程式。",
    "s_request": "代理沒有直接存取資料庫的能力，所有操作都經過 8 個 MCP 工具，便於稽核與停用；第 4 步與第 7 步是治理的關鍵。",
    "s_database": "PostgreSQL 16 加上 pgvector，將 19 張業務表與 6 張向量表放在同一個資料庫，外鍵與單一交易確保刪樣本或核准建類後門檻立即同步；四個 HNSW 索引加速餘弦檢索。",
    "s_workflows": "三大核心流程：一、場景點交與人工確認（定位、遮罩、特徵、1-NN、工單比對與雙軌確認）；二、未見發現與人工核准（聚類門檻 0.80、與既有類別相似度預檢 0.85、核准後重算 LOO 門檻）；三、MCP 安全治理迴圈（每輪即時過濾停用工具、守衛阻斷與寫入暫停）。",
    "s_governance": "評測中以 A17–A24、A27–A29、A40、A30 分別檢驗這四項機制。",
    "s_demo": "左：場景比對工單 W-0006；右：未見零件送審卡，人員按下核准後才建立新類別。",
    "s_demo2": "左：檢驗紀錄人工確認與補登漏檢類別，送出後留存時間戳；右：8 個工具個別啟停與最近失敗處理紀錄。",
    "s_samples": "30 張展示樣本涵蓋 15 個已知類別、4 組多視角未見零件（A–D 組同組相似度 0.924–0.982）、3 張多零件工單場景與 2 張邊界照片（超大照片與純灰空白圖）。",
    "s_kpis": "六項目標都達成，但目標 3 只代表已知零件很少被誤判，不保證能抓到所有新零件（未見直接檢出 51.67%）。",
    "s_kshot": "DINOv2 ViT-B/14 結果與 ViT-S/14 幾乎相同，預設採較快的 ViT-S/14。",
    "s_improve": "改良來自兩點：樣本前景裁緊使外觀與實際裁切一致；1-NN 取最像的那張而非類別平均。",
    "s_locate": "MobileSAM 自動遮罩召回接近，但每張 27 個誤報、每張近 8 秒，不適合當定位器。",
    "s_latency": "量測時顯示卡上沒有其他常駐服務；與其他服務共用顯示卡且 CPU 滿載時 p95 會升至 3.99 秒。",
    "s_agent": "第一輪 qwen 因本機服務未啟動而全失敗；第二輪確認服務正常後重測，取得真實分數。",
    "s_human": "這是設計取捨：視覺尚無法取代人工判斷時，讓系統做高召回，讓人負責最終數量。",
    "s_end": "謝謝，歡迎提問。",
}


# ───────────────────────────── HTML 輸出 ─────────────────────────────
PX = 96  # 每英吋畫素


def _esc(s):
    return html.escape(s).replace("\n", "<br>")


def section_markup(c: Canvas, cw: float = W, ch: float = H, on: bool = False, interactive: bool = False) -> str:
    parts, svg = [], []
    for op in c.ops:
        k = op[0]
        if k in ("rect", "oval"):
            _, x, y, w, h, fill, *rest = op
            line = rest[0] if rest else None
            lw = rest[1] if len(rest) > 1 else 1.25
            b = f"border:{lw}px solid #{line};" if line else ""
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
            _, path, x, y, w, h, cap, border, data_id = op
            rel = Path(path).resolve().relative_to(HERE.parent).as_posix()
            cls = ' class="zoomable"' if interactive else ""
            did = f' id="{data_id}"' if data_id else ""
            dcap = f' data-cap="{html.escape(cap)}"' if cap else ""
            bdr = f"border:1px solid #{border};" if border and border != WHITE else ""
            parts.append(f'<img{did}{cls}{dcap} src="../{rel}" style="left:{x*PX:.1f}px;top:{y*PX:.1f}px;width:{w*PX:.1f}px;height:{h*PX:.1f}px;{bdr}" alt="{html.escape(cap)}">')
    svg_el = f'<svg width="{cw*PX:.0f}" height="{ch*PX:.0f}">{"".join(svg)}</svg>'
    # 流程分頁互動覆蓋按鈕（僅 HTML 簡報第 7 頁啟用）
    extra = ""
    if interactive and any(op[0] == "image" and op[8] == "wf-main" for op in c.ops):
        cw_card = (W - 2 * MX - 0.36) / 3
        btns = []
        wfs = [
            ("../report/figures/workflow.png", "流程一：場景點交與人工確認"),
            ("../report/figures/workflow-2.png", "流程二：未見零件發現與人工核准"),
            ("../report/figures/workflow-3.png", "流程三：MCP 工具安全治理與多輪代理執行"),
        ]
        for idx, (src, cap) in enumerate(wfs):
            bx = (MX + idx * (cw_card + 0.18)) * PX
            btns.append(
                f'<button type="button" class="wf-hit{" active" if idx == 0 else ""}" '
                f'data-src="{src}" data-cap="{html.escape(cap)}" '
                f'style="left:{bx:.1f}px;top:{6.08*PX:.1f}px;width:{cw_card*PX:.1f}px;height:{0.72*PX:.1f}px" '
                f'aria-label="切換至{html.escape(cap)}"></button>'
            )
        extra = "".join(btns)
    return f'<section class="s{" on" if on else ""}">{"".join(parts)}{svg_el}{extra}</section>'


SECTION_CSS = """section.s{position:absolute;inset:0;background:#fff;display:none;font-family:"Microsoft JhengHei","Noto Sans TC","PingFang TC",sans-serif}
section.s.on{display:block}
section.s>div,section.s>img,section.s>svg,section.s>button{position:absolute}
section.s>svg{left:0;top:0;pointer-events:none}
.t{display:flex;flex-direction:column;line-height:1.35;letter-spacing:.01em}
img{object-fit:contain;background:#fff}"""


def to_html(slides: list[Canvas], names: list[str]) -> str:
    secs = [section_markup(c, on=(n == 0), interactive=True) for n, c in enumerate(slides)]
    notes_json = json.dumps([NOTES.get(nm, "") for nm in names], ensure_ascii=False)
    titles_json = json.dumps(SLIDE_TITLES, ensure_ascii=False)
    chapters_json = json.dumps(CHAPTERS, ensure_ascii=False)
    return f"""<!doctype html>
<html lang="zh-Hant"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>零件檢驗助理｜期末發表</title>
<style>
html,body{{margin:0;height:100%;background:#E5E7EB;overflow:hidden;font-family:"Microsoft JhengHei","Noto Sans TC","PingFang TC",sans-serif}}
#stage{{position:absolute;left:50%;top:calc(50% - 22px);width:{W*PX:.0f}px;height:{H*PX:.0f}px;transform-origin:0 0;box-shadow:0 8px 32px rgba(17,24,39,.12)}}
{SECTION_CSS}
img.zoomable{{cursor:zoom-in;transition:box-shadow .15s ease}}
img.zoomable:hover{{box-shadow:0 0 0 2px #1D4ED8}}
.wf-hit{{background:transparent;border:2px solid transparent;cursor:pointer;padding:0;z-index:10;box-sizing:border-box}}
.wf-hit:hover{{border-color:#93C5FD}}
.wf-hit.active{{border-color:#1D4ED8}}
#bar{{position:fixed;left:0;right:0;bottom:0;height:44px;background:#fff;border-top:1px solid #E5E7EB;display:flex;align-items:center;justify-content:space-between;padding:0 16px;gap:12px;z-index:50;font-size:13px;color:#374151;user-select:none}}
#prog{{position:fixed;left:0;bottom:44px;height:3px;background:#1D4ED8;transition:width .2s ease;z-index:51}}
.ch-nav,.ctrl{{display:flex;align-items:center;gap:6px}}
.btn{{border:1px solid #D1D5DB;background:#fff;color:#374151;padding:4px 10px;border-radius:4px;cursor:pointer;font-size:12px;font-family:inherit}}
.btn:hover{{border-color:#1D4ED8;color:#1D4ED8}}
.btn.on{{background:#1D4ED8;border-color:#1D4ED8;color:#fff;font-weight:700}}
#counter{{min-width:56px;text-align:center;font-weight:700;color:#111827}}
#notes-box{{position:fixed;left:50%;transform:translateX(-50%);bottom:54px;max-width:860px;width:calc(100% - 48px);background:#111827;color:#F9FAFB;padding:12px 18px;border-radius:6px;font-size:14px;line-height:1.6;display:none;z-index:60;box-shadow:0 10px 28px rgba(0,0,0,.28)}}
#notes-box.open{{display:block}}
#lb{{position:fixed;inset:0;background:rgba(17,24,39,.88);display:none;flex-direction:column;align-items:center;justify-content:center;padding:24px;z-index:100;cursor:zoom-out}}
#lb.open{{display:flex}}
#lb img{{max-width:94vw;max-height:82vh;background:#fff;border-radius:4px;box-shadow:0 12px 40px rgba(0,0,0,.45)}}
#lb-cap{{color:#F9FAFB;margin-top:12px;font-size:15px;text-align:center;max-width:90vw}}
#grid-modal{{position:fixed;inset:0;background:rgba(17,24,39,.82);display:none;align-items:center;justify-content:center;padding:28px;z-index:90}}
#grid-modal.open{{display:flex}}
#grid-inner{{background:#fff;border-radius:8px;max-width:1100px;width:100%;max-height:86vh;overflow:auto;padding:20px 24px}}
#grid-head{{display:flex;justify-content:space-between;align-items:center;margin-bottom:14px;font-size:16px;font-weight:700;color:#111827}}
#grid-list{{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:10px}}
.g-item{{border:1px solid #E5E7EB;border-radius:6px;padding:10px 12px;cursor:pointer;text-align:left;background:#fff;font-family:inherit}}
.g-item:hover{{border-color:#1D4ED8}}
.g-item.cur{{border-color:#1D4ED8;background:#EFF6FF}}
.g-num{{font-size:11px;color:#1D4ED8;font-weight:700}}
.g-ttl{{font-size:13px;color:#111827;margin-top:4px;line-height:1.4}}
@media print{{html,body{{overflow:visible;background:#fff}}#stage{{position:static;transform:none!important;box-shadow:none}}section.s{{display:block;position:relative;page-break-after:always}}#bar,#prog,#notes-box,#lb,#grid-modal{{display:none!important}}}}
</style></head><body>
<div id="stage">{''.join(secs)}</div>
<div id="prog"></div>
<div id="notes-box" role="region" aria-label="講者備忘稿"></div>
<div id="lb" role="dialog" aria-label="圖片放大檢視"><img id="lb-img" src="" alt=""><div id="lb-cap"></div></div>
<div id="grid-modal" role="dialog" aria-label="投影片總覽"><div id="grid-inner"><div id="grid-head"><span>投影片總覽（共 {len(slides)} 頁）</span><button type="button" class="btn" id="grid-close">關閉（Esc）</button></div><div id="grid-list"></div></div></div>
<nav id="bar" aria-label="簡報導覽列">
  <div class="ch-nav" id="ch-nav"></div>
  <div class="ctrl">
    <button type="button" class="btn" id="prev">◀</button>
    <span id="counter">1 / {len(slides)}</span>
    <button type="button" class="btn" id="next">▶</button>
    <button type="button" class="btn" id="btn-grid">總覽 (G)</button>
    <button type="button" class="btn" id="btn-notes">備忘稿 (N)</button>
    <button type="button" class="btn" id="btn-fs">全螢幕 (F)</button>
  </div>
</nav>
<script>
(function(){{
  var S=[].slice.call(document.querySelectorAll('section.s')), i=0, st=document.getElementById('stage');
  var NOTES={notes_json}, TITLES={titles_json}, CHAPTERS={chapters_json};
  var prog=document.getElementById('prog'), ctr=document.getElementById('counter');
  var nbox=document.getElementById('notes-box'), lb=document.getElementById('lb'), lbImg=document.getElementById('lb-img'), lbCap=document.getElementById('lb-cap');
  var gm=document.getElementById('grid-modal'), gl=document.getElementById('grid-list'), chNav=document.getElementById('ch-nav');

  CHAPTERS.forEach(function(ch){{
    var b=document.createElement('button'); b.type='button'; b.className='btn'; b.textContent=ch[0];
    b.addEventListener('click',function(){{go(ch[1]);}});
    chNav.appendChild(b);
  }});
  TITLES.forEach(function(t,idx){{
    var b=document.createElement('button'); b.type='button'; b.className='g-item';
    b.innerHTML='<div class="g-num">第 '+(idx+1)+' 頁</div><div class="g-ttl">'+t+'</div>';
    b.addEventListener('click',function(){{gm.classList.remove('open');go(idx);}});
    gl.appendChild(b);
  }});

  function fit(){{
    var availH=Math.max(200,innerHeight-48);
    var k=Math.min(innerWidth/{W*PX:.0f},availH/{H*PX:.0f});
    st.style.transform='scale('+k+') translate(-50%,-50%)';
  }}
  function activeChapter(idx){{
    var cur=0;
    for(var c=0;c<CHAPTERS.length;c++){{if(idx>=CHAPTERS[c][1])cur=c;}}
    return cur;
  }}
  function go(n){{
    i=Math.max(0,Math.min(S.length-1,n));
    S.forEach(function(s,j){{s.classList.toggle('on',j===i);}});
    ctr.textContent=(i+1)+' / '+S.length;
    prog.style.width=((i+1)/S.length*100)+'%';
    nbox.textContent='備忘稿｜'+(NOTES[i]||'（本頁無備忘稿）');
    var ac=activeChapter(i);
    [].forEach.call(chNav.children,function(b,j){{b.classList.toggle('on',j===ac);}});
    [].forEach.call(gl.children,function(b,j){{b.classList.toggle('cur',j===i);}});
    history.replaceState(null,'','#'+(i+1));
  }}

  document.querySelectorAll('img.zoomable').forEach(function(im){{
    im.addEventListener('click',function(e){{
      e.stopPropagation();
      lbImg.src=im.getAttribute('src');
      lbCap.textContent=im.getAttribute('data-cap')||im.getAttribute('alt')||'';
      lb.classList.add('open');
    }});
  }});
  lb.addEventListener('click',function(){{lb.classList.remove('open');}});

  var wfImg=document.getElementById('wf-main');
  document.querySelectorAll('.wf-hit').forEach(function(btn){{
    btn.addEventListener('click',function(e){{
      e.stopPropagation();
      if(wfImg){{wfImg.setAttribute('src',btn.getAttribute('data-src'));wfImg.setAttribute('data-cap',btn.getAttribute('data-cap'));}}
      document.querySelectorAll('.wf-hit').forEach(function(b){{b.classList.toggle('active',b===btn);}});
    }});
  }});

  document.getElementById('prev').addEventListener('click',function(){{go(i-1);}});
  document.getElementById('next').addEventListener('click',function(){{go(i+1);}});
  document.getElementById('btn-grid').addEventListener('click',function(){{gm.classList.toggle('open');}});
  document.getElementById('grid-close').addEventListener('click',function(){{gm.classList.remove('open');}});
  gm.addEventListener('click',function(e){{if(e.target===gm)gm.classList.remove('open');}});
  document.getElementById('btn-notes').addEventListener('click',function(e){{
    nbox.classList.toggle('open'); e.currentTarget.classList.toggle('on',nbox.classList.contains('open'));
  }});
  document.getElementById('btn-fs').addEventListener('click',function(){{
    if(document.fullscreenElement)document.exitFullscreen();
    else document.documentElement.requestFullscreen&&document.documentElement.requestFullscreen();
  }});

  addEventListener('resize',fit);fit();
  addEventListener('keydown',function(e){{
    if(e.key==='Escape'){{lb.classList.remove('open');gm.classList.remove('open');return;}}
    if(lb.classList.contains('open')||gm.classList.contains('open'))return;
    if(['ArrowRight','PageDown',' '].indexOf(e.key)>=0){{e.preventDefault();go(i+1);}}
    else if(['ArrowLeft','PageUp'].indexOf(e.key)>=0){{e.preventDefault();go(i-1);}}
    else if(e.key==='Home')go(0);
    else if(e.key==='End')go(S.length-1);
    else if(e.key==='g'||e.key==='G')gm.classList.toggle('open');
    else if(e.key==='n'||e.key==='N'){{nbox.classList.toggle('open');document.getElementById('btn-notes').classList.toggle('on',nbox.classList.contains('open'));}}
    else if(e.key==='f'||e.key==='F')document.documentElement.requestFullscreen&&document.documentElement.requestFullscreen();
  }});
  st.addEventListener('click',function(e){{
    if(e.target.closest('img.zoomable,.wf-hit,button'))return;
    go(e.clientX>innerWidth/2?i+1:i-1);
  }});
  var h=parseInt(location.hash.slice(1),10);go(isNaN(h)?0:h-1);
}})();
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
                lw = rest[1] if len(rest) > 1 else 1.25
                shape = MSO_SHAPE.OVAL if k == "oval" else MSO_SHAPE.RECTANGLE
                sh = sl.shapes.add_shape(shape, Inches(x), Inches(y), Inches(w), Inches(h))
                sh.shadow.inherit = False
                sh.fill.solid(); sh.fill.fore_color.rgb = RGBColor.from_string(fill)
                if line:
                    sh.line.color.rgb = RGBColor.from_string(line); sh.line.width = Pt(lw)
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
                _, path, x, y, w, h, _cap, border, _did = op
                pic = sl.shapes.add_picture(str(path), Inches(x), Inches(y), Inches(w), Inches(h))
                if border and border != WHITE:
                    pic.line.color.rgb = RGBColor.from_string(border); pic.line.width = Pt(0.75)
        if NOTES.get(name):
            sl.notes_slide.notes_text_frame.text = NOTES[name]
    prs.save(out)


def export_png(c: Canvas, cw: float, ch: float, out: Path, scale: float = 2.5) -> None:
    """把一張畫布輸出成 PNG（報告書插圖用），版面與簡報完全相同。"""
    from playwright.sync_api import sync_playwright
    doc = (f'<!doctype html><html><head><meta charset="utf-8"><style>html,body{{margin:0;background:#fff}}'
           f'#st{{position:relative;width:{cw*PX:.0f}px;height:{ch*PX:.0f}px}}{SECTION_CSS}</style></head>'
           f'<body><div id="st">{section_markup(c, cw, ch, on=True, interactive=False)}</div></body></html>')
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
    (HERE / "presentation.html").write_text(to_html(canvases, names), encoding="utf-8")
    to_pptx(canvases, names, out_pptx)
    export_figures()
    print(f"已輸出 presentation.html、{out_pptx.name}（共 {total} 頁）與報告書圖 1 架構藍圖")


if __name__ == "__main__":
    main()
