export interface ComparisonLine {
  kind: "known" | "unseen" | "uncertain";
  class_id: number | null;
  expected_count: number | null;
  found_count: number;
  status: "match" | "shortage" | "extra" | "found" | "unseen" | "uncertain";
  delta: number;
}

export const CHAT_I18N = {
  candidateSearchTip: "範本搜尋候選結果（可能有遺漏，請人工複核）",
  confirmed: "已人工確認",
  confirmInspection: "確認點交結果",
  confirmingInspection: "正在確認…",
  confirmExplain: "確認後，這次的數量會記錄在「檢驗紀錄」。確認不會新增類別樣本。",
  formatConfirmSaved: (counts: Record<string, number> | null) => {
    const parts = Object.entries(counts ?? {}).map(([cid, n]) => `類別 ${cid} × ${n}`);
    return `已記錄到「檢驗紀錄」：${parts.length ? parts.join("、") : "沒有可辨識的類別"}。`;
  },
  confirmSampleHint: "零件類別頁的樣本數不會因此改變。若要讓系統學會這個零件，請跟助理說「把這個零件加入類別 N 的樣本」，核准後樣本數才會增加。",
  viewInspections: "查看檢驗紀錄",
  title: "問助理",
  dialogAria: "對話",
  asideAria: "相關資訊",
  stepsListAria: "助理執行的步驟",
  inputFormAria: "輸入問題",
  inputLabel: "問題",
  inputPlaceholder: "上傳照片後提問，例如：這是哪一類？這個場景和工單相符嗎？",
  attachPhotoAria: "加入照片",
  photoAttachedPrefix: "已附上待送出照片",
  formatAttachedPhoto: (name: string): string => `已附上待送出照片：${name}`,
  clearAttachedPhoto: "移除照片",
  sendBtn: "送出",
  sendingBtn: "送出中...",
  processingLabel: "助理正在檢查與整理結果，步驟會即時顯示在下方...",
  connectionLostBanner: "與伺服器的連線中斷，正在自動重新連線；連上後會補上這段時間的結果。",
  turnLostMessage: "助理這次沒有完成回覆（可能是服務重新啟動或連線中斷），請再問一次。",
  dismissErrorBtn: "知道了",
  showSteps: "顯示步驟",
  hideSteps: "收合步驟",
  deleteChatBtn: "刪除這段對話",
  deleteDialogAria: "確認刪除對話",
  deleteDialogText:
    "要刪除這段對話嗎？對話內容會消失，檢驗紀錄和執行紀錄會保留。",
  deleteConfirmBtn: "確定刪除",
  cancelBtn: "取消",
  emptyHistory:
    "尚未開始提問。點選左下角相機按鈕加入零件或場景照片，再輸入問題送出。",
  messagePhotoChip: "已附場景照片",
  viewClassesLink: "看類別目錄",
  photoSectionHint:
    "數字＝類別編號，黃框＝沒看過的零件。點選一個零件，可以找出照片裡和它一樣的。",
  selectedExampleText: "已選取 1 個零件當作範例。",
  findSameBtn: "找出一樣的",
  findingSameBtn: "比對中...",
  unknownPartLabel: "沒看過的零件",
  uncertainPartLabel: "不確定的零件",
  needsApprovalTitle: "需要你核准",
  resolvedApprovalTitle: "新類別候選",
  approveCreateBtn: "核准建立",
  rejectBtn: "不建立",
  submittingDecision: "處理中...",
  stepAttemptSuffix: (attempt: number) =>
    attempt > 1 ? `（第 ${attempt} 次嘗試）` : "",
  stepStatusRunning: "正在執行中...",
  stepStatusOk: "已完成",
  stepStatusHeld: "這個動作會修改類別資料，已先暫停，等你核准後才執行。",
  stepStatusDenied: "未核准執行，沒有寫入任何資料。",
  formatDurationMs: (ms: number | null): string => {
    if (ms === null || ms === undefined) {
      return "—";
    }
    return `${(ms / 1000).toFixed(1)} 秒`;
  },
  formatPendingPill: (n: number): string => `${n} 個新零件待核准`,
  formatInspectionPill: (
    result: "match" | "mismatch" | "undetermined"
  ): string => {
    if (result === "match") {
      return "這個場景與工單相符";
    }
    if (result === "mismatch") {
      return "這個場景與工單不符";
    }
    return "這個場景結果不確定或未指定工單";
  },
  formatFoundPartsTitle: (count: number): string =>
    `照片中找到 ${count} 個零件`,
  formatMatchedText: (count: number): string =>
    `找到 ${count} 個和它一樣的零件，已用綠框標出。`,
  formatDetectionAria: (
    classId: number | null,
    decision: string,
    isMatched: boolean
  ): string => {
    const base =
      decision === "known" && classId !== null
        ? `類別 ${classId} 的零件`
        : decision === "unseen"
        ? "沒看過的零件"
        : "不確定的零件";
    return isMatched ? `${base}，和選取的一樣` : base;
  },
  formatCandidateCode: (candidateId: number | null): string =>
    candidateId !== null
      ? `N-${String(candidateId).padStart(4, "0")}`
      : "—",
  formatComparisonRow: (
    line: ComparisonLine
  ): { name: string; countText: string; verdict: string; tone: "ok" | "bad" | "new" } => {
    const name =
      line.kind === "known" && line.class_id !== null
        ? `類別 ${line.class_id}`
        : line.kind === "unseen"
        ? "沒看過的零件"
        : "不確定的零件";
    const countText =
      line.expected_count !== null && line.kind === "known"
        ? `需要 ${line.expected_count}，找到 ${line.found_count}`
        : `找到 ${line.found_count}`;
    if (line.status === "match") {
      return { name, countText, verdict: "相符", tone: "ok" };
    }
    if (line.status === "shortage") {
      return { name, countText, verdict: `少 ${line.delta} 個`, tone: "bad" };
    }
    if (line.status === "extra") {
      return { name, countText, verdict: `多 ${line.delta} 個`, tone: "bad" };
    }
    if (line.status === "found") {
      return { name, countText, verdict: "已辨識", tone: "ok" };
    }
    if (line.status === "unseen") {
      return { name, countText, verdict: "不在工單內", tone: "new" };
    }
    return { name, countText, verdict: "需再確認", tone: "new" };
  },
  formatApprovalSummary: (
    action: string,
    status: string,
    nextClassId: number,
    nearestClassId: number | null,
    resultClassId: number | null,
    targetClassId: number | null
  ): string => {
    if (action === "add_sample") {
      if (status === "approved") {
        return `已核准，照片已加入類別 ${targetClassId ?? ""} 作為新樣本。`;
      }
      if (status === "rejected") {
        return "已選擇不加入樣本，未更動既有類別。";
      }
      return `請求將偵測零件加入「類別 ${targetClassId ?? ""}」作為新樣本，等待你核准。`;
    }
    if (status === "approved") {
      return `已核准，已建立類別 ${resultClassId ?? nextClassId}。`;
    }
    if (status === "rejected") {
      return "已選擇不建立，沒有新增任何類別。";
    }
    const nearText =
      nearestClassId !== null
        ? `最相近的是類別 ${nearestClassId}。`
        : "目前沒有高度相近的既有類別。";
    return `新類別候選，核准後成為「類別 ${nextClassId}」。${nearText}`;
  },
} as const;
