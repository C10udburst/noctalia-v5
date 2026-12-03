#!/usr/bin/env bash
# lens-upload.sh — Google Lens reverse search, no third-party uploader.
#
# Args:
#   Format 1: $1=image_file
#   Format 2: $1=gx $2=gy $3=gw $4=gh   (grim region capture)
#
# Writes a throwaway page holding the image and lets the *browser* POST it to
# Lens' own upload endpoint (the one Chromium's new-tab Lens button uses),
# which redirects straight to the results. The upload has to happen inside the
# browser: an id fetched by curl belongs to curl's session, and opening it in
# another session just gets "this visual search has expired".
#
# No login, no cookies handed around, no external host. Prints the page path.
#
# Exit 1 — missing dependency (dep name written to stdout)
# Exit 2 — bad arguments or file not found
# Exit 3 — could not write the upload page
# Used by: service.luau

set -euo pipefail

_require() {
    command -v "$1" >/dev/null 2>&1 \
        || { echo "$1"; exit 1; }
}

_require base64
_require xdg-open

PAGE_DIR="${XDG_RUNTIME_DIR:-/tmp}"
[ -d "$PAGE_DIR" ] && [ -w "$PAGE_DIR" ] || PAGE_DIR=/tmp
# Leftovers from earlier runs hold base64 screenshots; the browser has already
# read them by the time this script runs again, so drop them all.
rm -f "$PAGE_DIR"/screen-toolkit-lens-*.html 2>/dev/null || true

CLEAN_FILE=""
CLEAN_PAGE=""
cleanup() {
    if [ -n "$CLEAN_FILE" ]; then
        rm -f "$CLEAN_FILE"
    fi
    if [ -n "$CLEAN_PAGE" ]; then
        rm -f "$CLEAN_PAGE"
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

case "${FILE,,}" in
    *.jpg | *.jpeg) MIME='image/jpeg' NAME='capture.jpg' ;;
    *.webp) MIME='image/webp' NAME='capture.webp' ;;
    *.gif) MIME='image/gif' NAME='capture.gif' ;;
    *) MIME='image/png' NAME='capture.png' ;;
esac

B64=$(base64 -w0 "$FILE" 2>/dev/null || base64 "$FILE" | tr -d '\n')
[ -n "$B64" ] || exit 3

# Chrome's own params: entrypoint cntpubb, rendering env df, surface 4.
PAGE=$(mktemp "$PAGE_DIR/screen-toolkit-lens-XXXXXX.html") || exit 3
CLEAN_PAGE="$PAGE"
cat >"$PAGE" <<EOF
<!DOCTYPE html><html><head><meta charset="utf-8"><title>Google Lens</title></head>
<body style="margin:0">
<form id="f" method="POST" enctype="multipart/form-data" action="https://lens.google.com/v3/upload?ep=cntpubb&amp;hl=en&amp;st=$(date +%s)000&amp;re=df&amp;s=4"></form>
<script>
var b=atob("$B64"),a=new Uint8Array(b.length);
for(var i=0;i<b.length;i++)a[i]=b.charCodeAt(i);
var d=new DataTransfer();d.items.add(new File([a],"$NAME",{type:"$MIME"}));
var inp=document.createElement("input");inp.type="file";inp.name="encoded_image";inp.files=d.files;
document.getElementById("f").appendChild(inp);document.getElementById("f").submit();
</script></body></html>
EOF
chmod 600 "$PAGE"

# The page has to outlive this script so the browser can read it; the next run
# sweeps whatever is left over.
CLEAN_PAGE=""
printf 'file://%s\n' "$PAGE"
xdg-open "file://$PAGE" >/dev/null 2>&1 &
