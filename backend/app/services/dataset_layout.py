"""資料集資料夾結構解析與 zip 安全檢查（純檔案系統，不碰資料庫）。

結構：<根目錄>/<類別資料夾>/<影像檔>。若根目錄只是一層（或多層）包裝資料夾
（例如 zip 內為 mydata/classA/1.jpg），會自動往下一層找類別資料夾。
"""

from __future__ import annotations

import os
import re
import stat
import zipfile
from pathlib import Path, PurePosixPath

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
MAX_ZIP_UNCOMPRESSED = 4 * 1024 * 1024 * 1024
MAX_IMAGE_FILES = 50_000
_DRIVE_RE = re.compile(r"^[A-Za-z]:")


class LayoutError(ValueError):
    """資料夾結構或壓縮檔內容不符合規定（訊息為白話中文原因）。"""


def _ignored(parts: tuple[str, ...]) -> bool:
    return any(p.startswith(".") or p == "__MACOSX" for p in parts)


def is_image_name(name: str) -> bool:
    """依副檔名判斷是否為支援的影像檔。"""
    return PurePosixPath(name).suffix.lower() in IMAGE_EXTS


def group_by_class(rel_paths: list[tuple[str, ...]]) -> dict[str, list[tuple[str, ...]]]:
    """將影像相對路徑（已拆成路徑片段）依類別資料夾分組；自動剝除共同的包裝資料夾。"""
    paths = [p for p in rel_paths if p and not _ignored(p) and is_image_name(p[-1])]
    prefix = 0
    while paths and all(len(p) > prefix + 2 for p in paths) and len({p[prefix] for p in paths}) == 1:
        prefix += 1
    groups: dict[str, list[tuple[str, ...]]] = {}
    for p in paths:
        if len(p) == prefix + 2:
            groups.setdefault(p[prefix], []).append(p)
    return {label: sorted(files) for label, files in sorted(groups.items())}


def scan_folder(root: Path) -> dict[str, list[Path]]:
    """掃描伺服器上的資料夾（不跟隨符號連結），回傳 {類別資料夾名稱: [影像路徑]}。"""
    rels: list[tuple[str, ...]] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [d for d in dirnames if not (Path(dirpath) / d).is_symlink()]
        for fn in filenames:
            full = Path(dirpath) / fn
            if not full.is_symlink() and full.is_file():
                rels.append(full.relative_to(root).parts)
            if len(rels) > MAX_IMAGE_FILES:
                raise LayoutError(f"檔案數超過 {MAX_IMAGE_FILES} 個上限")
    return {label: [root.joinpath(*p) for p in files] for label, files in group_by_class(rels).items()}


def _safe_member_parts(info: zipfile.ZipInfo) -> tuple[str, ...]:
    name = info.filename.replace("\\", "/")
    if name.startswith("/") or _DRIVE_RE.match(name) or "\x00" in name:
        raise LayoutError(f"壓縮檔含有絕對路徑：{info.filename}")
    parts = tuple(p for p in name.split("/") if p not in ("", "."))
    if ".." in parts:
        raise LayoutError(f"壓縮檔含有「..」路徑：{info.filename}")
    if stat.S_ISLNK(info.external_attr >> 16):
        raise LayoutError(f"壓縮檔含有符號連結：{info.filename}")
    if info.flag_bits & 0x1:
        raise LayoutError("壓縮檔有加密，無法讀取")
    return parts


def scan_zip(zf: zipfile.ZipFile) -> dict[str, list[str]]:
    """檢查 zip 每個成員的安全性並回傳 {類別資料夾名稱: [zip 成員名稱]}。"""
    by_parts: dict[tuple[str, ...], str] = {}
    total = 0
    for info in zf.infolist():
        parts = _safe_member_parts(info)
        if info.is_dir() or not parts:
            continue
        total += int(info.file_size)
        if total > MAX_ZIP_UNCOMPRESSED:
            raise LayoutError("壓縮檔解壓縮後超過 4 GB 上限")
        by_parts[parts] = info.filename
        if len(by_parts) > MAX_IMAGE_FILES:
            raise LayoutError(f"檔案數超過 {MAX_IMAGE_FILES} 個上限")
    return {label: [by_parts[p] for p in files] for label, files in group_by_class(list(by_parts)).items()}
