"""產生報告與簡報用的 T-LESS 資料集預覽圖 figures/fig_dataset_preview.png。

內容：已知 24 類（系統類別 1–24）、保留的 6 種未見零件，以及 4 個測試場景，影像取自本機的 T-LESS。
執行（WSL）：backend/.venv/bin/python docs/final/build_dataset_figure.py
"""
from __future__ import annotations

import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
TLESS = ROOT / "data" / "tless"
OUT = Path(__file__).resolve().parent / "figures" / "fig_dataset_preview.png"
FONT = Path.home() / ".fonts" / "msjh.ttc"
FONT_BOLD = Path.home() / ".fonts" / "msjhbd.ttc"

UNSEEN = (2, 8, 18, 22, 28, 30)  # 計畫書固定保留、不建類別的 T-LESS 物件
KNOWN = [o for o in range(1, 31) if o not in UNSEEN]  # 類別編號 = 在此清單中的序號 + 1（報告表 13）
SCENES = (2, 6, 12, 20)
TRAIN_VIEW = 600  # 每個物件取同一個視角，方便並排比較

W, PAD, GAP = 2400, 48, 14
INK, MUTED, ACCENT, RED = (17, 24, 39), (107, 114, 128), (29, 78, 216), (185, 28, 28)


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT_BOLD if bold else FONT), size)


def object_tile(obj: int, size: int) -> Image.Image:
    """取物件訓練影像，依標註框裁成正方形並縮放。"""
    d = TRAIN_VIEW % 1296
    folder = TLESS / "train_primesense" / f"{obj:06d}"
    info = json.loads((folder / "scene_gt_info.json").read_text())[str(d)][0]
    x, y, w, h = info["bbox_obj"]
    side = int(max(w, h) * 1.25)
    cx, cy = x + w // 2, y + h // 2
    im = Image.open(folder / "rgb" / f"{d:06d}.png").convert("RGB")
    box = (cx - side // 2, cy - side // 2, cx + side // 2, cy + side // 2)
    return im.crop(box).resize((size, size), Image.LANCZOS)


def scene_tile(scene: int, width: int) -> Image.Image:
    rgb = sorted((TLESS / "test_primesense" / f"{scene:06d}" / "rgb").glob("*.png"))[0]
    im = Image.open(rgb).convert("RGB")
    return im.resize((width, int(width * im.height / im.width)), Image.LANCZOS)


def section(draw: ImageDraw.ImageDraw, y: int, title: str, sub: str) -> int:
    draw.rectangle((PAD, y + 6, PAD + 10, y + 50), fill=ACCENT)
    draw.text((PAD + 26, y), title, font=font(40, True), fill=INK)
    tw = draw.textlength(title, font=font(40, True))
    draw.text((PAD + 26 + tw + 24, y + 10), sub, font=font(28), fill=MUTED)
    return y + 72


def labelled(canvas: Image.Image, tile: Image.Image, x: int, y: int, label: str, color) -> int:
    canvas.paste(tile, (x, y))
    d = ImageDraw.Draw(canvas)
    f = font(26, True)
    tw = d.textlength(label, font=f)
    d.text((x + (tile.width - tw) / 2, y + tile.height + 6), label, font=f, fill=color)
    return y + tile.height + 44


def main() -> None:
    cols = 12
    tile = (W - 2 * PAD - (cols - 1) * GAP) // cols
    scene_w = (W - 2 * PAD - 3 * GAP) // 4
    scene_h = scene_tile(SCENES[0], scene_w).height
    height = 130 + 2 * (tile + 44 + GAP) + 72 + (tile + 44) + 40 + 72 + scene_h + 44 + 60
    canvas = Image.new("RGB", (W, height), (255, 255, 255))
    draw = ImageDraw.Draw(canvas)

    y = section(draw, PAD - 10, "已知零件 24 類", "系統類別 1–24；每類 24 張樣本建立原型，另 20 張做單件測試（括號內為 T-LESS 物件編號）")
    for i, obj in enumerate(KNOWN):
        r, c = divmod(i, cols)
        x = PAD + c * (tile + GAP)
        labelled(canvas, object_tile(obj, tile), x, y + r * (tile + 44 + GAP), f"類別 {i + 1}（{obj}）", INK)
    y += 2 * (tile + 44 + GAP) + 10

    y = section(draw, y, "未見零件 6 種", "不建立類別，用來測試系統能否判為「沒看過」並送人工核准")
    for i, obj in enumerate(UNSEEN):
        labelled(canvas, object_tile(obj, tile), PAD + i * (tile + GAP), y, f"T-LESS {obj}", RED)
    y += tile + 44 + 40

    y = section(draw, y, "測試場景 20 個", "每個場景取 10 張，依標註換算成工單 W-0001～W-0020；下圖為其中 4 個")
    for i, s in enumerate(SCENES):
        labelled(canvas, scene_tile(s, scene_w), PAD + i * (scene_w + GAP), y, f"場景 {s}（工單 W-{s:04d}）", INK)
    draw.text((PAD, height - 52), "影像來源：T-LESS（Hodan et al., WACV 2017），CC BY 4.0，http://cmp.felk.cvut.cz/t-less/",
              font=font(24), fill=MUTED)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(OUT, optimize=True)
    print(f"已輸出 {OUT}（{canvas.width}×{canvas.height}）")


if __name__ == "__main__":
    main()
