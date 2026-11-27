#!/bin/sh
# Send a message to Gubbins from Home Assistant.
# Usage: sh /config/gubbins.sh GATEWAY_ADDRESS "your message"
host="$1"
shift
printf '%s' "$*" | ssh -i /config/.ssh/gubbins \
    -o UserKnownHostsFile=/config/.ssh/known_hosts \
    -o StrictHostKeyChecking=accept-new \
    -o BatchMode=yes -o ConnectTimeout=10 \
    "root@$host"
