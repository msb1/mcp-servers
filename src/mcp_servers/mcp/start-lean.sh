#!/bin/sh
set -eu

command -v rg >/dev/null
if [ ! -d "$LEAN_PROJECT_PATH" ]; then
    git clone https://github.com/leanprover-community/physlib "$LEAN_PROJECT_PATH"
    if [ -n "${PHYSLIB_REVISION:-}" ]; then
        git -C "$LEAN_PROJECT_PATH" checkout --detach "$PHYSLIB_REVISION"
    fi
fi
cd "$LEAN_PROJECT_PATH"
revision=$(git rev-parse HEAD)
if [ -n "${PHYSLIB_REVISION:-}" ] && [ "$revision" != "$PHYSLIB_REVISION" ]; then
    echo "Physlib workspace differs from the requested commit: $revision" >&2
    exit 1
fi
export SWARM_PHYSLIB_REVISION="$revision"
SWARM_LEAN_TOOLCHAIN=$(cat lean-toolchain)
export SWARM_LEAN_TOOLCHAIN
ready=/workspace/.physlib-ready
if [ "$(cat "$ready" 2>/dev/null || true)" != "$revision" ] || [ ! -d .lake/build ]; then
    lake exe get_cache
    lake build
fi
lake build Mathlib
printf '%s\n' "$revision" > "$ready.tmp"
mv "$ready.tmp" "$ready"
exec lean-lsp-mcp --transport streamable-http --host 0.0.0.0 --port 9081
