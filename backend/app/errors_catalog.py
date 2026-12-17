"""資料集匯入與工單管理的白話繁體中文錯誤定義（自 app.errors 拆出以符合行數限制）。"""

from app.errors import AppError, ErrorSpec


def app_error(spec: ErrorSpec, hint: str | None = None, message: str | None = None) -> AppError:
    """依錯誤規格建立 AppError，可覆寫提示或訊息（例如列出具體的錯誤列）。"""
    return AppError(spec.code, message or spec.message, spec.hint if hint is None else hint, spec.status_code)


DATASET_LAYOUT_HINT = (
    "資料夾結構須為：<根目錄>/<類別資料夾>/<影像檔>，每個類別一個資料夾，"
    "影像支援 jpg、jpeg、png、bmp、webp，且至少要有 1 個含影像的類別資料夾"
)

ERR_DATASET_NOT_FOUND = ErrorSpec(
    code="dataset_not_found",
    message="找不到這個資料集",
    hint="請重新整理資料集清單後再試",
    status_code=404,
)
ERR_DATASET_NOT_READY = ErrorSpec(
    code="dataset_not_ready",
    message="這個資料集尚未匯入完成，無法設為使用中",
    hint="請等待匯入完成；若匯入失敗，請刪除後重新匯入",
    status_code=409,
)
ERR_DATASET_NAME_TAKEN = ErrorSpec(
    code="dataset_name_taken",
    message="已經有同名的資料集",
    hint="請換一個資料集名稱",
    status_code=409,
)
ERR_DATASET_NAME_INVALID = ErrorSpec(
    code="dataset_name_invalid",
    message="資料集名稱不可空白且不可超過 60 個字",
    hint="請輸入 1 到 60 個字的資料集名稱",
)
ERR_DATASET_LAYOUT_INVALID = ErrorSpec(
    code="dataset_layout_invalid",
    message="資料集的資料夾結構不正確",
    hint=DATASET_LAYOUT_HINT,
)
ERR_DATASET_ZIP_INVALID = ErrorSpec(
    code="dataset_zip_invalid",
    message="壓縮檔無法讀取或含有不安全的路徑",
    hint="請上傳一般 zip 壓縮檔，不可包含符號連結、絕對路徑或「..」路徑",
)
ERR_DATASET_ZIP_TOO_LARGE = ErrorSpec(
    code="dataset_zip_too_large",
    message="壓縮檔超過 500 MB 上限",
    hint="請減少影像數量或分成多個資料集匯入",
    status_code=413,
)
ERR_DATASET_FOLDER_INVALID = ErrorSpec(
    code="dataset_folder_invalid",
    message="資料夾路徑不正確",
    hint="請填寫 data/datasets/ 底下的相對路徑，不可使用絕對路徑或「..」",
)
ERR_DATASET_FOLDER_NOT_FOUND = ErrorSpec(
    code="dataset_folder_not_found",
    message="在 data/datasets/ 底下找不到這個資料夾",
    hint="請確認資料夾已放在伺服器的 data/datasets/ 目錄內且名稱正確",
    status_code=404,
)
ERR_DATASET_IN_USE = ErrorSpec(
    code="dataset_in_use",
    message="這個資料集正在使用中，無法刪除",
    hint="使用中、內建、匯入中，或類別已被檢驗、工單、新類別候選引用的資料集不可刪除",
    status_code=409,
)
ERR_EXPECTED_LIST_CODE_TAKEN = ErrorSpec(
    code="expected_list_code_taken",
    message="工單編號已存在",
    hint="工單編號不分大小寫不可重複，請換一個編號",
    status_code=409,
)
ERR_EXPECTED_LIST_INVALID = ErrorSpec(
    code="expected_list_invalid",
    message="工單內容不正確",
    hint="請確認工單編號、品項類別與數量",
)
ERR_EXPECTED_LIST_IN_USE = ErrorSpec(
    code="expected_list_in_use",
    message="這張工單已有檢驗紀錄，無法刪除",
    hint="已被檢驗引用的工單需保留以便追溯，可改為修改品項",
    status_code=409,
)
ERR_EXPECTED_LIST_CSV_INVALID = ErrorSpec(
    code="expected_list_csv_invalid",
    message="工單 CSV 內容有誤，未匯入任何工單",
    hint="CSV 第一列須為標題 code,class_id,quantity（或 工單編號,類別編號,數量）",
)
