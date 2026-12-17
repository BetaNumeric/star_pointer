#!/bin/sh
set -eu
export LC_ALL=C

# Only take over a disconnected interface. An active station or access point
# stays up, including a phone that is already using the fallback hotspot.
state=$(nmcli -g GENERAL.STATE device show wlan0)
case "$state" in
    '30 '*|'120 '*) nmcli --wait 20 connection up StarPointer ifname wlan0 ;;
esac
