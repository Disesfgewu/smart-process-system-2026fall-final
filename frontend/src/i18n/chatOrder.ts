export const CHAT_ORDER_I18N = {
  title: "用這次對話開立工單",
  intro: "把這次對話中已按「確認點交結果」的照片，依類別加總成一張工單草稿。",
  start: "彙整這次對話",
  refresh: "重新彙整",
  loading: "彙整中...",
  empty: "這次對話還沒有已確認的照片。請先上傳照片，並在每張照片按「確認點交結果」。",
  formatSummary: (confirmed: number, unconfirmed: number) =>
    unconfirmed > 0
      ? `已彙整 ${confirmed} 張確認過的照片；另有 ${unconfirmed} 張尚未確認，沒有列入。`
      : `已彙整 ${confirmed} 張確認過的照片。`,
  formatDataset: (name: string | null) => `資料集：${name ?? "（未設定）"}`,
  mixedDatasets: "這些類別分屬不同資料集，一張工單只能包含同一資料集的類別，請移除不屬於此資料集的類別。",
  classLabel: (classId: number) => `類別 ${classId}`,
  quantityAria: (classId: number) => `類別 ${classId} 的數量`,
  quantityHint: "數量可修改；設為 0 表示不列入工單。",
  codeLabel: "工單編號",
  codePlaceholder: "例如：WO-20261217-01",
  needCode: "請輸入工單編號。",
  needItems: "至少要有 1 個類別的數量大於 0。",
  submit: "開立工單",
  submitting: "開立中...",
  formatCreated: (code: string) => `已開立工單 ${code}。`,
  viewOrders: "到工單頁查看",
};
