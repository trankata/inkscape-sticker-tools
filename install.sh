#!/usr/bin/env bash
set -euo pipefail
HERE="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
DEST="${XDG_CONFIG_HOME:-$HOME/.config}/inkscape/extensions/sticker_tools"
mkdir -p "$DEST"
cp -rv "$HERE/sticker_trace.py" "$HERE/sticker_trace.inx" "$HERE/vendor" "$DEST/"
echo
echo "Installed into $DEST"
echo "Restart Inkscape: Extensions > Sticker Tools > Trace Transparent Image"
if ! command -v potrace >/dev/null 2>&1; then
  echo "WARNING: potrace not found. Install it (Linux: apt install potrace)." >&2
fi
