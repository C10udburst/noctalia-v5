#!/usr/bin/env bash
# color-picker.sh <output-png>
# Picks a color from screen, outputs "R G B" with a newline to stdout.
# Uses hyprpicker (preferred) or falls back to slurp+grim+magick.
# Exit 0 — success or cancelled by user
# Exit 1 — missing dependency (dep name written to stdout) or capture error

set -euo pipefail

FILE="${1:-}"
[ -z "$FILE" ] && exit 1

_require() {
    command -v "$1" >/dev/null 2>&1 \
        || { echo "$1"; exit 1; }
}

# ── hyprpicker ────────────────────────────────────────────────────────────────
if command -v hyprpicker >/dev/null 2>&1; then
    _require magick
    HEX=""
    if hyprpicker --help 2>&1 | grep -q '\-\-radius'; then
        HEX=$(hyprpicker --no-fancy --format=hex --radius=65 2>/dev/null) || HEX=""
    else
        HEX=$(hyprpicker --no-fancy --format=hex 2>/dev/null) || HEX=""
    fi
    HEX="${HEX#\#}"
    if [ ${#HEX} -eq 6 ]; then
        R=$((16#${HEX:0:2}))
        G=$((16#${HEX:2:2}))
        B=$((16#${HEX:4:2}))
        mkdir -p "$(dirname "$FILE")"
        magick -size 64x64 "xc:rgb($R,$G,$B)" "$FILE" 2>/dev/null
        printf '%d %d %d\n' "$R" "$G" "$B"
        exit 0
    fi
fi

# ── fallback: slurp + grim + magick ──────────────────────────────────────────
for dep in slurp grim magick; do
    _require "$dep"
done

PT=$(slurp -p 2>/dev/null) || exit 0
[ -n "$PT" ] || exit 0

X=$(printf '%s' "$PT" | awk -F'[, ]+' '{print int($1)}')
Y=$(printf '%s' "$PT" | awk -F'[, ]+' '{print int($2)}')

sleep 0.05
RGB=$(grim -g "${X},${Y} 1x1" -t ppm - 2>/dev/null | magick - -format '%[fx:int(255*u.r)] %[fx:int(255*u.g)] %[fx:int(255*u.b)]\n' info:- 2>/dev/null) || exit 1

read -r R G B <<< "$RGB"
if [ -n "$R" ] && [ -n "$G" ] && [ -n "$B" ]; then
    mkdir -p "$(dirname "$FILE")"
    magick -size 64x64 "xc:rgb($R,$G,$B)" "$FILE" 2>/dev/null
    printf '%d %d %d\n' "$R" "$G" "$B"
    exit 0
fi

exit 1
