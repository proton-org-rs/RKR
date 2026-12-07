#!/usr/bin/env bash
set -u
project="$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)" || exit 1
mode="$1"
shift
python="$project/.venv/bin/python"
if [ ! -x "$python" ]; then
    msg='Project .venv is missing. Follow the Linux setup in README.md.'
    printf '%s\n' "$msg" >&2
    if command -v zenity >/dev/null 2>&1; then
        zenity --error --title='RKR Keyboard' --text="$msg"
    fi
    exit 1
fi
exec "$python" "$project/keyboard_control.py" --mode "$mode" "$@"
