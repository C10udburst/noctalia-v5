#!/usr/bin/env bash
# capture.sh <action> <image_file_or_geometry>
#
# Pixel processing actions:
#   palette <file|geometry>  — extract up to 8 dominant hex colours
#                              stdout: one "#RRGGBB" per line
#   qr      <file|geometry>  — decode any QR / barcode found
#                              stdout: decoded text
#   annotate-window          — capture clicked Hyprland window
#                              output: /tmp/screen-toolkit-annotate.png
#
# Exit codes:
#   1 — missing dependency (dep name written to stdout)
#   2 — missing / invalid arguments
#   3 — processing failed
#
# Used by: service.luau

set -euo pipefail

ACTION="${1:-}"
ARG="${2:-}"

_require() {
    command -v "$1" >/dev/null 2>&1 \
        || { echo "$1"; exit 1; }
}

resolve_file() {
    local target="$1"
    local default_tmp="$2"
    if [ -f "$target" ]; then
        printf '%s\n' "$target"
    elif [ -n "$target" ]; then
        _require grim
        sleep 0.1
        grim -g "$target" "$default_tmp" 2>/dev/null || exit 3
        printf '%s\n' "$default_tmp"
    else
        echo "ERROR: missing <image_file|geometry>" >&2
        exit 2
    fi
}

case "$ACTION" in

  palette)
    _require magick
    FILE=$(resolve_file "$ARG" "/tmp/screen-toolkit-palette-$$.png")
    magick "$FILE" -alpha off +dither -colors 8 -unique-colors txt:- 2>/dev/null \
        | grep -v '^#' \
        | grep -oP '#[0-9a-fA-F]{6}' \
        | head -8 || exit 3
    ;;

  qr)
    _require zbarimg
    FILE=$(resolve_file "$ARG" "/tmp/screen-toolkit-qr-$$.png")
    zbarimg -q --raw "$FILE" 2>/dev/null || exit 3
    ;;

  annotate-window)
    _require slurp
    _require hyprctl
    _require jq
    _require grim
    PT=$(slurp -p 2>/dev/null) || exit 10
    X=$(printf '%s' "$PT" | awk -F'[, ]+' '{print int($1)}')
    Y=$(printf '%s' "$PT" | awk -F'[, ]+' '{print int($2)}')
    WIN=$(hyprctl clients -j 2>/dev/null | jq -c --argjson x "$X" --argjson y "$Y" '
        [ .[] | select(.mapped == true and (.hidden != true))
          | { at: (.at // [0, 0]), size: (.size // [0, 0]) }
          | select(.at[0] <= $x and (.at[0] + .size[0]) >= $x
               and .at[1] <= $y and (.at[1] + .size[1]) >= $y) ]
        | sort_by(.size[0] * .size[1]) | first' 2>/dev/null)
    [ -n "$WIN" ] && [ "$WIN" != "null" ] || exit 2
    GEOM=$(printf '%s' "$WIN" | jq -r '"\(.at[0]),\(.at[1]) \(.size[0])x\(.size[1])"' 2>/dev/null)
    [ -n "$GEOM" ] || exit 2
    sleep 0.1
    grim -g "$GEOM" /tmp/screen-toolkit-annotate.png 2>/dev/null || exit 3
    printf '%s\n' "$GEOM"
    ;;

  *)
    echo "ERROR: unknown action '${ACTION}'. Expected: palette | qr | annotate-window" >&2
    exit 2
    ;;

esac
