#!/usr/bin/env bash
set -euo pipefail
DEST="${XDG_CONFIG_HOME:-$HOME/.config}/inkscape/extensions/sticker_tools"
rm -rf "$DEST"
echo "Removed $DEST"
