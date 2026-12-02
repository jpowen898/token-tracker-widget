#!/usr/bin/env bash
# Links this repository into the user's GNOME Shell extensions directory under
# the extension's UUID and enables it. On Wayland a new extension is only
# picked up after logging out and back in.
set -euo pipefail

uuid="token-tracker@jpowen898.github.io"
src="$(cd "$(dirname "$0")" && pwd)"
dest="$HOME/.local/share/gnome-shell/extensions/$uuid"

mkdir -p "$(dirname "$dest")"
ln -sfn "$src" "$dest"

if ! gnome-extensions enable "$uuid" 2>/dev/null; then
    current="$(gsettings get org.gnome.shell enabled-extensions)"
    if [[ "$current" != *"'$uuid'"* ]]; then
        gsettings set org.gnome.shell enabled-extensions "${current%]*}, '$uuid']"
    fi
    echo "Enabled for the next login: log out and back in to load it."
fi
