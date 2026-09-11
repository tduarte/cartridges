# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte
#
# shellcheck shell=bash
#
# A session bus of a test script's own, and a guard that the machine's desktop
# survived it. Sourced by `smoke.sh` and `search-provider.sh`; not runnable.
#
# Both scripts need a bus that is not the developer's: the app registers
# `co.tduarte.Cartridges.Devel`, which collides with any dev build they have
# open, and the search provider has to claim its name somewhere.
#
# What makes that dangerous is activation. `dbus-run-session`'s stock
# configuration pulls in the standard session service directories, so a private
# bus can see `/usr/share/dbus-1/services` and will start a second
# `xdg-desktop-portal` the first time GTK asks one a question. The document
# portal's FUSE mount at `$XDG_RUNTIME_DIR/doc` is a single fixed path shared
# by every bus on the machine, so that second instance unmounts the real
# session's on the way out -- and then no Flatpak on the machine will start.
#
# Narrowing `XDG_DATA_DIRS` does not help: the `.service` files delegate to the
# user's `systemd` with `SystemdService=`, and it has the real bus address in
# its own environment. Only the bus configuration decides this, which is why it
# is written here rather than inherited.

# Re-run the calling script on a bus of its own, then check what it took with
# it. Returns immediately when already on that bus, so the caller carries on
# with the real work.
#
#   private_bus <config path> <servicedir, or "" for none> "$@"
private_bus() {
    local conf=$1 servicedir=$2
    shift 2

    [ -z "${CARTRIDGES_PRIVATE_BUS:-}" ] || return 0

    cat >"$conf" <<EOF
<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig>
  <type>session</type>
  <!-- Deliberately not beside the fixtures: the re-entered run wipes that
       directory, and taking the socket with it is a bus nothing can reach. -->
  <listen>unix:tmpdir=/tmp</listen>
${servicedir:+  <servicedir>$servicedir</servicedir>}
  <!-- The standard session policy. A stricter one answers the provider's own
       replies with "Rejected receive message, 0 matched rules". -->
  <policy context="default">
    <allow send_destination="*" eavesdrop="true"/>
    <allow eavesdrop="true"/>
    <allow own="*"/>
  </policy>
</busconfig>
EOF

    local mounted=0 status=0
    _portal_mounted && mounted=1

    # Not `exec`: something has to outlive the bus to check the mount, and to
    # put it back if the config above ever stops being enough.
    dbus-run-session --config-file="$conf" -- \
        env CARTRIDGES_PRIVATE_BUS=1 "$0" "$@" || status=$?

    if [ "$mounted" = 1 ] && ! _portal_mounted; then
        echo "tests: this run unmounted the desktop's document portal." >&2
        echo "tests: restarting xdg-document-portal.service -- and the bus" >&2
        echo "tests: configuration above needs looking at." >&2
        systemctl --user restart xdg-document-portal.service || true
        status=1
    fi

    exit "$status"
}

_portal_mounted() {
    grep -qs " ${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/doc fuse.portal " \
        /proc/self/mounts
}
