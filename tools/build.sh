#!/usr/bin/env bash
# 在仓库根经 sdist 打出干净 wheel，写到 dist/。
set -euo pipefail

root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$root"

if ! command -v uv >/dev/null 2>&1; then
  echo "找不到 uv" >&2
  exit 1
fi

out="$root/dist"
rm -rf "$out"
uv build --out-dir "$out"

wheel=$(echo "$out"/dsh_lua-*-py3-none-any.whl)
if [[ ! -f "$wheel" ]]; then
  echo "构建完成但找不到 wheel：$out" >&2
  exit 1
fi

echo "wheel $wheel"
shasum -a 256 "$wheel"
