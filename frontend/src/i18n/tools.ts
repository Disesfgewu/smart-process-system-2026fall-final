export const TOOLS_I18N = {
  title: "助理能做的事",
  actionsAria: "動作與權限",
  actionsTitle: "動作與權限",
  actionsSubtitle: "會修改資料的動作，一定先停下來等人核准。",
  emptyToolsDesc: "目前找不到已註冊的動作權限設定。",
  kindRead: "只讀取，不需核准",
  kindWrite: "會修改資料，需要核准",
  enabledLabel: "已允許",
  disabledLabel: "已停用",
  toolDescriptions: {
    locate_parts: "框出零件並算出數量。可以找全部、找某一類，或找出和你選的零件一樣的",
    classify_parts: "判斷每個零件屬於第幾類，或是沒看過的零件",
    find_similar: "列出外觀最接近的已知零件照片",
    get_expected_list: "查出這張工單需要哪些類別、各幾個",
    generate_report: "把一段期間的檢驗結果整理成報表",
    query_tool_calls: "查出先前做過哪些動作、哪些失敗、原因與處理結果",
    list_classes: "列出目前有哪些類別，以及各類別的樣本數與容易混淆的類別",
    propose_class: "把沒看過的零件送審，核准後建立新的類別編號",
    add_sample: "把新照片存成某一類的樣本",
  } as Record<string, string>,
  confirmDisableTitle: (name: string): string =>
    `確定要停用「${name}」嗎？停用後助理將無法使用這項能力。`,
  confirmEnableTitle: (name: string): string =>
    `確定要重新允許「${name}」嗎？`,
  confirmDisableBtn: "確定停用",
  confirmEnableBtn: "確定允許",
  cancelBtn: "取消",
  updatingBtn: "更新中...",
  toggleFailed: "無法更新這項動作的權限設定，請稍後再試一次。",
  failuresAria: "最近的失敗與處理",
  failuresTitle: "最近的失敗與處理",
  whatHappenedPrefix: "發生了什麼：",
  howHandledPrefix: "助理怎麼處理：",
  unknownFailureReason: "執行動作時未通過檢查",
  fallbackFixHint: "已照安全規則停止變更或請使用者確認",
  // fix_hint is written for the assistant; rephrase the assistant-facing ones for shop-floor users.
  describeHandling: (status: string, fixHint: string | null): string => {
    if (status === "denied") {
      return fixHint && fixHint.includes("逾時")
        ? "等待核准超過時間，已自動取消，沒有寫入任何資料。"
        : "這項修改沒有被核准，沒有寫入任何資料。";
    }
    if (fixHint && fixHint.includes("不要再重複嘗試")) {
      return "同一步驟連續失敗多次，助理已停止重試並向使用者說明原因。";
    }
    return fixHint || "已照安全規則停止變更或請使用者確認";
  },
  emptyFailuresTitle: "目前沒有失敗或被拒絕的紀錄",
  emptyFailuresDesc: "當工具回報錯誤或人工拒絕修改資料時，原因與處理方式會顯示於此。",
  formatCallTime: (iso: string): string => {
    const dt = new Date(iso);
    if (Number.isNaN(dt.getTime())) {
      return "--:--";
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
    return sameDay ? hhmm : `${dt.getMonth() + 1}/${dt.getDate()} ${hhmm}`;
  },
  skillsAria: "做事流程",
  skillsTitle: "做事流程",
  skillsSubtitle: "遇到這些任務時，助理會照固定的步驟做，不會跳過檢查。",
  emptySkillsTitle: "尚未載入任何標準作業流程",
  emptySkillsDesc: "請確認流程設定檔已就緒後重新整理頁面。",
} as const;
