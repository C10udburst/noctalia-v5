#!/usr/bin/env bash
# lens-upload.sh — Google Lens reverse search, no third-party uploader.
#
# Args:
#   Format 1: $1=image_file
#   Format 2: $1=gx $2=gy $3=gw $4=gh   (grim region capture)
#
# Posts the image straight to Lens' own multipart upload endpoint (the same one
# the Chrome new-tab Lens button uses) and opens the results URL it redirects
# to. Anonymous: no account, no cookies of the user, no external host.
#
# Exit 1 — missing dependency (dep name written to stdout)
# Exit 2 — bad arguments or file not found
# Exit 3 — upload failed
# Used by: service.luau

set -euo pipefail

_require() {
    command -v "$1" >/dev/null 2>&1 \
        || { echo "$1"; exit 1; }
}

_require curl
_require xdg-open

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
    _require grim
    FILE="/tmp/screen-toolkit-lens-$$.png"
    CLEAN_FILE="$FILE"
    sleep 0.1
    grim -g "${1},${2} ${3}x${4}" "$FILE" 2>/dev/null || exit 2
else
    exit 2
fi

# Lens sniffs the bytes, but a matching MIME type keeps the upload path the
# same as a browser form submit.
case "${FILE,,}" in
    *.jpg | *.jpeg) MIME='image/jpeg' ;;
    *.webp) MIME='image/webp' ;;
    *.gif) MIME='image/gif' ;;
    *) MIME='image/png' ;;
esac

# SOCS pre-answers the EU consent interstitial; without it the upload bounces
# through consent.google.com and the Lens result id is dropped.
UA='Mozilla/5.0 (X11; Linux x86_64; rv:132.0) Gecko/20100101 Firefox/132.0'
SOCS='CAESEwgDEgk0ODE3Nzk3MjQaAmVuIAEaBgiA_LyaBg'

REDIR=$(curl -fsS --connect-timeout 20 --max-time 60 \
    -A "$UA" -H "Cookie: SOCS=${SOCS}" \
    -o /dev/null -w '%{redirect_url}' \
    -F "encoded_image=@${FILE};type=${MIME}" \
    "https://lens.google.com/v3/upload?hl=en&re=df&stcs=$(date +%s)000&vpw=1920&vph=1080&ep=subb" \
    2>/dev/null) || exit 3

case "$REDIR" in
    *vsrid=*) ;;
    *) exit 3 ;;
esac

# The redirect carries the image itself plus throwaway session ids; vsrid alone
# is the durable handle, udm=48 is the Lens "Visual matches" view.
REST="${REDIR#*vsrid=}"
VSRID="${REST%%&*}"

URL="https://www.google.com/search?vsrid=${VSRID}&udm=48&hl=en"

printf '%s\n' "$URL"
xdg-open "$URL" >/dev/null 2>&1 &
