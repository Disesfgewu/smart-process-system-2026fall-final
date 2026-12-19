# docs/final — 期末成果交付

| 檔案 | 內容 |
| --- | --- |
| `FINAL_REPORT.md` | 期末成果報告（GitHub 上直接閱讀之版本） |
| `FINAL_REPORT_1217.docx`、`FINAL_REPORT_1217.pdf` | 2026-12-17 修訂版之 Word／PDF（69 頁，含目錄、圖目錄、表目錄；PDF 由 Word 匯出） |
| `FINAL_REPORT.docx`、`FINAL_REPORT.pdf` | 12-15 版（`FINAL_REPORT.docx` 含作者在 Word 中的修改，未被覆蓋） |
| `FINAL_PRESENTATION.pptx`、`build_final_slides.py`、`final_slides_extra.py`、`final_slides_story.py` | 期末發表簡報（22 頁，約 15 分鐘，含講者備忘稿）與產生程式；`final_slides_extra.py` 為資料集、AI 技術選用、困難與解決、AI 協作四頁，`final_slides_story.py` 為使用情境與未來工作兩頁 |
| `DEMO_SCRIPT.md` | 錄影與現場 demo 的講稿與操作腳本（每段的操作、講法、預期畫面與出狀況時的處理） |
| `RECORDING_SCRIPT.md` | 錄影用逐步點擊清單：投影片搭配程式碼導覽（檔案與行號），demo 每一步要按的按鈕與上傳的照片 |
| `build_dataset_figure.py` | 由本機 T-LESS 影像產生資料集預覽圖 `figures/fig_dataset_preview.png`（報告圖 7、簡報第 4 頁） |
| `build_final_report.py` | 由 `FINAL_REPORT.md` 產生 Word／PDF（Windows + Microsoft Word；沿用 `docs/report/build_docx.py` 之排版） |
| `export_pdf_libreoffice.py` | 無 Word 時之 PDF 匯出：以 LibreOffice 開啟 DOCX、更新目錄與圖表目錄後匯出（本次交付之 PDF 即以此產生，58 頁） |
| `figures/` | 系統架構圖、三張流程圖、資料庫關聯圖、實驗圖表、PDF 報表範例（`report_sample.pdf` 與兩頁預覽圖）、T-LESS 官網擷圖（`fig_tless_official.png`，擷取自 http://cmp.felk.cvut.cz/t-less/ ）與資料集預覽圖 |
| `screenshots/` | 20 張實機截圖（2026-12-17，真實後端與 `claude-haiku-5-5`） |

重新產生：

```
# 截圖（需前後端已啟動、已設定對話模型、已執行 make_demo_samples.py）
python backend/scripts/capture_demo_screenshots.py --channel msedge
# Word / PDF（有 Microsoft Word 時）
python docs/final/build_final_report.py
# 只產生 DOCX，再以 LibreOffice 匯出 PDF（Linux / WSL；需 libreoffice-writer、python3-uno 與標楷體、Times New Roman 字型）
python docs/final/build_final_report.py --no-pdf [--stem 檔名]
soffice --headless --accept="socket,host=127.0.0.1,port=2002;urp;" &
/usr/bin/python3 docs/final/export_pdf_libreoffice.py "$PWD/docs/final/FINAL_REPORT.docx" "$PWD/docs/final/FINAL_REPORT.pdf"
```

說明：本次交付時，執行環境之 Microsoft Word 處於無法開啟／儲存檔案之狀態（未啟用授權），因此 PDF 改由 LibreOffice 24.2 匯出，字型嵌入標楷體與 Times New Roman。以 Word 開啟 DOCX 並更新欄位後另存 PDF，版面會略有差異（頁數可能不同），內容相同。

2026-12-17 修訂版：PDF 以本機 Microsoft Word 開啟 `FINAL_REPORT_1217.docx`、更新目錄與圖表目錄後匯出。簡報：`backend/.venv/bin/python docs/final/build_final_slides.py`。
