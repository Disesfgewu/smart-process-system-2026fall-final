#!/usr/bin/env bash
# 下載並驗證 MobileSAM、OWL-ViT、DINOv2 模型權重，並檢查本機 Ollama 模型（可重跑）。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
cd "$PROJECT_ROOT"

PYTHON="$PROJECT_ROOT/backend/.venv/bin/python"
if [ ! -x "$PYTHON" ]; then
  echo "ERROR: $PYTHON not found" >&2
  exit 1
fi

mkdir -p data/models

# 1. MobileSAM
SAM_URL="https://github.com/ChaoningZhang/MobileSAM/raw/master/weights/mobile_sam.pt"
SAM_PATH="data/models/mobile_sam.pt"
if [ -f "$SAM_PATH" ] && [ "$(stat -c%s "$SAM_PATH")" -gt 30000000 ]; then
  echo "skip mobile_sam.pt ($(stat -c%s "$SAM_PATH") bytes)"
else
  http_code=$(curl -sIL -o /dev/null -w "%{http_code}" "$SAM_URL")
  echo "HEAD mobile_sam.pt -> HTTP $http_code"
  if [ "$http_code" != "200" ]; then
    echo "ERROR: $SAM_URL returned HTTP $http_code" >&2
    exit 1
  fi
  curl -L --fail --retry 3 -o "$SAM_PATH.tmp" "$SAM_URL"
  size=$(stat -c%s "$SAM_PATH.tmp")
  if [ "$size" -le 30000000 ]; then
    echo "ERROR: mobile_sam.pt size too small ($size bytes)" >&2
    exit 1
  fi
  mv "$SAM_PATH.tmp" "$SAM_PATH"
  echo "saved mobile_sam.pt ($size bytes)"
fi

# 2. OWL-ViT & 3. DINOv2 (vits14 / vitb14)
"$PYTHON" - <<'PY'
import torch
from transformers import OwlViTForObjectDetection, OwlViTProcessor

print("Preloading google/owlvit-base-patch32 ...")
OwlViTProcessor.from_pretrained("google/owlvit-base-patch32")
OwlViTForObjectDetection.from_pretrained("google/owlvit-base-patch32")
print("OWL-ViT ready.")

for name, expected_dim in (("dinov2_vits14", 384), ("dinov2_vitb14", 768)):
    print(f"Preloading {name} ...")
    model = torch.hub.load("facebookresearch/dinov2", name)
    model.eval()
    with torch.inference_mode():
        out = model(torch.zeros(1, 3, 224, 224))
    assert out.shape == (1, expected_dim), f"unexpected shape {out.shape}"
    print(f"{name} ready, output shape={tuple(out.shape)}")
PY

# 4. 本機 Ollama qwen2.5:7b 檢查
OLLAMA_BIN="$(command -v ollama || true)"
if [ -z "$OLLAMA_BIN" ] && [ -x "$HOME/.local/ollama/bin/ollama" ]; then
  OLLAMA_BIN="$HOME/.local/ollama/bin/ollama"
fi
echo "Ollama binary: ${OLLAMA_BIN:-not found}"
if [ -f "$HOME/.ollama/models/manifests/registry.ollama.ai/library/qwen2.5/7b" ]; then
  echo "Ollama model qwen2.5:7b manifest found."
else
  echo "WARNING: Ollama model qwen2.5:7b manifest not found."
fi
