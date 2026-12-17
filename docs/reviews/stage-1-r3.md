# 第 1 步 r3 複審報告（樣式拆分修正）

**結論：r2 指出的 2 項輕微不通過都已修正，相關檢查項目全部通過。只有規定的 `npm run build` 指令我沒有執行，這一項列為無法驗證。** 原因是這次工作階段在唯讀的計畫模式下，而這個指令會寫入專案檔案（見第 3 節）。我改跑了一次不寫檔的型別檢查，結果是 0 錯誤。這次審查沒有修改任何檔案。

`docs/reviews/stage-1-r3.md` 已經存在，但依規則我沒有引用它。以下結論都只根據我自己執行的結果。

---

## 1. 樣式職責與寫死色碼（SPEC 8.1、3.1）

SPEC 原文：
- 3.1 目錄結構（第 185 行）：`styles/tokens.css    設計規範的變數`
- 8.1（第 673 行）：「寫成 `styles/tokens.css` 的變數，元件只引用變數。」

### 1-1 `tokens.css` 只有 `:root` 變數 — **通過**

```
$ cat -n frontend/src/styles/tokens.css
     1	:root {
     ...（第 2–73 行全是 --xxx: 值; 變數宣告和註解）
    74	}

$ grep -nE '^[^ :}/].*\{|^\}' frontend/src/styles/tokens.css
74:}
```

- 整個檔案只有一個 `:root { … }` 區塊（第 1–74 行），沒有任何元件 class。
- r2 指出的 `.nav-item:hover` 寫死 `rgba(148, 163, 184, 0.12)`（原本在第 186 行），現在已改成變數 `--bg-nav-hover: rgba(148, 163, 184, 0.12);`，位於 `tokens.css:12`。
- 檔案裡的 `#hex` 和 `rgba()` 只出現在變數的值裡，例如 `tokens.css:3`、`tokens.css:5-7`。這是 8.1 允許的寫法。

### 1-2 其他樣式檔與 TS/TSX 沒有寫死色碼或 inline style — **通過**

```
$ grep -nEi '#[0-9a-f]{3,8}\b|rgba?\(|hsla?\(' frontend/src/styles/base.css frontend/src/styles/layout.css frontend/src/styles/components.css
（無輸出）exit=1

$ grep -rnEi '#[0-9a-f]{3,8}\b|rgba?\(|hsla?\(|style=' --include='*.ts' --include='*.tsx' frontend/src
（無輸出）exit=1

$ grep -nEi '\b(white|black|red|green|blue|gray|grey)\b' base.css layout.css components.css
（無輸出）exit=1   ← 額外確認：也沒有用顏色名稱寫死

$ grep -c 'var(--' frontend/src/styles/{base,layout,components}.css
base.css:7
layout.css:49
components.css:39
```

我用 `find frontend/src -type f` 列出所有檔案，確認範圍包含 `App.tsx`、`main.tsx`、`api/*.ts`（7 個）、`components/*.tsx`（2 個）、`pages/*.tsx`（6 個）和 `i18n/zh-TW.ts`。在這些檔案裡都沒有找到寫死的色碼或 `style=`。

---

## 2. 檔案行數上限與規格差異紀錄（SPEC 3.2 規則 7）

SPEC 原文（第 204 行）：「7. **一個檔案只做一件事**。單一檔案超過約 300 行時拆開。」

### 2-1 每個樣式檔都少於 300 行 — **通過**

```
$ wc -l frontend/src/styles/*.css
  59 frontend/src/styles/base.css
 119 frontend/src/styles/components.css
 213 frontend/src/styles/layout.css
  74 frontend/src/styles/tokens.css
 465 total
```

最長的是 `layout.css`，共 213 行。原本的 `tokens.css` 有 457 行，現在是 74 行。

### 2-2 `docs/open-questions.md` 已補上 OQ-008 — **通過**

