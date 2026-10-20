#!/usr/bin/env bash
# shell-capture.sh <action> [dest_file]
#
# Robust, non-flaky screen captures and editor launcher.
#
# Actions:
#   region-file [dest]         — interactive region capture with slurp+grim; stdout: file path
#   fullscreen-file [dest]     — capture the screen with grim; stdout: file path
#   window-file [dest]         — capture clicked window (Hyprland / Niri); stdout: file path
#   edit <file>                — open <file> in annotation editor (Noctalia / satty / swappy / tensaku / gimp)
#   annotate-region [dest]     — region capture + open in editor; stdout: file path
#   annotate-fullscreen [dest] — fullscreen capture + open in editor; stdout: file path
#   annotate-window [dest]     — window capture + open in editor; stdout: file path
#
# Exit codes:
#   0  — ok (stdout is the file path)
#   1  — missing dependency (dep name written to stdout)
#   2  — bad / missing arguments, or no window found
#   3  — processing failed
#   10 — cancelled by the user (silent)
#   11 — capture failed
#   13 — annotation editor handoff failed
#
# Used by: service.luau

set -u

_require() {
    command -v "$1" >/dev/null 2>&1 \
        || { echo "$1"; exit 1; }
}

# Resolve the user's screenshot directory using Noctalia settings or XDG Pictures
screenshot_dir() {
    local f val
    for f in "$HOME/.local/state/noctalia/settings.toml" "$HOME/.config/noctalia/settings.toml"; do
        [ -f "$f" ] || continue
        val=$(awk '
            /^\s*\[shell\.screenshot\]/ { in_s = 1; next }
            /^\s*\[/ { in_s = 0 }
            in_s && /^\s*directory\s*=/ {
                line = $0
                sub(/^[^=]*=/, "", line)
                gsub(/^[ \t"]+|[ \t"]+$/, "", line)
                print line
                exit
            }
        ' "$f" 2>/dev/null)
        if [ -n "$val" ]; then
            case "$val" in
                "~"/*) val="$HOME/${val#\~/}" ;;
                "~") val="$HOME" ;;
            esac
            printf '%s\n' "$val"
            return 0
        fi
    done

    if command -v xdg-user-dir >/dev/null 2>&1; then
        local p
        p=$(xdg-user-dir PICTURES 2>/dev/null)
        if [ -n "$p" ]; then
            printf '%s/Screenshots\n' "$p"
            return 0
        fi
    fi

    if [ -f "$HOME/.config/user-dirs.dirs" ]; then
        local p
        p=$(grep '^XDG_PICTURES_DIR=' "$HOME/.config/user-dirs.dirs" 2>/dev/null | cut -d= -f2- | tr -d '"')
        p="${p/#\$HOME/$HOME}"
        if [ -n "$p" ]; then
            printf '%s/Screenshots\n' "$p"
            return 0
        fi
    fi

    printf '%s\n' "$HOME/Pictures/Screenshots"
}

ACTION="${1:-}"

case "$ACTION" in

    region-file)
        _require slurp
        _require grim
        _dest="${2:-/tmp/screen-toolkit-capture-$(date +%s)-$$.png}"
        mkdir -p "$(dirname "$_dest")"
        _geom=$(slurp 2>/dev/null) || exit 10
        [ -n "$_geom" ] || exit 10
        sleep 0.1
        grim -g "$_geom" "$_dest" 2>/dev/null || exit 11
        printf '%s\n' "$_dest"
        ;;

    fullscreen-file)
        _require grim
        _dest="${2:-/tmp/screen-toolkit-capture-$(date +%s)-$$.png}"
        mkdir -p "$(dirname "$_dest")"
        sleep 0.1
        grim "$_dest" 2>/dev/null || exit 11
        printf '%s\n' "$_dest"
        ;;

    window-file)
        _dest="${2:-/tmp/screen-toolkit-window-$(date +%s)-$$.png}"
        mkdir -p "$(dirname "$_dest")"
        if command -v driftwm >/dev/null 2>&1; then
            if driftwm msg screenshot window -o "$_dest" >/dev/null 2>&1; then
                printf '%s\n' "$_dest"
                exit 0
            fi
        fi
        if [ -n "${NIRI_SOCKET:-}" ] && command -v niri >/dev/null 2>&1; then
            _require jq
            _require grim
            _geom=$(niri msg -j focused-window 2>/dev/null | jq -r '"\(.x),\(.y) \(.width)x\(.height)"' 2>/dev/null)
            [ -n "$_geom" ] && [ "$_geom" != "null" ] || exit 2
            grim -g "$_geom" "$_dest" 2>/dev/null || exit 11
            printf '%s\n' "$_dest"
            exit 0
        fi
        _require slurp
        _require hyprctl
        _require jq
        _require grim
        _pt=$(slurp -p 2>/dev/null) || exit 10
        _px=$(printf '%s' "$_pt" | awk -F'[, ]+' '{print int($1)}')
        _py=$(printf '%s' "$_pt" | awk -F'[, ]+' '{print int($2)}')
        _win=$(hyprctl clients -j 2>/dev/null | jq -c --argjson x "$_px" --argjson y "$_py" '
            [ .[] | select(.mapped == true and (.hidden != true))
              | { at: (.at // [0, 0]), size: (.size // [0, 0]) }
              | select(.at[0] <= $x and (.at[0] + .size[0]) >= $x
                   and .at[1] <= $y and (.at[1] + .size[1]) >= $y) ]
            | sort_by(.size[0] * .size[1]) | first' 2>/dev/null)
        [ -n "$_win" ] && [ "$_win" != "null" ] || exit 2
        _geom=$(printf '%s' "$_win" | jq -r '"\(.at[0]),\(.at[1]) \(.size[0])x\(.size[1])"' 2>/dev/null)
        [ -n "$_geom" ] || exit 2
        sleep 0.1
        grim -g "$_geom" "$_dest" 2>/dev/null || exit 11
        printf '%s\n' "$_dest"
        ;;

    edit)
        _file="${2:-}"
        [ -n "$_file" ] && [ -f "$_file" ] || exit 2
        if command -v satty >/dev/null 2>&1; then
            satty --filename "$_file" &
            printf '%s\n' "$_file"
            exit 0
        elif command -v swappy >/dev/null 2>&1; then
            swappy -f "$_file" &
            printf '%s\n' "$_file"
            exit 0
        elif command -v tensaku >/dev/null 2>&1; then
            tensaku -f "$_file" &
            printf '%s\n' "$_file"
            exit 0
        elif command -v noctalia >/dev/null 2>&1; then
            if noctalia msg annotate "$_file" >/dev/null 2>&1; then
                printf '%s\n' "$_file"
                exit 0
            fi
        elif command -v gimp >/dev/null 2>&1; then
            gimp "$_file" &
            printf '%s\n' "$_file"
            exit 0
        fi
        exit 13
        ;;

    annotate-region|annotate-fullscreen|annotate-window)
        _kind="$ACTION"
        _kind="${_kind#annotate-}"
        _target="${2:-}"
        if [ -z "$_target" ]; then
            _sdir=$(screenshot_dir)
            mkdir -p "$_sdir"
            _target="$_sdir/Screenshot_$(date +%Y-%m-%d_%H-%M-%S).png"
        fi
        _nested=""
        _rc=0
        _nested=$("$0" "$_kind-file" "$_target") || _rc=$?
        if [ "$_rc" -ne 0 ]; then
            [ -n "$_nested" ] && printf '%s\n' "$_nested"
            exit "$_rc"
        fi
        exec "$0" edit "$_nested"
        ;;

    *)
        echo "ERROR: unknown action '${ACTION}'. Expected: region-file | fullscreen-file | window-file | edit | annotate-region | annotate-fullscreen | annotate-window" >&2
        exit 2
        ;;

esac
