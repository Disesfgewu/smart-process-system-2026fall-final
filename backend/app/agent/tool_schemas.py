"""八個 MCP 工具的 JSON Schema 定義（支援可選 null 參數）。"""

from __future__ import annotations

from typing import Any

TOOL_SCHEMAS: dict[str, dict[str, Any]] = {
    "locate_parts": {
        "type": "object",
        "properties": {
            "image_id": {"type": "integer", "description": "已上傳照片的編號"},
            "find_mode": {
                "type": ["string", "null"],
                "enum": ["all", "class", "example", None],
                "description": "找法：all（全部零件）、class（指定類別）、example（依範例框）",
            },
            "class_id": {"type": ["integer", "null"], "description": "find_mode 為 class 時必填的類別編號"},
            "example_bbox": {
                "type": ["array", "null"],
                "items": {"type": "integer"},
                "description": "find_mode 為 example 時必填的範例方框 [x, y, w, h]",
            },
            "allow_downscale": {
                "type": ["boolean", "null"],
                "description": "照片長邊超過 2000 像素時是否自動縮小後重試（預設 false）",
            },
        },
        "required": ["image_id"],
        "additionalProperties": False,
    },
    "classify_parts": {
        "type": "object",
        "properties": {
            "inspection_id": {"type": "integer", "description": "待辨識的檢驗編號"},
            "expected_list_code": {
                "type": ["string", "null"],
                "description": "可選的工單編號（例如 W-0002），供比對數量",
            },
        },
        "required": ["inspection_id"],
        "additionalProperties": False,
    },
    "find_similar": {
        "type": "object",
        "properties": {
            "detection_id": {"type": ["integer", "null"], "description": "場景偵測編號（與 sample_id 二擇一）"},
            "sample_id": {"type": ["integer", "null"], "description": "樣本照片編號（與 detection_id 二擇一）"},
        },
        "required": [],
        "additionalProperties": False,
    },
    "get_expected_list": {
        "type": "object",
        "properties": {
            "code": {"type": ["string", "null"], "description": "工單編號（例如 W-0002）；省略或 null 則列出所有工單"},
            "class_id": {"type": ["integer", "null"], "description": "省略 code 時，只列出含有此類別的工單"},
        },
        "required": [],
        "additionalProperties": False,
    },
    "generate_report": {
        "type": "object",
        "properties": {
            "start_date": {"type": ["string", "null"], "description": "起始日期 YYYY-MM-DD（可省略）"},
            "end_date": {"type": ["string", "null"], "description": "結束日期 YYYY-MM-DD（可省略）"},
            "period": {
                "type": ["string", "null"],
                "description": "快捷期間：today、week 或 month（未填起訖日預設 today）",
            },
        },
        "required": [],
        "additionalProperties": False,
    },
    "list_classes": {
        "type": "object",
        "properties": {
            "class_id": {
                "type": ["integer", "null"],
                "description": "要查看細節的類別編號；省略則列出全部類別摘要",
            },
        },
        "required": [],
        "additionalProperties": False,
    },
    "query_tool_calls": {
        "type": "object",
        "properties": {
            "period": {"type": ["string", "null"], "description": "查詢期間：today、week 或 month"},
            "start_date": {"type": ["string", "null"], "description": "起始日期 YYYY-MM-DD"},
            "end_date": {"type": ["string", "null"], "description": "結束日期 YYYY-MM-DD"},
            "status": {
                "type": ["string", "null"],
                "description": "執行狀態篩選：ok、error、held 或 denied",
            },
            "tool_name": {"type": ["string", "null"], "description": "工具程式名稱篩選"},
            "page": {"type": ["integer", "null"], "description": "頁碼（預設 1）"},
            "page_size": {"type": ["integer", "null"], "description": "每頁筆數（預設 20）"},
        },
        "required": [],
        "additionalProperties": False,
    },
    "propose_class": {
        "type": "object",
        "properties": {
            "candidate_id": {"type": "integer", "description": "要送審建立新類別的候選編號"},
        },
        "required": ["candidate_id"],
        "additionalProperties": False,
    },
    "add_sample": {
        "type": "object",
        "properties": {
            "detection_id": {"type": "integer", "description": "要加入類別的偵測編號"},
            "class_id": {"type": "integer", "description": "目標既有類別編號"},
        },
        "required": ["detection_id", "class_id"],
        "additionalProperties": False,
    },
}
