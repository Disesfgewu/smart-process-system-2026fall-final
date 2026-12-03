"""白話繁體中文錯誤訊息與應用程式例外定義（依 SPEC 第 6.3 與 7.1 節）。"""

from dataclasses import dataclass


class AppError(Exception):
    """系統統一可預期錯誤，對應 JSON 回應中的 code / message / hint。"""

    def __init__(
        self,
        code: str,
        message: str,
        hint: str = "",
        status_code: int = 400,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.status_code = status_code

    def to_dict(self) -> dict[str, str]:
        return {
            "code": self.code,
            "message": self.message,
            "hint": self.hint,
        }


@dataclass(frozen=True)
class ErrorSpec:
    code: str
    message: str
    hint: str
    status_code: int = 400


# 6.3 必須處理的工具失敗情況
ERR_IMAGE_TOO_LARGE = ErrorSpec(
    code="image_too_large",
    message="照片太大，無法處理",
    hint="把照片縮小到長邊 2000 像素以內再試一次",
)
ERR_NO_PARTS_FOUND = ErrorSpec(
    code="no_parts_found",
    message="照片裡沒有找到任何零件",
    hint="請使用者重拍或靠近一點，不要猜測結果",
)
ERR_EXAMPLE_BOX_TOO_SMALL = ErrorSpec(
    code="example_box_too_small",
    message="選取的範圍太小，無法當作範例",
    hint="請使用者框選完整的零件",
)
ERR_NO_CLASSES_YET = ErrorSpec(
    code="no_classes_yet",
    message="還沒有建立任何類別，無法辨識",
    hint="先建立類別",
)
ERR_EXPECTED_LIST_NOT_FOUND = ErrorSpec(
    code="expected_list_not_found",
    message="找不到這個工單編號",
    hint="回傳最接近的三個編號，請使用者確認",
    status_code=404,
)
ERR_NO_INSPECTIONS_IN_RANGE = ErrorSpec(
    code="no_inspections_in_range",
    message="這段期間沒有檢驗紀錄",
    hint="如實告知",
    status_code=404,
)
ERR_TOO_SIMILAR_TO_EXISTING = ErrorSpec(
    code="too_similar_to_existing",
    message="這個零件和類別 {class_id} 很像",
    hint="建議改為併入類別 {class_id}",
    status_code=409,
)
ERR_CLASS_NOT_FOUND = ErrorSpec(
    code="class_not_found",
    message="沒有這個類別編號",
    hint="請使用者確認編號",
    status_code=404,
)
ERR_RECORD_NOT_FOUND = ErrorSpec(
    code="record_not_found",
    message="找不到這筆資料",
    hint="回到上一步重新取得編號",
    status_code=404,
)

# 刪除與安全相關錯誤（4.8、7.1、7.9）
ERR_LAST_SAMPLE_CANNOT_DELETE = ErrorSpec(
    code="last_sample_cannot_delete",
    message="每個類別至少要保留一張樣本，無法刪除最後一張",
    hint="若不再需要此照片，請先為該類別新增其他樣本後再刪除",
    status_code=409,
)
ERR_ACTIVE_MODEL_KEY_CANNOT_DELETE = ErrorSpec(
    code="active_model_key_cannot_delete",
    message="目前使用中的模型屬於這家服務，無法移除金鑰",
    hint="請先改選其他模型後，再移除這組金鑰",
    status_code=409,
)
ERR_MISSING_ENCRYPTION_KEY = ErrorSpec(
    code="missing_encryption_key",
    message="系統尚未設定加密主密鑰，無法安全儲存金鑰",
    hint="請聯絡管理員在環境設定檔中補上加密主密鑰後重新啟動服務",
    status_code=500,
)
ERR_INVALID_PROVIDER_KEY = ErrorSpec(
    code="invalid_provider_key",
    message="金鑰驗證失敗，無法讀取服務的模型清單",
    hint="請確認輸入的金鑰是否正確且尚未過期",
    status_code=400,
)
ERR_TOOL_DISABLED = ErrorSpec(
    code="tool_disabled",
    message="這項功能目前已被停用，無法執行",
    hint="請前往「助理能做的事」頁面重新啟用該動作",
    status_code=403,
)
ERR_INVALID_FILE_PATH = ErrorSpec(
    code="invalid_file_path",
    message="無法存取指定路徑的檔案",
    hint="僅允許讀取系統資料目錄內的檔案",
    status_code=403,
)
ERR_INVALID_PERIOD = ErrorSpec(
    code="invalid_period",
    message="不支援的查詢期間",
    hint="請選擇今天、本週或本月",
    status_code=400,
)
ERR_MAX_RETRIES_EXCEEDED = ErrorSpec(
    code="max_retries_exceeded",
    message="同一步驟已連續重試達上限（3 次）",
    hint="請停下來向使用者說明原因，不要再重複嘗試",
    status_code=429,
)
ERR_APPROVAL_DENIED = ErrorSpec(
    code="approval_denied",
    message="使用者拒絕了這項修改資料的動作",
    hint="請向使用者如實回報未執行變更，不要重複提出相同請求",
    status_code=403,
)
ERR_APPROVAL_TIMEOUT = ErrorSpec(
    code="approval_timeout",
    message="等待核准超過 10 分鐘，已自動視為拒絕",
    hint="請向使用者說明核准已逾時且未寫入任何資料",
    status_code=408,
)
ERR_CANDIDATE_ALREADY_DECIDED = ErrorSpec(
    code="candidate_already_decided",
    message="這個候選已經處理過，無法重複送審",
    hint="請確認候選狀態或選擇其他待核准的候選",
    status_code=409,
)
ERR_EMPTY_IMAGE = ErrorSpec(
    code="empty_image",
    message="上傳的照片內容是空的",
    hint="請重新選擇有效的圖片檔案",
    status_code=400,
)
ERR_INVALID_IMAGE = ErrorSpec(
    code="invalid_image",
    message="無法辨識上傳的圖片檔案",
    hint="請上傳常見的 JPG 或 PNG 照片",
    status_code=400,
)
ERR_EMPTY_MESSAGE = ErrorSpec(
    code="empty_message",
    message="請先輸入想詢問的問題",
    hint="輸入問題內容後再送出",
    status_code=400,
)
ERR_NO_LOCAL_MODEL = ErrorSpec(
    code="no_local_model",
    message="本機模型服務尚未安裝對話模型",
    hint="請先在本機模型服務下載對話模型後再試",
    status_code=503,
)
ERR_PROVIDER_KEY_MISSING = ErrorSpec(
    code="provider_key_missing",
    message="尚未設定該雲端服務的金鑰",
    hint="請前往模型設定頁面儲存金鑰",
    status_code=400,
)
ERR_APPROVAL_ALREADY_DECIDED = ErrorSpec(
    code="approval_already_decided",
    message="這筆核准已經處理過",
    hint="請重新整理畫面確認最新狀態",
    status_code=409,
)
ERR_AGENT_RUN_FAILED = ErrorSpec(
    code="agent_run_failed",
    message="對話模型目前無法完成回覆，請確認模型服務狀態後再試一次",
    hint="請確認本機模型或雲端金鑰設定正常後重新送出",
    status_code=502,
)
ERR_AGENT_EXCEPTION = ErrorSpec(
    code="agent_exception",
    message="系統執行對話流程時發生異常，請稍後再試",
    hint="請稍後重試或查看後端執行紀錄",
    status_code=500,
)
ERR_TOOL_RPC_ERROR = ErrorSpec(
    code="tool_rpc_error",
    message="工具執行發生錯誤",
    hint="請確認輸入參數與工具狀態後再試一次",
    status_code=500,
)
ERR_TOOL_CALL_FAILED = ErrorSpec(
    code="tool_call_failed",
    message="工具執行失敗",
    hint="請依工具回傳原因修正參數後重試",
    status_code=400,
)
ERR_INVALID_CANDIDATE_STATUS = ErrorSpec(
    code="invalid_candidate_status",
    message="不支援的候選狀態篩選條件",
    hint="請選擇待核准、已建立、未建立或全部",
    status_code=400,
)
ERR_NO_MERGE_TARGET = ErrorSpec(
    code="no_merge_target",
    message="找不到可併入的既有類別",
    hint="目前沒有相近的已知類別可供併入，請改為核准建立新類別或不建立",
    status_code=400,
)
ERR_INVALID_TOOL_CALL_STATUS = ErrorSpec(
    code="invalid_tool_call_status",
    message="不支援的執行紀錄狀態篩選條件",
    hint="請選擇有效的狀態篩選條件",
    status_code=400,
)
ERR_INVALID_PROVIDER = ErrorSpec(
    code="invalid_provider",
    message="不支援的雲端服務名稱",
    hint="請選擇 Anthropic、NVIDIA 或 Google",
    status_code=400,
)
ERR_EMPTY_PROVIDER_KEY = ErrorSpec(
    code="empty_provider_key",
    message="請先輸入 API 金鑰",
    hint="貼上有效的金鑰後再試一次",
    status_code=400,
)
ERR_OLLAMA_UNREACHABLE = ErrorSpec(
    code="ollama_unreachable",
    message="無法連線至本機模型服務",
    hint="請確認本機模型服務已啟動後再重新讀取",
    status_code=503,
)
ERR_MODEL_NOT_CHAT = ErrorSpec(
    code="model_not_chat",
    message="這個模型不是對話模型，無法進行助理評測",
    hint="請選擇對話模型後再評測",
    status_code=400,
)
ERR_EVAL_ALREADY_RUNNING = ErrorSpec(
    code="eval_already_running",
    message="這個模型目前正在進行評測",
    hint="請等待目前的評測完成後再重新執行",
    status_code=409,
)
ERR_IMAGE_MODEL_CONFIRM_REQUIRED = ErrorSpec(
    code="image_model_confirm_required",
    message="更換影像特徵模型前需要先確認重新計算",
    hint="請確認後再執行重新計算",
    status_code=400,
)
ERR_IMAGE_RECOMPUTE_IN_PROGRESS = ErrorSpec(
    code="image_recompute_in_progress",
    message="影像特徵正在重新計算中，辨識功能暫時無法使用",
    hint="請等待特徵重新計算完成後再試",
    status_code=409,
)
ERR_TEXT_EMBED_UNAVAILABLE = ErrorSpec(
    code="text_embed_unavailable",
    message="這個來源的文字比對模型目前無法使用",
    hint="請改選支援文字比對的服務或先設定對應金鑰",
    status_code=400,
)
ERR_INTERNAL = ErrorSpec(
    code="internal_error",
    message="系統處理時發生未預期的錯誤",
    hint="請稍後再試一次，若持續發生請查看後端紀錄",
    status_code=500,
)
