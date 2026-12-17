#!/bin/sh
set -eu
export LC_ALL=C
cd "$(dirname "$0")"

enable_fallback=no
case "$*" in
    '') ;;
    --enable-fallback) enable_fallback=yes ;;
    *) echo 'Usage: sudo sh install-hotspot.sh [--enable-fallback]' >&2; exit 1 ;;
esac

if [ "$(id -u)" != 0 ]; then
    echo 'Run this once with sudo on the Pi.' >&2
    exit 1
fi

if [ "$(nmcli -g WIFI-PROPERTIES.AP device show wlan0)" != yes ]; then
    echo 'wlan0 does not report Wi-Fi access point support.' >&2
    exit 1
fi

if ! dpkg-query -W -f='${db:Status-Abbrev}' dnsmasq-base 2>/dev/null | grep -q '^ii'; then
    apt-get install -y dnsmasq-base
fi

profile=/etc/NetworkManager/system-connections/StarPointer.nmconnection
if [ ! -e "$profile" ]; then
    if nmcli connection show id StarPointer >/dev/null 2>&1; then
        echo 'A different NetworkManager profile already uses the name StarPointer.' >&2
        exit 1
    fi
    python3 - "$profile" <<'PY'
import os
import secrets
import sys
import uuid

profile = f'''[connection]
id=StarPointer
uuid={uuid.uuid4()}
type=wifi
interface-name=wlan0
autoconnect=false

[wifi]
mode=ap
ssid=StarPointer
band=bg

[wifi-security]
key-mgmt=wpa-psk
proto=rsn
pairwise=ccmp
group=ccmp
pmf=1
psk={secrets.token_urlsafe(15)}

[ipv4]
method=shared
address1=10.42.0.1/24

[ipv6]
method=disabled
'''
with os.fdopen(os.open(sys.argv[1], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as stream:
    stream.write(profile)
PY
fi

nmcli connection load "$profile"
# The Zero W's Broadcom driver on Trixie rejects management-frame keys when
# PMF is enabled. Apply the WPA2 compatibility settings to existing profiles too.
nmcli connection modify StarPointer \
    connection.autoconnect no \
    802-11-wireless-security.proto rsn \
    802-11-wireless-security.pairwise ccmp \
    802-11-wireless-security.group ccmp \
    802-11-wireless-security.pmf disable
install -D -m 755 activate-hotspot.sh /usr/local/libexec/star-pointer/activate-hotspot.sh
install -m 644 star-pointer-hotspot.service star-pointer-hotspot.timer /etc/systemd/system/
systemctl daemon-reload
if [ "$enable_fallback" = yes ]; then
    systemctl enable --now star-pointer-hotspot.timer
    echo 'Fallback enabled. Join StarPointer and open http://10.42.0.1:8000/'
    echo 'Read the Wi-Fi password with sudo nmcli --show-secrets -g 802-11-wireless-security.psk connection show StarPointer'
else
    sh ./use-saved-wifi.sh
    echo 'To enable hotspot fallback later: sudo sh pi_setup/install-hotspot.sh --enable-fallback'
fi
