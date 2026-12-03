"""暗底單件照片的保守前景外接框（純影像運算）。"""

import numpy as np
from PIL import Image


def single_dark_foreground(
    work: Image.Image, original_size: tuple[int, int],
) -> tuple[int, int, int, int] | None:
    """檢查四邊亮度與前景比例，回傳含各側 5% 邊界的原圖 xywh。"""
    brightness = np.asarray(work.convert("RGB")).max(axis=2)
    border = np.concatenate((brightness[:4].ravel(), brightness[-4:].ravel(),
                             brightness[:, :4].ravel(), brightness[:, -4:].ravel()))
    if border.mean() >= 15.0:
        return None
    mask = brightness > 25
    if not 0.01 <= mask.mean() <= 0.85:
        return None
    ys, xs = np.nonzero(mask)
    x1, y1, x2, y2 = xs.min(), ys.min(), xs.max() + 1, ys.max() + 1
    px, py = (x2 - x1) * 0.05, (y2 - y1) * 0.05
    x1, y1 = max(0, int(np.floor(x1 - px))), max(0, int(np.floor(y1 - py)))
    x2, y2 = min(work.width, int(np.ceil(x2 + px))), min(work.height, int(np.ceil(y2 + py)))
    if x2 - x1 < 16 or y2 - y1 < 16:
        return None
    sx, sy = original_size[0] / work.width, original_size[1] / work.height
    x1, y1, x2, y2 = round(x1 * sx), round(y1 * sy), round(x2 * sx), round(y2 * sy)
    return x1, y1, x2 - x1, y2 - y1
