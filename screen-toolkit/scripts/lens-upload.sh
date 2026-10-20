#!/usr/bin/env bash
# Args:
#   Format 1: $1=image_file
#   Format 2: $1=gx $2=gy $3=gw $4=gh
#
# Uploads an image and opens it in Google Lens.
# Exit 1 — missing dependency (dep name written to stdout)
# Exit 2 — bad arguments or file not found
# Exit 3 — upload failed

set -euo pipefail

_require() {
    command -v "$1" >/dev/null 2>&1 \
        || { echo "$1"; exit 1; }
}

for dep in curl jq xdg-open; do
    _require "$dep"
done

CLEAN_FILE=""
cleanup() {
    if [ -n "$CLEAN_FILE" ]; then
        rm -f "$CLEAN_FILE"
    fi
}
trap cleanup EXIT

if [ -f "${1:-}" ]; then
    FILE="$1"
elif [ $# -ge 4 ]; then
    GX="$1"; GY="$2"; GW="$3"; GH="$4"
    FILE="/tmp/screen-toolkit-lens-$$.png"
    CLEAN_FILE="$FILE"
    _require grim
    sleep 0.1
    grim -g "${GX},${GY} ${GW}x${GH}" "$FILE" 2>/dev/null || exit 2
else
    exit 2
fi

[ -n "$FILE" ] && [ -f "$FILE" ] || exit 2

RESP=$(curl -sS -f -A 'Mozilla/5.0' --connect-timeout 20 --max-time 60 \
  -F "files[]=@$FILE" 'https://uguu.se/upload' 2>/dev/null) || \
RESP=$(curl -sS -A 'Mozilla/5.0' --connect-timeout 20 --max-time 60 \
  -F "files[]=@$FILE" 'https://uguu.se/upload.php' 2>/dev/null)

URL=$(printf '%s' "$RESP" | jq -r '.files[0].url // empty' 2>/dev/null)
if [ -n "$URL" ] && [[ "$URL" == http* ]]; then
    xdg-open "https://lens.google.com/uploadbyurl?url=$URL" >/dev/null 2>&1 &
else
    exit 3
fi
