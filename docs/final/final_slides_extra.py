"""期末簡報補充頁：資料集、AI 技術選用、困難與解決、AI 協作開發紀錄（內容與 FINAL_REPORT.md 一致）。

由 build_final_slides.py 匯入；拆成獨立檔案以維持單檔 300 行以內。
"""
from __future__ import annotations

from pathlib import Path

from build_slides import ACCENT, INK, LINE, MUTED, MX, SOFT, W, WHITE, Canvas, header

FIGS = Path(__file__).resolve().parent / "figures"


def table(c: Canvas, x: float, y: float, widths: list[float], rows: list[tuple[str, ...]], row_h: float = 0.5,
          size: float = 12.5) -> None:
    """簡單表格：第一列為表頭；第一欄粗體。"""
    for r, row in enumerate(rows):
        yy = y + r * row_h
        c.rect(x, yy, sum(widths), row_h, SOFT if r == 0 else WHITE, line=LINE)
        xx = x
        for k, (cell, w) in enumerate(zip(row, widths)):
            bold = r == 0 or k == 0
            color = ACCENT if (k == len(row) - 1 and r > 0) else INK
            c.text(xx + 0.12, yy, w - 0.2, row_h, cell, size, color if r else INK, bold, valign="m")
            xx += w


def s_dataset(c: Canvas):
    header(c, "03　資料集｜T-LESS", "30 種無紋理工業零件：24 類當已知、6 種當成沒看過的新零件")
    c.image(FIGS / "fig_tless_official.png", MX, 1.65, 3.55, 4.55, caption="T-LESS 官網")
    c.text(MX, 6.24, 3.55, 0.3, "官網 cmp.felk.cvut.cz/t-less｜CC BY 4.0", 11, MUTED, align="c")
    x = MX + 3.85
    c.image(FIGS / "fig_dataset_preview.png", x, 1.65, W - MX - x, 4.0, caption="本研究取用的影像")
    stats = [("576", "類別樣本\n24 類 × 24 張"), ("600", "單件測試圖\n已知 480＋未見 120"),
             ("200", "場景圖\n20 個場景 × 10 張"), ("20", "工單\nW-0001～W-0020")]
    sw = (W - MX - x) / 4
    for i, (n, d) in enumerate(stats):
        xx = x + i * sw
        c.line(xx + 0.05, 5.78, xx + sw - 0.15, 5.78, INK, 2)
        c.text(xx + 0.05, 5.82, sw - 0.2, 0.42, n, 20, ACCENT, True)
        c.text(xx + 0.05, 6.22, sw - 0.2, 0.5, d, 10.5, MUTED)


def s_tech(c: Canvas):
    header(c, "04　方法｜AI 技術選用", "六項 AI 功能都用預訓練模型推論，選用依實驗比較決定")
    rows = [("AI 功能", "採用技術", "為什麼選它", "程式位置（backend/app/）"),
            ("工具呼叫與多步驟任務", "雲端／本機對話模型＋9 個 MCP 工具", "不綁廠牌；40 題評測工具選對 95%", "agent/mcp_server.py、mcp_runner.py"),
            ("零件定位", "OWLv2", "E5：F1 0.7059，高於 OWL-ViT 0.6233", "vision/locate.py"),
            ("輪廓分割", "MobileSAM（方框提示）", "模型小，可與其他模型常駐 6 GB 顯卡", "vision/segment.py"),
            ("以範例找零件", "OWL-ViT 影像查詢", "點一個零件，找出照片中一樣的", "vision/locate.py"),
            ("少樣本分類", "DINOv2 ViT-S/14＋逐樣本 1-NN", "1–3 張樣本時明顯優於 ResNet50", "vision/embed.py、classify.py"),
            ("相似影像檢索", "pgvector HNSW 餘弦索引", "向量與資料放同一個資料庫", "services/vision_db.py"),
            ("新類別發現", "每類自適應門檻＋候選歸群", "已知誤判為未見只有 0.83%", "vision/cluster.py、services/candidate.py")]
    table(c, MX, 1.7, [2.55, 3.35, 3.6, 2.43], rows, row_h=0.56, size=12)
    c.text(MX, 6.3, W - 2 * MX, 0.4, "不訓練、不微調：新增料號只要拍幾張樣本並經人工核准。", 14, INK, True)


