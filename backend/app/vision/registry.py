"""視覺模型單例載入、釋放與 GPU 記憶體紀錄模組。"""

from __future__ import annotations

import gc
import time
from pathlib import Path
from typing import Any

import torch

from app.applog import log_event
from app.config import get_settings

_LOADED_MODELS: dict[str, Any] = {}


def get_device() -> torch.device:
    return torch.device("cuda" if torch.cuda.is_available() else "cpu")


def get_gpu_memory_mib() -> dict[str, float]:
    if not torch.cuda.is_available():
        return {"allocated_mib": 0.0, "reserved_mib": 0.0, "total_mib": 0.0}
    props = torch.cuda.get_device_properties(0)
    return {
        "allocated_mib": round(torch.cuda.memory_allocated(0) / (1024 * 1024), 2),
        "reserved_mib": round(torch.cuda.memory_reserved(0) / (1024 * 1024), 2),
        "total_mib": round(props.total_memory / (1024 * 1024), 2),
    }


def _freeze_eval(model: torch.nn.Module, device: torch.device) -> torch.nn.Module:
    model.eval()
    for param in model.parameters():
        param.requires_grad_(False)
    model.to(device)
    if torch.cuda.is_available():
        torch.cuda.synchronize()
    return model


def get_dinov2(model_name: str = "dinov2_vits14") -> Any:
    """載入 DINOv2 預訓練模型（僅推論模式）。"""
    if model_name not in ("dinov2_vits14", "dinov2_vitb14"):
        raise ValueError(f"不支援的特徵模型名稱: {model_name}")
    if model_name in _LOADED_MODELS:
        return _LOADED_MODELS[model_name]

    t0 = time.perf_counter()
    before_mem = get_gpu_memory_mib()
    device = get_device()
    model = torch.hub.load("facebookresearch/dinov2", model_name)
    _freeze_eval(model, device)
    elapsed_ms = (time.perf_counter() - t0) * 1000
    after_mem = get_gpu_memory_mib()

    _LOADED_MODELS[model_name] = model
    log_event(
        "vision.registry.load",
        {"model": model_name, "device": str(device), "before_vram": before_mem},
        {"after_vram": after_mem},
        elapsed_ms,
    )
    return model


def get_owlvit(model_name: str = "google/owlvit-base-patch32") -> tuple[Any, Any]:
    """載入 OWL-ViT 預訓練開放詞彙／範例圖偵測模型（僅推論模式）。"""
    cache_key = f"owlvit:{model_name}"
    if cache_key in _LOADED_MODELS:
        return _LOADED_MODELS[cache_key]

    from transformers import OwlViTForObjectDetection, OwlViTProcessor

    t0 = time.perf_counter()
    before_mem = get_gpu_memory_mib()
    device = get_device()
    processor = OwlViTProcessor.from_pretrained(model_name)
    model = OwlViTForObjectDetection.from_pretrained(model_name)
    _freeze_eval(model, device)
    elapsed_ms = (time.perf_counter() - t0) * 1000
    after_mem = get_gpu_memory_mib()

    pair = (processor, model)
    _LOADED_MODELS[cache_key] = pair
    log_event(
        "vision.registry.load",
        {"model": cache_key, "device": str(device), "before_vram": before_mem},
        {"after_vram": after_mem},
        elapsed_ms,
    )
    return pair


def get_owlv2(model_name: str = "google/owlv2-base-patch16-ensemble") -> tuple[Any, Any]:
    """載入 OWLv2 預訓練開放詞彙偵測模型（僅推論模式）。"""
    cache_key = f"owlv2:{model_name}"
    if cache_key in _LOADED_MODELS:
        return _LOADED_MODELS[cache_key]

    from transformers import Owlv2ForObjectDetection, Owlv2Processor

    t0 = time.perf_counter()
    before_mem = get_gpu_memory_mib()
    device = get_device()
    processor = Owlv2Processor.from_pretrained(model_name)
    model = Owlv2ForObjectDetection.from_pretrained(model_name)
    _freeze_eval(model, device)
    elapsed_ms = (time.perf_counter() - t0) * 1000
    after_mem = get_gpu_memory_mib()

    pair = (processor, model)
    _LOADED_MODELS[cache_key] = pair
    log_event(
        "vision.registry.load",
        {"model": cache_key, "device": str(device), "before_vram": before_mem},
        {"after_vram": after_mem},
        elapsed_ms,
    )
    return pair


