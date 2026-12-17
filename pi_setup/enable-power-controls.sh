#!/bin/sh
# Run on the Pi with sudo as the account that runs Star Pointer.
set -eu
account=${1:-${SUDO_USER:-}}
case "$account" in
    ''|root|*[!a-zA-Z0-9_-]*) echo 'Supply the Star Pointer service account.' >&2; exit 2 ;;
esac
id "$account" >/dev/null
test "$(id -u)" -eq 0
rule=/etc/polkit-1/rules.d/49-star-pointer-power.rules
umask 022
temporary=$(mktemp "${rule}.XXXXXX")
trap 'rm -f -- "$temporary"' EXIT
cat > "$temporary" <<EOF
polkit.addRule(function(action, subject) {
    if (subject.user === "$account" &&
        (action.id === "org.freedesktop.login1.power-off" ||
         action.id === "org.freedesktop.login1.power-off-multiple-sessions" ||
         action.id === "org.freedesktop.login1.reboot" ||
         action.id === "org.freedesktop.login1.reboot-multiple-sessions")) {
        return polkit.Result.YES;
    }
});
EOF
chmod 0644 "$temporary"
mv -f -- "$temporary" "$rule"
echo "Enabled Pi reboot and shutdown for $account."
