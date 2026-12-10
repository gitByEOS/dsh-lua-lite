#!/usr/bin/env bash
# 用本仓库的 uv 环境启动终端。工作区默认是仓库根。
# 数据目录沿用已有的 DSH_LUA_HOME，未设置时由程序使用 ~/.dsh-lua。
# 未指定 --models-file 且设置了 DSH_BASE_URL 时，没有 tui-models.json 才请求一次 /api/tags。

set -euo pipefail

root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$root"

has_opt() {
  local name=$1
  shift || true
  local arg
  for arg in "$@"; do
    if [[ "$arg" == "$name" || "$arg" == "$name="* ]]; then
      return 0
    fi
  done
  return 1
}

args=("$@")
use_tags=0
if ! has_opt --models-file "${args[@]+"${args[@]}"}" && ! has_opt --project "${args[@]+"${args[@]}"}" && [[ -n "${DSH_BASE_URL:-}" ]]; then
  use_tags=1
fi

forward=()
effort="${EFFORT:-}"
skip_effort=0
for arg in "${args[@]+"${args[@]}"}"; do
  if [[ "$use_tags" -eq 1 && "$skip_effort" -eq 1 ]]; then
    effort=$arg
    skip_effort=0
    continue
  fi
  if [[ "$use_tags" -eq 1 && "$arg" == --effort ]]; then
    skip_effort=1
    continue
  fi
  if [[ "$use_tags" -eq 1 && "$arg" == --effort=* ]]; then
    effort=${arg#--effort=}
    continue
  fi
  forward+=("$arg")
done
if [[ "$skip_effort" -eq 1 ]]; then
  forward+=(--effort)
fi

if ! has_opt --workspace "${forward[@]+"${forward[@]}"}" && ! has_opt --project "${forward[@]+"${forward[@]}"}"; then
  forward=(--workspace "$root" "${forward[@]+"${forward[@]}"}")
fi

if [[ "$use_tags" -eq 0 ]] && ! has_opt --models-file "${args[@]+"${args[@]}"}" && ! has_opt --project "${args[@]+"${args[@]}"}"; then
  echo "请设置 DSH_BASE_URL。脚本从该端点的 /api/tags 进入选择页，不必先给 --model。" >&2
  exit 2
fi

models_file=""

if [[ "$use_tags" -eq 1 ]]; then
  if ! models_file=$(uv run --extra tui python - "$effort" <<'PY'
import sys

from dsh_lua.channels.agent_workbench import RequestError
from dsh_lua.channels.tui.catalog import ensure_catalog

try:
    print(ensure_catalog(sys.argv[1] or None))
except RequestError as error:
    print(str(error), file=sys.stderr)
    raise SystemExit(1)
PY
); then
    if [[ -n "${MODEL:-}" ]]; then
      echo "读不到 ${DSH_BASE_URL}/api/tags，改用已设置的 MODEL 进入选择页" >&2
      rm -f "$models_file"
      models_file=""
    else
      exit 1
    fi
  fi
fi

if [[ -n "$models_file" ]]; then
  forward+=(--models-file "$models_file")
fi

uv run --extra tui -- dsh-lua-tui "${forward[@]}"
