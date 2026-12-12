#!/usr/bin/env bash
set -euo pipefail
HERE="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
DEST="${XDG_CONFIG_HOME:-$HOME/.config}/inkscape/extensions/sticker_tools"
mkdir -p "$DEST"
cp -v "$HERE"/*.py "$HERE"/*.inx "$DEST/"
# older versions shipped a vendored svgelements copy
rm -rf "$DEST/vendor"
echo
echo "Installed into $DEST"
echo "Restart Inkscape: Extensions > Sticker Tools"
if ! command -v potrace >/dev/null 2>&1; then
  echo "WARNING: potrace not found. Install it (Linux: apt install potrace)." >&2
fi
