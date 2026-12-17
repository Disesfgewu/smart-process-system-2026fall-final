"""產生展示用工單：DEMO-01～05 直接建立，DEMO-CSV-01～03 寫成 CSV 供示範上傳，並輸出示範手冊。

類別編號依 T-LESS 物件編號對應，不寫死，舊（25–48）與新（1–24）資料庫都適用。可重複執行：已存在的工單不會重建。
用法：cd backend && .venv/bin/python scripts/make_demo_orders.py
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path

from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_settings  # noqa: E402
from app.db.models import Dataset, ExpectedItem, ExpectedList, PartClass  # noqa: E402
from app.db.session import get_session_factory  # noqa: E402
from app.services.expected_list_admin import create_work_order_service, find_order_by_code  # noqa: E402

# (編號, 搭配照片, 品項 [(T-LESS 物件編號, 數量)], 預期結果)
DIRECT = [
    ("DEMO-01", "01_known_cls1.png", [(1, 1)], "相符：照片中正好是 1 個該類別零件"),
    ("DEMO-02", "01_known_cls1.png", [(1, 1), (3, 1)], "不符：工單另要 1 個類別（照片 02 的零件），照片中沒有，會列為短少"),
    ("DEMO-03", "01_known_cls1.png", [(5, 1)], "不符：工單要的類別和照片不同，一邊短少、一邊多出"),
    ("DEMO-04", "16_unseen_A_view1.png", [(1, 1)], "無法確定：照片中是沒看過的零件，需人工確認，可再示範送審新類別"),
]
CSV_ORDERS = [
    ("DEMO-CSV-01", "02_known_cls2.png", [(3, 1)], "相符"),
    ("DEMO-CSV-02", "03_known_cls3.png", [(4, 1), (5, 1)], "不符：短少 1 個（照片 04 的類別）"),
    ("DEMO-CSV-03", "15_known_cls24.png", [(29, 2)], "不符：工單要 2 個，照片只有 1 個"),
]


def main() -> None:
    out_dir = get_settings().data_path / "samples" / "demo_samples"
    with get_session_factory()() as db:
        tless = db.execute(select(Dataset).where(Dataset.name == "T-LESS")).scalars().one()
        obj_to_class = {
            int(c.dataset_object_id): int(c.class_id)
            for c in db.execute(select(PartClass).where(PartClass.dataset_id == tless.dataset_id)).scalars()
            if c.dataset_object_id is not None
        }

        def items(pairs):
            return [{"class_id": obj_to_class[obj], "quantity": qty} for obj, qty in pairs]

        def label(pairs):
            return "、".join(f"類別 {obj_to_class[obj]} × {qty}" for obj, qty in pairs)

        rows = [(code, photo, label(pairs), expect) for code, photo, pairs, expect in DIRECT]
        # DEMO-05：複製場景工單 W-0006，把數量最多的類別再加 1，搭配照片 27 示範數量不符。
        w6 = db.execute(select(ExpectedList).where(ExpectedList.code == "W-0006")).scalars().one()
        w6_items = sorted(
            ((int(i.class_id), int(i.quantity)) for i in db.execute(
                select(ExpectedItem).where(ExpectedItem.list_id == w6.list_id)).scalars()),
            key=lambda x: (-x[1], x[0]),
        )
        bumped = [(cid, qty + 1 if n == 0 else qty) for n, (cid, qty) in enumerate(w6_items)]
        direct_orders = [(code, items(pairs)) for code, _photo, pairs, _e in DIRECT]
        direct_orders.append(("DEMO-05", [{"class_id": c, "quantity": q} for c, q in sorted(bumped)]))
        rows.append(("DEMO-05", "27_scene_W0006.png", "、".join(f"類別 {c} × {q}" for c, q in sorted(bumped)),
                     f"不符：與 W-0006 相同，但類別 {bumped[0][0]} 多要 1 個"))

        for code, order_items in direct_orders:
            if find_order_by_code(db, code) is None:
                create_work_order_service(db, code, tless.dataset_id, order_items)
                print("created", code)
            else:
                print("exists ", code)

    csv_path = out_dir / "demo_orders.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.writer(fp)
        writer.writerow(["工單編號", "類別編號", "數量"])
        for code, _photo, pairs, _e in CSV_ORDERS:
            for it in items(pairs):
                writer.writerow([code, it["class_id"], it["quantity"]])

    lines = [
        "# 展示用工單",
        "",
        "由 `backend/scripts/make_demo_orders.py` 產生，類別編號依目前資料庫的 T-LESS 對應。",
        "示範方式：在「問助理」上傳照片，輸入「請和工單 <編號> 比對」。",
        "",
        "## 已建立的工單",
        "",
        "| 工單 | 搭配照片 | 工單內容 | 預期結果 |",
        "| --- | --- | --- | --- |",
        *[f"| {c} | {p} | {l} | {e} |" for c, p, l, e in rows],
        "| W-0001／W-0002／W-0006 | 28／26／27 | 依 T-LESS 場景標註 | 場景點交（密集遮擋時可能誤判，需人工確認） |",
        "",
        "## 示範 CSV 上傳（demo_orders.csv，尚未建立）",
        "",
        "在「工單」頁選 T-LESS 資料集，上傳同資料夾的 `demo_orders.csv`，會建立以下工單：",
        "",
        "| 工單 | 搭配照片 | 工單內容 | 預期結果 |",
        "| --- | --- | --- | --- |",
        *[f"| {c} | {p} | {label(pairs)} | {e} |" for c, p, pairs, e in CSV_ORDERS],
        "",
    ]
    (out_dir / "DEMO_ORDERS.md").write_text("\n".join(lines), encoding="utf-8")
    print("wrote", csv_path, out_dir / "DEMO_ORDERS.md")


if __name__ == "__main__":
    main()
