#!/bin/sh
# One-time Ubuntu install from an owner-reviewed, trusted release.
# Never replace a different collector or modify shared Netdata settings.
set -eu
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH
fail() { echo "$1" >&2; exit 1; }
[ "$(id -u)" = 0 ] || fail 'Run as root.'
[ "$#" = 1 ] || fail 'Usage: install.sh APP_USER'
case "$1" in ''|-*|*[!a-zA-Z0-9_-]*) fail 'Invalid user.';; esac
uid=$(id -u "$1")
[ "$uid" -ne 0 ] || fail 'Select an unprivileged application user.'
gid=$(getent group netdata | cut -d: -f3)
[ -n "$gid" ] || fail 'Missing netdata group.'
cd -P -- "$(dirname -- "$0")"
dir=/var/lib/dot-relay-monitor
plugin=/usr/libexec/netdata/python.d
for path in /var/lib /usr/libexec /usr/libexec/netdata "$plugin" /etc/netdata /etc/netdata/python.d /etc/netdata/health.d; do
    [ -d "$path" ] && [ ! -L "$path" ] || fail 'Missing or unsafe Netdata installation directory.'
done
[ ! -L "$dir" ] || fail 'Unsafe export path.'
if [ -e "$dir" ]; then
    [ -d "$dir" ] && [ "$(stat -c %u:%g:%a "$dir")" = "$uid:$gid:2750" ] || fail 'Check existing export directory.'
fi
set -- "$plugin/dotrelay.chart.py" /etc/netdata/python.d/dotrelay.conf /etc/netdata/health.d/dotrelay_local.conf
for dest do
    src=${dest##*/}
    [ -f "$src" ] && [ ! -L "$src" ] && [ ! -L "$dest" ] || fail 'Unsafe installation path.'
    if [ -e "$dest" ]; then
        [ -f "$dest" ] && [ "$(stat -c %u:%g:%a:%h "$dest")" = 0:0:644:1 ] || fail 'Unsafe existing target.'
        cmp -s "$src" "$dest" || fail 'Existing file differs. Review before upgrading.'
    fi
done
[ -d "$dir" ] || install -d -o "$uid" -g "$gid" -m 2750 "$dir"
for dest do
    [ -e "$dest" ] || install -o root -g root -m 0644 "${dest##*/}" "$dest"
done
echo 'Dot Relay collector files installed. No service restarted.'