def get_mobilesam(checkpoint_path: Path | None = None) -> Any:
    """載入 MobileSAM 分割模型並回傳 SamPredictor（僅推論模式）。"""
    cache_key = "mobilesam"
    if cache_key in _LOADED_MODELS:
        return _LOADED_MODELS[cache_key]

    from mobile_sam import SamPredictor, sam_model_registry

    ckpt = checkpoint_path or (get_settings().data_path / "models" / "mobile_sam.pt")
    t0 = time.perf_counter()
    before_mem = get_gpu_memory_mib()
    device = get_device()
    sam = sam_model_registry["vit_t"](checkpoint=str(ckpt))
    _freeze_eval(sam, device)
    predictor = SamPredictor(sam)
    elapsed_ms = (time.perf_counter() - t0) * 1000
    after_mem = get_gpu_memory_mib()

    _LOADED_MODELS[cache_key] = predictor
    log_event(
        "vision.registry.load",
        {"model": cache_key, "checkpoint": ckpt.name, "device": str(device), "before_vram": before_mem},
        {"after_vram": after_mem},
        elapsed_ms,
    )
    return predictor


def unload_model(model_name: str) -> bool:
    model = _LOADED_MODELS.pop(model_name, None)
    if model is None:
        return False
    del model
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    log_event("vision.registry.unload", {"model": model_name}, {"vram": get_gpu_memory_mib()}, 0)
    return True


def unload_all() -> None:
    for name in list(_LOADED_MODELS.keys()):
        unload_model(name)


def ensure_vram_headroom(min_free_mib: float = 500.0, keep: set[str] | None = None) -> bool:
    """當顯示卡剩餘記憶體不足時，依 SPEC 11.2 釋放未鎖定的已載入模型。"""
    if not torch.cuda.is_available():
        return True
    mem = get_gpu_memory_mib()
    free_mib = mem["total_mib"] - mem["reserved_mib"]
    if free_mib >= min_free_mib:
        return True

    keep_set = keep or set()
    unloaded: list[str] = []
    for name in list(_LOADED_MODELS.keys()):
        if name not in keep_set:
            unload_model(name)
            unloaded.append(name)
            mem = get_gpu_memory_mib()
            if mem["total_mib"] - mem["reserved_mib"] >= min_free_mib:
                break

    log_event(
        "vision.registry.vram_fallback",
        {"min_free_mib": min_free_mib, "keep": sorted(keep_set)},
        {"unloaded": unloaded, "after_vram": get_gpu_memory_mib()},
        0,
    )
    return True


def measure_all_models_vram(dinov2_name: str = "dinov2_vits14") -> dict[str, Any]:
    """依序載入三個視覺模型並量測同時駐留時的顯示卡記憶體用量。"""
    t0 = time.perf_counter()
    baseline = get_gpu_memory_mib()
    get_owlv2()
    after_owlv2 = get_gpu_memory_mib()
    get_mobilesam()
    after_mobilesam = get_gpu_memory_mib()
    get_dinov2(dinov2_name)
    after_all = get_gpu_memory_mib()
    elapsed_ms = (time.perf_counter() - t0) * 1000
    snapshot = {
        "dinov2_model": dinov2_name,
        "loaded_models": sorted(_LOADED_MODELS.keys()),
        "baseline": baseline,
        "after_owlv2": after_owlv2,
        "detector": "owlv2",
        "after_mobilesam": after_mobilesam,
        "after_all_three": after_all,
    }
    log_event("vision.registry.vram_snapshot", {"dinov2_model": dinov2_name}, snapshot, elapsed_ms)
    return snapshot
