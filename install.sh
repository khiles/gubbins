#!/bin/sh
# Installs Gubbins on a UniFi Cloud Gateway Fiber. Run on the gateway as root.
set -eu

REPO="${GUBBINS_REPO:-https://raw.githubusercontent.com/khiles/gubbins/main}"
DIR=/data/lcdpet
UNIT=/etc/systemd/system/gubbins.service

die() { echo "gubbins: $*" >&2; exit 1; }

main() {
    [ "$(id -u)" = 0 ] || die "run me as root"
    command -v python3 >/dev/null || die "python3 not found"
    size=$(cat /sys/class/graphics/fb0/virtual_size 2>/dev/null || true)
    [ "$size" = "160,80" ] || die "no 160x80 screen found, so this isn't a supported device"

    mkdir -p "$DIR"
    curl -fsSL "$REPO/lcdpet.py" -o "$DIR/new.py"
    curl -fsSL "$REPO/gubbins.service" -o "$DIR/new.service"
    python3 -c 'import sys; compile(open(sys.argv[1]).read(), sys.argv[1], "exec")' "$DIR/new.py"
    mkdir -p "$DIR/skins"
    for skin in cat frog robot; do
        curl -fsSL "$REPO/skins/$skin.json" -o "$DIR/skins/$skin.json"
    done
    mv "$DIR/new.py" "$DIR/lcdpet.py"
    mv "$DIR/new.service" "$UNIT"
    systemctl daemon-reload
    systemctl enable gubbins
    systemctl restart --no-block gubbins
    echo "Done. Gubbins appears in about a minute."
}

main