def s_challenges(c: Canvas):
    header(c, "08　困難與解決", "每個問題都先量測、再改設計，並留下紀錄可查")
    rows = [("困難", "原因", "解決方式與結果"),
            ("無紋理零件分不準", "平均特徵混了各角度外觀與背景", "緊密裁切＋逐樣本 1-NN：單件 89.38% → 97.71%"),
            ("定位誤報太多", "OWL-ViT 每張誤報 1.67 個", "比較三種做法，改用 OWLv2（F1 0.7059）"),
            ("門檻被拉到 1.0", "同類有幾乎相同的樣本", "門檻改用 1-NN 計算並設上限 0.90"),
            ("等待人工核准時卡住", "執行緒等待無法取消", "改用非同步事件等待，可取消、可逾時"),
            ("對話頁開久伺服器 500", "長連線一直佔著資料庫連線", "只在開始時短暫查詢、立刻歸還"),
            ("密集場景比對僅 40.67%", "遮擋與外觀相近", "系統給建議、人按確認；兩份紀錄分開存"),
            ("一批零件分次拍照", "單張只拍到一部分，常判不符", "「點交進度」列出還差；照片可事後「歸到工單」")]
    table(c, MX, 1.7, [3.0, 3.75, 5.18], rows, row_h=0.56, size=12.5)
    c.text(MX, 6.3, W - 2 * MX, 0.4, "完整紀錄：報告 7.2 節；docs/record.md（REC-007、009、014、023、024、026）", 12, MUTED)


def s_ai_collab(c: Canvas):
    header(c, "09　AI 協作開發紀錄", "我定規格與驗收標準，AI 代理實作，另一個模型獨立審查")
    steps = [("規格", "本人", "計畫書、實作規格\n技術路線、驗收標準"),
             ("實作", "程式代理", "依規格分階段實作\n每項附測試與證據"),
             ("審查", "Claude Code、Codex", "唯讀審查、重跑測試\n逐項通過／不通過"),
             ("實機補強", "Claude Code", "依我實際使用回報修正\n瀏覽器重跑展示流程")]
    bw, gap, y = 2.6, 0.38, 1.85
    for i, (a, who, d) in enumerate(steps):
        x = MX + i * (bw + gap)
        hi = i == 0
        c.rect(x, y, bw, 1.95, ACCENT if hi else WHITE, line=None if hi else INK)
        c.text(x + 0.22, y + 0.18, bw - 0.4, 0.45, a, 21, WHITE if hi else INK, True)
        c.text(x + 0.22, y + 0.7, bw - 0.4, 0.3, who, 12.5, WHITE if hi else ACCENT, True)
        c.text(x + 0.22, y + 1.08, bw - 0.4, 0.8, d, 12, WHITE if hi else MUTED)
        if i < 3:
            c.text(x + bw, y + 0.7, gap, 0.5, "→", 20, MUTED, align="c")
    rules = [("宣稱完成要附證據", "可重新執行的指令或證據檔；審查者不採信開發者的說明"),
             ("不通過就修、再審", "同一項目連續三次不通過就停止並記錄"),
             ("不好看的數字照實寫", "E4 未見檢出 51.67%、E7 40.67% 都列出並分析原因")]
    cw = (W - 2 * MX - 0.8) / 3
    for i, (a, b) in enumerate(rules):
        x = MX + i * (cw + 0.4)
        c.line(x, 4.3, x + cw, 4.3, INK, 2)
        c.text(x, 4.42, cw, 0.45, a, 17, INK, True)
        c.text(x, 4.95, cw, 0.8, b, 12.5, MUTED)
    c.rect(MX, 5.95, W - 2 * MX, 0.55, SOFT)
    c.text(MX + 0.3, 5.95, W - 2 * MX - 0.6, 0.55, "完整分工與把關方式：報告第八章表 23；審查原文在 docs/reviews/，問題紀錄在 docs/record.md。", 13, INK, True,
           valign="m")
