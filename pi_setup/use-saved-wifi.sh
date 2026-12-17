#!/bin/sh
set -eu
export LC_ALL=C

if [ "$(id -u)" != 0 ]; then
    echo 'Run this once with sudo on the Pi.' >&2
    exit 1
fi

if systemctl cat star-pointer-hotspot.timer >/dev/null 2>&1; then
    systemctl disable --now star-pointer-hotspot.timer
fi
if systemctl cat star-pointer-hotspot.service >/dev/null 2>&1; then
    systemctl stop star-pointer-hotspot.service
fi

if nmcli connection show id StarPointer >/dev/null 2>&1; then
    nmcli connection modify StarPointer connection.autoconnect no
    if [ "$(nmcli -g GENERAL.CONNECTION device show wlan0)" = StarPointer ]; then
        echo 'Leaving StarPointer. NetworkManager will reconnect to available saved Wi-Fi.'
        nmcli connection down id StarPointer
    fi
fi

echo 'Pi hotspot fallback disabled. Available saved Wi-Fi networks will connect automatically.'