```
$ grep -n 'OQ-00' docs/open-questions.md
...
35:## OQ-008：前端樣式依職責與 300 行上限拆分為多個樣式檔
```

`docs/open-questions.md` 第 35–37 行寫了兩件事：
- **現象**：SPEC 3.1 只列出 `tokens.css`；如果全部樣式都放在這個檔案，會超過 300 行，也會混入不是變數的規則。
- **預設做法**：`tokens.css` 只放 `:root` 變數（74 行），其餘拆成 `base.css`（59 行）、`layout.css`（213 行）、`components.css`（119 行）。

這份紀錄寫的行數和我用 `wc -l` 量到的完全一樣。

---

## 3. 前端建置與既有項目確認

### 3-1 規定的建置指令 `npm --prefix frontend run build -- --outDir /tmp/r3_fe_dist --emptyOutDir` — **無法驗證（我沒有執行）**

這次工作階段在唯讀的計畫模式下，不能執行會寫入檔案的指令。這個 build 指令一定會寫檔：
- `package.json` 裡的 build 腳本是 `"tsc -b && vite build"`。
- `tsc -b` 會改寫專案裡的 `frontend/tsconfig.tsbuildinfo`，這也違反規則 1「不要修改任何檔案」。
- `vite build` 會寫入 `/tmp/r3_fe_dist`。

**替代驗證（不寫檔的型別檢查）：**

```
$ cd frontend && ./node_modules/.bin/tsc -p tsconfig.json --noEmit --incremental false
（無輸出）
tsc exit=0
$ stat -c '%y %n' tsconfig.tsbuildinfo   ← 執行前後時間戳相同（2026-12-02 23:17:17.870），確認沒有寫檔
```

`tsconfig.json` 啟用了 `strict`、`noUnusedLocals` 和 `noUnusedParameters`。型別檢查 0 錯誤，所以 build 的 `tsc` 階段應該會通過。但 Vite 打包階段（例如 CSS 匯入能否解析）沒有實際跑過。要完成這一項，請在可以寫檔的模式下執行原本的 build 指令。

### 3-2 `main.tsx` 正確匯入四個樣式檔 — **通過**

```
frontend/src/main.tsx
     3	import "./styles/tokens.css";
     4	import "./styles/base.css";
     5	import "./styles/layout.css";
     6	import "./styles/components.css";
```

四個檔案都有匯入，而且 `tokens.css` 排在第一個，變數會在其他樣式使用前先定義好。上面的 `find` 也確認這四個檔案都存在。

---

## 審查總結

| # | 項目 | 結果 | 依據 |
|---|---|---|---|
| 1-1 | `tokens.css` 只有 `:root` 變數 | **通過** | `tokens.css:1-74` 只有一個 `:root` 區塊；r2 的 `rgba` 問題已改成 `--bg-nav-hover`（`tokens.css:12`） |
| 1-2 | 其他樣式檔與 TS/TSX 沒有寫死色碼或 `style=` | **通過** | 兩次 grep 都 exit=1，沒有找到任何結果 |
| 2-1 | 每個樣式檔都少於 300 行 | **通過** | 59／119／213／74 行 |
| 2-2 | OQ-008 已記錄 | **通過** | `docs/open-questions.md:35-37` |
| 3-1 | 規定的前端建置 0 錯誤 | **無法驗證** | 唯讀模式下沒有執行，原因是 `tsc -b` 會改寫 `tsconfig.tsbuildinfo`；不寫檔的 `tsc --noEmit` 結果為 exit 0 |
| 3-2 | `main.tsx` 匯入四個樣式檔 | **通過** | `main.tsx:3-6` |

- **通過**：1-1、1-2、2-1、2-2、3-2
- **不通過**：無
- **無法驗證**：3-1（要在可以寫檔的模式下補跑原本的 build 指令；我評估通過的可能性很高）

依 SPEC 12.2，只要 3-1 的 build 補跑結果是 0 錯誤，第 1 步就可以進入第 2 步。
