import type { DatasetSource, DatasetStatus } from "../api/datasets";

export const DATASETS_I18N = {
  title: "資料集",
  subtitle: "管理零件照片資料集。切換「使用中」的資料集後，零件類別、工單與檢驗都會以它為準。",
  listTitle: "所有資料集",
  listAria: "資料集清單",
  empty: "目前沒有任何資料集，請由下方匯入。",
  activeBadge: "使用中",
  activate: "設為使用中",
  activating: "切換中...",
  delete: "刪除",
  deleting: "刪除中...",
  deleteConfirm: (name: string) =>
    `確定要刪除資料集「${name}」嗎？其中的類別、樣本照片與工單都會一併移除，無法復原。`,
  deleteConfirmYes: "確定刪除",
  cancel: "取消",
  deleteDisabledActive: "使用中的資料集不能刪除",
  deleteDisabledBuiltin: "內建資料集不能刪除",
  sources: {
    builtin: "內建",
    zip: "上傳 zip",
    folder: "伺服器資料夾",
  } satisfies Record<DatasetSource, string>,
  statuses: {
    importing: "匯入中",
    ready: "可使用",
    failed: "匯入失敗",
  } satisfies Record<DatasetStatus, string>,
  formatCounts: (classes: number, samples: number, orders: number) =>
    `${classes} 個類別 · ${samples} 張樣本 · ${orders} 張工單`,
  formatCreated: (iso: string) => {
    const dt = new Date(iso);
    if (Number.isNaN(dt.getTime())) {
      return "";
    }
    return `建立於 ${dt.toLocaleString("zh-TW", { hour12: false })}`;
  },
  pollingNote: "有資料集正在匯入，每 3 秒自動更新狀態。",
  importTitle: "匯入資料集",
  importTabsAria: "匯入方式",
  tabs: {
    zip: "上傳 zip",
    folder: "伺服器資料夾",
  },
  fields: {
    name: "名稱",
    description: "說明（選填）",
    file: "zip 檔案",
    folder: "資料夾路徑（相對於 data/datasets/）",
  },
  placeholders: {
    name: "例如：2026 春季螺絲",
    folder: "例如：spring_bolts",
  },
  zipLayout:
    "zip 內每個類別一個資料夾，資料夾內放該類別的樣本照片（jpg／png），例如 bolts/001.jpg",
  folderLayout:
    "資料夾需放在伺服器的 data/datasets/ 底下，結構與 zip 相同：每個類別一個子資料夾，例如 spring_bolts/bolts/001.jpg",
  upload: "上傳並匯入",
  uploading: (pct: number) => `上傳中 ${pct}%`,
  startFolder: "開始匯入",
  starting: "送出中...",
  progressLabel: "上傳進度",
  needName: "請填寫資料集名稱。",
  needFile: "請選擇 zip 檔案。",
  needFolder: "請填寫資料夾路徑。",
  importStarted: (name: string) => `已開始匯入「${name}」，完成後狀態會自動更新。`,
  activeIndicator: "使用中資料集：",
  activeNone: "尚未選定使用中資料集",
  manageLink: "管理資料集",
};
