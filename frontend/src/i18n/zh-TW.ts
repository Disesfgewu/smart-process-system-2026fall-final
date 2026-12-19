import { CANDIDATES_I18N } from "./candidates";
import { CHAT_I18N } from "./chat";
import { CHAT_ORDER_I18N } from "./chatOrder";
import { DATASETS_I18N } from "./datasets";
import { MODELS_I18N } from "./models";
import { ORDER_ASSIGN_I18N } from "./orderAssign";
import { ORDERS_I18N } from "./orders";
import { TOOLS_I18N } from "./tools";

export type PageKey =
  | "chat"
  | "classes"
  | "candidates"
  | "inspections"
  | "orders"
  | "datasets"
  | "tools"
  | "models";

export const ZH_TW = {
  appName: "零件檢驗助理",
  chatPage: CHAT_I18N,
  chatOrder: CHAT_ORDER_I18N,
  candidatesPage: CANDIDATES_I18N,
  toolsPage: TOOLS_I18N,
  modelsPage: MODELS_I18N,
  datasetsPage: DATASETS_I18N,
  ordersPage: ORDERS_I18N,
  orderAssign: ORDER_ASSIGN_I18N,
  nav: {
    ariaLabel: "主選單",
    groupManagement: "評測與管理",
    items: {
      chat: "問助理",
      classes: "零件類別",
      candidates: "新類別核准",
      inspections: "檢驗紀錄",
      orders: "工單",
      datasets: "資料集",
      tools: "助理能做的事",
      models: "模型設定",
    } satisfies Record<PageKey, string>,
  },
  status: {
    loading: "正在連線後端服務...",
    loadingData: "正在讀取資料...",
    lastUpdatedPrefix: "資料最後更新",
    disconnected: "無法連線至後端服務，畫面資料暫時無法取得。",
    disconnectedHint: "請確認後端服務已啟動，再點選重新連線。",
    retry: "重新連線",
    retryLoad: "重試",
    connectedOk: "後端服務連線正常",
    dbConnected: "資料庫已連線",
    activeClassesPrefix: "目前已建立類別數：",
    pendingCandidatesPrefix: "待核准候選數：",
  },
  errors: {
    networkTitle: "資料載入失敗",
    networkMessage: "目前無法取得後端資料，請稍後再試。",
  },
  classesPage: {
    lowSampleTip: "目前樣本少於 3 張，建議補充不同角度的樣本照片以提升辨識穩定度。",
    title: "零件類別",
    summaryAria: "摘要",
    tiles: {
      classCount: "已建立類別",
      sampleCount: "樣本照片",
      pendingCount: "新類別待核准",
      confusingCount: "容易混淆的組合",
    },
    listTitle: "所有類別",
    detailAria: "類別詳情",
    classPrefix: "類別",
    sampleUnit: "張",
    sampleDetailUnit: "張樣本照片",
    askAssistantFind: "請助理在照片中找這一類",
    samplesTitle: "樣本照片",
    sampleSelectHint: "點選任一張樣本即可放大檢視；關閉後可刪除。",
    zoomHint: "點選放大",
    zoomClose: "關閉",
    sampleSelectedNotice: "已選取一張樣本照片。",
    deleteSampleBtn: "刪除這張樣本",
    deletingSampleBtn: "刪除中...",
    deleteSampleConfirmTitle:
      "確定要刪除這張樣本照片嗎？系統會移除它的特徵，並重新計算這個類別的代表特徵。",
    deleteSampleConfirmYes: "確定刪除",
    lastSampleNotice: "每個類別至少要保留一張樣本，無法刪除最後一張。",
    clearSelection: "取消",
    confusingTitle: "容易和它混淆的類別",
    noConfusing: "目前沒有容易混淆的類別。",
    levelVerySimilar: "很像",
    levelSimilar: "外觀相近",
    ruleNote: "類別只有編號，沒有名稱。編號不會重複使用。",
    emptyTitle: "目前沒有任何零件類別",
    emptyDesc: "資料庫中尚無已建立的零件類別。類別只會有編號，沒有名稱。",
    emptyNext: "匯入資料集或核准新零件候選後，類別清單會自動顯示於此。",
    sampleAltPrefix: "樣本照片",
  },
  inspectionsPage: {
    confirmTitle: "確認／更正",
    pending: "待確認",
    confirmed: "已確認",
    confirmationColumn: "人工確認",
    confirmSubmit: "確認點交結果",
    confirming: "正在儲存…",
    cancelConfirm: "取消",
    confirmNote: "確認備註",
    confirmEmpty: "本次沒有可辨識類別，仍可留下備註並確認。",
    confirmOtherClass: "補登其他類別",
    confirmAddClass: "新增類別",
    confirmClassInvalid: "請輸入未列出的正整數類別編號。",
    confirmInvalid: "數量請填寫零或正整數。",
    confirmClass: (id: string) => `類別 ${id} 數量`,
    title: "檢驗紀錄",
    periodAria: "期間",
    periods: {
      today: "今天",
      week: "本週",
      month: "本月",
    },
    downloadReport: "下載 PDF 報表",
    downloading: "正在產生報表（含分析，約需數十秒）...",
    summaryAria: "摘要",
    tiles: {
      total: "檢驗次數",
      match: "與工單相符",
      mismatch: "與工單不符",
      unseen: "發現新零件",
    },
    listAria: "檢驗清單",
    listTitle: "每次檢驗",
    columns: {
      time: "時間",
      order: "工單",
      result: "結果",
      note: "說明",
    },
    results: {
      match: "相符",
      mismatch: "不符",
      undetermined: "不確定",
    },
    noOrderLabel: "未指定",
    shortagesAria: "最常出問題的類別",
    shortagesTitle: "最常短少的類別",
    noShortages: "這段期間沒有工單短少紀錄。",
    askHintPrefix: "想知道原因？",
    askAssistantExplain: "請助理說明這段期間的檢驗結果",
    emptyTitle: "這段期間沒有檢驗紀錄",
    emptyDesc: "目前選定的期間內尚未完成任何場景檢驗。",
    emptyNext: "您可以切換其他期間，或前往「問助理」上傳場景照片進行檢驗。",
    pagination: {
      formatSummary: (page: number, totalPages: number, total: number) =>
        `第 ${page} / ${totalPages} 頁（共 ${total} 筆）`,
      prev: "上一頁",
      next: "下一頁",
    },
    formatDetails: (details: {
      has_expected_list: boolean;
      matched_class_ids: number[];
      shortages: { class_id: number; count: number }[];
      extras: { class_id: number; count: number }[];
      unseen_count: number;
      uncertain_count: number;
      total_detections: number;
    }): string => {
      if (!details.has_expected_list) {
        const base = `未指定工單，共找到 ${details.total_detections} 個零件`;
        if (details.unseen_count > 0) {
          return `${base}（含 ${details.unseen_count} 個沒看過的零件）`;
        }
        if (details.uncertain_count > 0) {
          return `${base}（含 ${details.uncertain_count} 個不確定零件）`;
        }
        return base;
      }
      const parts = details.shortages.map(
        (s) => `類別 ${s.class_id} 少 ${s.count} 個`
      );
      for (const e of details.extras) {
        parts.push(`類別 ${e.class_id} 多 ${e.count} 個`);
      }
      if (details.unseen_count > 0) {
        parts.push(`多出 ${details.unseen_count} 個沒看過的零件`);
      }
      if (details.uncertain_count > 0) {
        parts.push(`有 ${details.uncertain_count} 個零件不確定`);
      }
      if (parts.length === 0) {
        if (details.matched_class_ids.length > 0) {
          return `類別 ${details.matched_class_ids.join("、")} 數量都正確`;
        }
        return "檢驗結果與工單相符";
      }
      return parts.join("；");
    },
  },
  emptyState: {
    stageNoticeTitle: "目前系統狀態",
    stageNoticeBody: "目前資料庫與後端服務已就緒，尚未啟用本頁完整功能，因此先顯示狀態說明。",
    nextStepLabel: "下一步：",
    pages: {
      chat: {
        title: "問助理",
        subtitle: "上傳擺有多個零件的照片並提問，助理會呼叫影像工具辨識類別並與工單比對。",
        emptyTitle: "尚未開始任何對話",
        emptyDesc: "完成對話助理串接後，即可在此上傳照片並即時檢視處理步驟與核准卡片。",
        nextStep: "完成工具伺服器與對話助理串接。",
      },
      classes: {
        title: "零件類別",
        subtitle: "檢視已建立的零件類別編號、代表照片、樣本張數與容易混淆的類別。",
        emptyTitle: "目前沒有任何零件類別",
        emptyDesc: "資料庫中尚無已建立的零件類別。",
        nextStep: "匯入資料集或核准新零件候選。",
      },
      candidates: {
        title: "新類別核准",
        subtitle: "檢視檢驗過程中發現的新零件候選，決定建立為新類別、併入既有類別或不建立。",
        emptyTitle: "目前沒有待核准的新零件候選",
        emptyDesc: "當檢驗照片出現系統沒看過的零件時，系統會分群後送至此處等待人工核准。",
        nextStep: "待核准畫面階段完成後即可進行操作。",
      },
      inspections: {
        title: "檢驗紀錄",
        subtitle: "依期間查詢每次場景檢驗的工單比對結果、最常短少的類別與下載報表。",
        emptyTitle: "目前沒有檢驗紀錄",
        emptyDesc: "尚未執行任何場景檢驗。",
        nextStep: "完成場景檢驗後即可檢視真實統計與清單。",
      },
      orders: {
        title: "工單",
        subtitle: "建立、編輯與匯入工單。",
        emptyTitle: "目前沒有工單",
        emptyDesc: "尚未建立任何工單。",
        nextStep: "新增工單或用 CSV 匯入。",
      },
      datasets: {
        title: "資料集",
        subtitle: "匯入與切換零件照片資料集。",
        emptyTitle: "目前沒有資料集",
        emptyDesc: "尚未匯入任何資料集。",
        nextStep: "上傳 zip 或指定伺服器資料夾匯入。",
      },
      tools: {
        title: "助理能做的事",
        subtitle: "管理助理可使用的動作開關、檢視最近的失敗與修正紀錄，以及標準作業流程。",
        emptyTitle: "動作權限與流程管理尚未載入",
        emptyDesc: "後端已註冊預設動作權限設定，將於對應階段開放於畫面上檢視與切換啟用狀態。",
        nextStep: "完成工具伺服器與流程設定階段後即可在此管理。",
      },
      models: {
        title: "模型設定",
        subtitle: "設定雲端與本機對話模型、檢視實際評測數據，以及切換影像特徵與文字比對模型。",
        emptyTitle: "模型清單與評測數據尚未載入",
        emptyDesc: "沒有評測過的模型不顯示任何預設或示意數字；所有清單與指標皆須來自真實查詢與評測。",
        nextStep: "完成模型管理與評測介面階段後，即可在此設定金鑰與執行評測。",
      },
    } satisfies Record<
      PageKey,
      {
        title: string;
        subtitle: string;
        emptyTitle: string;
        emptyDesc: string;
        nextStep: string;
      }
    >,
  },
} as const;
