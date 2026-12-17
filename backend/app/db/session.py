"""資料庫連線與初始設定種子模組。"""

from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.applog import log_db_write
from app.config import get_settings
from app.db.models import Dataset, ModelEntry, ToolSetting

_engine = None
_SessionLocal = None


def get_engine():
    global _engine
    if _engine is None:
        settings = get_settings()
        _engine = create_engine(
            settings.database_url,
            pool_pre_ping=True,
            future=True,
        )
    return _engine


def get_session_factory():
    global _SessionLocal
    if _SessionLocal is None:
        _SessionLocal = sessionmaker(
            bind=get_engine(),
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
        )
    return _SessionLocal


def get_db() -> Generator[Session, None, None]:
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()


INITIAL_TOOLS: list[tuple[str, str, str]] = [
    ("locate_parts", "找出照片中的零件", "read"),
    ("classify_parts", "辨識零件類別", "read"),
    ("find_similar", "找相似的零件", "read"),
    ("get_expected_list", "查詢工單", "read"),
    ("generate_report", "產生檢驗報表", "read"),
    ("query_tool_calls", "查詢執行紀錄", "read"),
    ("list_classes", "查詢類別目錄", "read"),
    ("propose_class", "提出新類別", "write"),
    ("add_sample", "把照片加入既有類別", "write"),
]

INITIAL_IMAGE_MODELS: list[tuple[str, int, bool]] = [
    ("dinov2_vits14", 384, True),
    ("dinov2_vitb14", 768, False),
]


BUILTIN_DATASET_NAME = "T-LESS"


def seed_builtin_dataset(db: Session) -> int | None:
    """尚無任何資料集時建立內建 T-LESS 資料集並設為使用中；回傳新建編號（已存在則 None）。"""
    if db.execute(select(Dataset.dataset_id).limit(1)).first() is not None:
        return None
    ds = Dataset(
        name=BUILTIN_DATASET_NAME,
        description="T-LESS 工業零件資料集（內建）",
        source="builtin",
        status="ready",
        is_active=True,
    )
    db.add(ds)
    db.flush()
    return int(ds.dataset_id)


def seed_initial_data(db: Session) -> dict[str, int]:
    """冪等寫入 9 個預設工具、2 個本機影像特徵模型設定與內建 T-LESS 資料集。"""
    pending_logs: list[tuple[str, object, str]] = []
    inserted_tools = 0
    for tool_name, display_name, effect in INITIAL_TOOLS:
        existing = db.get(ToolSetting, tool_name)
        if existing is None:
            db.add(
                ToolSetting(
                    tool_name=tool_name,
                    display_name=display_name,
                    effect=effect,
                    enabled=True,
                )
            )
            db.flush()
            pending_logs.append(("tool_setting", tool_name, "insert"))
            inserted_tools += 1

    active_image_exists = (
        db.execute(
            select(ModelEntry).where(
                ModelEntry.kind == "image_feature",
                ModelEntry.is_active.is_(True),
            )
        )
        .scalars()
        .first()
        is not None
    )

    inserted_models = 0
    for name, dimension, default_active in INITIAL_IMAGE_MODELS:
        existing_model = (
            db.execute(
                select(ModelEntry).where(
                    ModelEntry.provider.is_(None),
                    ModelEntry.name == name,
                    ModelEntry.kind == "image_feature",
                )
            )
            .scalars()
            .first()
        )
        if existing_model is None:
            m = ModelEntry(
                provider=None,
                name=name,
                kind="image_feature",
                dimension=dimension,
                supports_tools=None,
                is_active=(default_active and not active_image_exists),
            )
            db.add(m)
            db.flush()
            pending_logs.append(("model", m.model_id, "insert"))
            inserted_models += 1
            if m.is_active:
                active_image_exists = True

    builtin_ds = seed_builtin_dataset(db)
    if builtin_ds is not None:
        pending_logs.append(("dataset", builtin_ds, "insert"))

    db.commit()
    for table, pk, action in pending_logs:
        log_db_write(table, pk, action)
    return {"inserted_tools": inserted_tools, "inserted_models": inserted_models}
