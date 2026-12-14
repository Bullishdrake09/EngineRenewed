#!/usr/bin/env bash
set -euo pipefail
base="${XDG_DATA_HOME:-$HOME/.local/share}/EngineRenewed"
dir=$(dirname "$(readlink -f "$0")")
[[ -f "$dir/.engine-renewed" && "$base/current" -ef "$dir" ]] || {
    echo 'Use the uninstaller from the current installation.' >&2
    exit 1
}
if [[ ${1:-} != --yes ]]; then
    read -r -p 'Uninstall EngineRenewed? Your settings and models will be kept. [y/N] ' response
    [[ "$response" == [yY] ]] || exit 0
fi
for pair in engine-renewed:start.sh engine-renewed-uninstall:uninstall.sh; do
    link="$HOME/.local/bin/${pair%:*}"
    if [[ -L "$link" && "$(readlink "$link")" == "$base/current/${pair#*:}" ]]; then
        rm -- "$link"
    fi
done
menu="${XDG_DATA_HOME:-$HOME/.local/share}/applications/engine-renewed.desktop"
desk=$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")
for target in "$menu" "$desk/EngineRenewed.desktop"; do
    if [[ -f "$target" ]] && grep -Fxq 'X-EngineRenewed-Managed=true' "$target"; then
        rm -- "$target"
    fi
done
rm -- "$base/current"
for tree in "$base"/build.??????????; do
    [[ -d "$tree" && ! -L "$tree" && -f "$tree/.engine-renewed" ]] || continue
    if ! keep=$(find "$tree" -iname '*.kryonix*' -print -quit) || [[ -n "$keep" ]]; then
        printf 'Keeping the folder to protect your model: %s\n' "$tree"
    else
        rm -rf -- "$tree"
    fi
done
rmdir -- "$base" 2>/dev/null || true
echo 'EngineRenewed has been uninstalled.'
