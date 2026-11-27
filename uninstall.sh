#!/bin/sh
# Removes Gubbins and hands the screen back to the stock UI. Run on the gateway as root.
set -eu

main() {
    systemctl disable --now gubbins || true
    rm -f /etc/systemd/system/gubbins.service
    systemctl daemon-reload
    pkill -CONT -x udr-ui 2>/dev/null || true
    rm -rf /data/lcdpet
    if [ -f /root/.ssh/authorized_keys ]; then
        sed -i '/ gubbins-messages$/d' /root/.ssh/authorized_keys
    fi
    echo "Gubbins has left the building."
}

main
