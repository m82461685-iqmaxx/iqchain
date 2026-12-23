#!/bin/sh
# Linux and Termux installer
SRC=$(cd "$(dirname "$0")" && pwd)
case "$PREFIX" in
    *com.termux*) ROOT="$PREFIX" ;;
    *) ROOT="$HOME/.local" ;;
esac
APP="$ROOT/share/iqchain"
BIN="$ROOT/bin"
O=$(printf '\033[1;38;5;214m'); R=$(printf '\033[0m')
printf '%s+--------------------------------+\n|   IQchain  v0.01  (install)    |\n|   developed by IQmaxx (DK)     |\n+--------------------------------+%s\n' "$O" "$R"
printf 'Accept? [y/N]: '
read -r ans
case "$ans" in y|Y|yes|YES) ;; *) exit 0; esac
PY=$(command -v python3 || command -v python)
if [ -z "$PY" ]; then
    case "$PREFIX" in
        *com.termux*) pkg install -y python || exit 1; PY=$(command -v python) ;;
        *) echo "Python 3 not found. Install it first."; exit 1 ;;
    esac
fi
KEEP=""
if [ -d "$APP/app/mods/template" ]; then
    KEEP=$(mktemp -d) || exit 1
    cp -R "$APP/app/mods/template/." "$KEEP/" || exit 1
elif [ -d "$ROOT/share/iqchan/app/mods/template" ]; then
    KEEP=$(mktemp -d) || exit 1
    cp -R "$ROOT/share/iqchan/app/mods/template/." "$KEEP/" || exit 1
fi
rm -rf "$APP"
mkdir -p "$APP" "$BIN" || exit 1
cp -R "$SRC/app" "$APP/app" || exit 1
mkdir -p "$APP/app/mods/template/data_sets"
if [ -n "$KEEP" ]; then
    cp -R "$KEEP/." "$APP/app/mods/template/" && rm -rf "$KEEP"
fi
printf '#!%s\nexec "%s" "%s" "$@"\n' "$(command -v sh)" "$PY" "$APP/app/launcher.py" > "$BIN/iqchain"
chmod +x "$BIN/iqchain"
printf '%s\n' "$BIN/iqchain" > "$APP/command.txt"
if [ -d "$APP/app/mods/template" ]; then
    rm -rf "$ROOT/share/iqchan" "$BIN/iqchan"  # old misspelled install
fi
printf 'Done. Run: iqchain\nTemplate folder:\n%s\n' "$APP/app/mods/template"
case ":$PATH:" in
    *":$BIN:"*) ;;
    *) printf 'Add this line to ~/.bashrc (or ~/.zshrc):\nexport PATH="%s:$PATH"\n' "$BIN" ;;
esac
