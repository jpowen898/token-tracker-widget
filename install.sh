#!/usr/bin/env bash
# Links the extension into the user's GNOME Shell extensions directory and
# enables it. On Wayland a new extension is only picked up after logging out
# and back in.
set -euo pipefail

uuid="token-tracker@jowen"
src="$(cd "$(dirname "$0")" && pwd)/$uuid"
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
