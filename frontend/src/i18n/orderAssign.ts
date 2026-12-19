export const ORDER_ASSIGN_I18N = {
  label: "歸到工單",
  none: "不歸入工單",
  loading: "讀取工單中...",
  hintBefore: "選一張工單後按「確認點交結果」，這張照片就會算進該工單的點交進度。清單前面是還缺這張照片零件的工單。",
  hintAfter: "這張照片還沒有歸到工單。選一張工單後按「歸入工單」，工單頁的點交進度就會算進去。",
  assignBtn: "歸入工單",
  assigning: "歸入中...",
  formatOption: (code: string, fills: { class_id: number; count: number }[], status: string, missingTotal: number) => {
    if (fills.length) {
      return `${code}：可補 ${fills.map((f) => `類別 ${f.class_id} × ${f.count}`).join("、")}`;
    }
    if (status === "complete") return `${code}：已到齊`;
    return status === "none" ? `${code}：尚未點交` : `${code}：還差 ${missingTotal} 個（不含這張的零件）`;
  },
  formatAssigned: (code: string) => `已歸到工單 ${code}，工單頁的點交進度已更新。`,
  viewOrders: "到工單頁查看",
  noOrders: "這個資料集沒有可歸入的工單。",
};
