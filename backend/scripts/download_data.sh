#!/usr/bin/env bash
# 下載 T-LESS 的三個檔案到 data/tless/ 並解壓縮（可中斷重跑）。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
cd "$PROJECT_ROOT"

DEST="data/tless"
BASE="https://huggingface.co/datasets/bop-benchmark/tless/resolve/main"
FILES=(
  "tless_base.zip"
  "tless_train_primesense.zip"
  "tless_test_primesense_bop19.zip"
)

mkdir -p "$DEST"
for f in "${FILES[@]}"; do
  if [ -f "$DEST/$f.done" ]; then
    echo "skip $f (already completed)"
    continue
  fi

  url="$BASE/$f"
  http_code=$(curl -sIL -o /dev/null -w "%{http_code}" "$url")
  echo "HEAD $f -> HTTP $http_code"
  if [ "$http_code" != "200" ]; then
    echo "ERROR: $url returned HTTP $http_code" >&2
    exit 1
  fi

  echo "download $f ..."
  curl -L --fail --retry 3 -C - -o "$DEST/$f" "$url"
  echo "unzip $f ..."
  unzip -q -o "$DEST/$f" -d "$DEST"
  touch "$DEST/$f.done"
done

echo "done. zip sizes:"
ls -lh "$DEST"/*.zip
echo "contents of $DEST:"
ls -la "$DEST"
