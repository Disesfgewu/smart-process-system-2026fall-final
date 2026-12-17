import type { CandidateStatus, SimilarityLevel } from "../api/candidates";

export const CANDIDATES_I18N = {
  title: "新類別核准",
  tabsAria: "候選狀態",
  listAria: "候選清單",
  detailAria: "候選詳情",
  tabs: {
    pending: "待核准",
    approved: "已建立",
    closed: "未建立",
    all: "全部",
  },
  formatTabLabel: (label: string, count: number | null): string =>
    count === null ? label : `${label} ${count}`,
  statusLabels: {
    pending: "待核准",
    approved: "已建立",
    merged: "已併入",
    rejected: "未建立",
  } satisfies Record<CandidateStatus, string>,
  formatCandidateCode: (id: number): string =>
    `N-${String(id).padStart(4, "0")}`,
  formatTitle: (count: number): string => `新零件候選（${count} 張照片）`,
  formatSource: (count: number, orderCode: string | null): string => {
    if (orderCode) {
      return `來自工單 ${orderCode} 的照片`;
    }
    if (count === 1) {
      return "來自現場檢驗照片";
    }
    return `${count} 張照片被歸成同一群`;
  },
  formatProposedAt: (iso: string): string => {
    const dt = new Date(iso);
    if (Number.isNaN(dt.getTime())) {
      return "剛剛提出";
    }
    const hhmm = dt.toLocaleTimeString("zh-TW", {
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    });
    const now = new Date();
    const sameDay =
      dt.getFullYear() === now.getFullYear() &&
      dt.getMonth() === now.getMonth() &&
      dt.getDate() === now.getDate();
    if (sameDay) {
      return `今天 ${hhmm} 提出`;
    }
    const yest = new Date(now);
    yest.setDate(now.getDate() - 1);
    const isYesterday =
      dt.getFullYear() === yest.getFullYear() &&
      dt.getMonth() === yest.getMonth() &&
      dt.getDate() === yest.getDate();
    if (isYesterday) {
      return `昨天 ${hhmm} 提出`;
    }
    const md = `${dt.getMonth() + 1}/${dt.getDate()}`;
    return `${md} ${hhmm} 提出`;
  },
  photosHeading: "這個候選的照片",
  nearestHeading: "最相近的已知類別",
  noNearestNote: "目前還沒有足夠的已知類別可進行相似度比對。",
  similarityWords: {
    very_similar: "很像",
    somewhat_similar: "有點像",
    not_similar: "不太像",
  } satisfies Record<SimilarityLevel, string>,
  formatClassName: (classId: number): string => `類別 ${classId}`,
  formatApproveBtn: (nextClassId: number): string =>
    `核准，建立為類別 ${nextClassId}`,
  formatMergeBtn: (classId: number): string => `其實是類別 ${classId}`,
  rejectBtn: "不建立",
  confirmApproveTitle: (nextClassId: number): string =>
    `確定要核准並建立為「類別 ${nextClassId}」嗎？`,
  confirmMergeTitle: (classId: number): string =>
    `確定要將這個候選併入「類別 ${classId}」嗎？這不會建立新類別。`,
  confirmRejectTitle: "確定不建立新類別嗎？送出後這個候選會標記為未建立。",
  confirmApproveAction: "確定建立",
  confirmMergeAction: "確定併入",
  confirmRejectAction: "確定不建立",
  cancelConfirm: "取消",
  submittingAction: "處理中...",
  formatDecisionNote: (
    status: CandidateStatus,
    resultClassId: number | null,
    nearestClassId: number | null
  ): string => {
    if (status === "approved" && resultClassId !== null) {
      return `已核准，建立為類別 ${resultClassId}`;
    }
    if (status === "merged") {
      const target = resultClassId ?? nearestClassId;
      return target !== null
        ? `已併入類別 ${target}，沒有建立新類別`
        : "已併入既有類別，沒有建立新類別";
    }
    if (status === "rejected") {
      return "已選擇不建立";
    }
    return "";
  },
  emptyTitle: "目前沒有符合條件的新零件候選",
  emptyPendingDesc: "目前沒有等待人工確認的新零件候選。",
  emptyFilteredDesc: "目前這個狀態分類底下還沒有紀錄。",
  emptyNextHint: "檢驗照片出現沒看過的零件時會自動送至此處，也可前往「問助理」上傳照片檢驗。",
  goToChatBtn: "前往問助理",
  showAllBtn: "查看全部候選",
  detailEmptyHint: "請從左側清單選取一筆候選以檢視照片與處置方式。",
  actionFailed: "無法完成這項處置，請稍後再試一次。",
} as const;
