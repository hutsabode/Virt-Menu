#!/bin/sh
# For Linux VMs with systemd, such as Ubuntu 26.04. Run it from the disc: sudo sh install.sh
# It installs the same parts as virtmenu-helper.exe does in Windows: Virt Menu's helper, the guest agent and SPICE's agent.
# The VirtIO drivers are part of Linux. To choose, name the parts: sudo sh install.sh helper agent spice
set -e
want=${*:-helper agent spice}
for part in $want; do
    case $part in helper|agent|spice) ;; *)
        echo "Unknown part: $part. Use: sudo sh install.sh [helper] [agent] [spice]"
        exit 2;;
    esac
done
if [ "$(id -u)" != 0 ]; then
    echo "Run this with sudo: sudo sh install.sh"
    exit 1
fi
failed=

# The agents come from the VM's own system, not from this disc, so that they fit it and are updated with it. This needs the internet.
# All of these systems use the same two names for them.
packages=
for part in $want; do
    case $part in
        agent) packages="$packages qemu-guest-agent";;
        spice) packages="$packages spice-vdagent";;
    esac
done
if [ -n "$packages" ]; then
    echo "Installing$packages"
    # $packages is several words on purpose
    # shellcheck disable=SC2086
    if command -v apt-get >/dev/null; then
        # An old list of packages is no reason to stop: the installation says itself what it can't find
        apt-get update || true
        DEBIAN_FRONTEND=noninteractive apt-get install -y $packages || failed="$failed$packages"
    elif command -v dnf >/dev/null; then
        dnf install -y $packages || failed="$failed$packages"
    elif command -v zypper >/dev/null; then
        zypper --non-interactive install $packages || failed="$failed$packages"
    elif command -v pacman >/dev/null; then
        pacman -S --needed --noconfirm $packages || failed="$failed$packages"
    else
        echo "This system's package manager is not known here. Install these yourself:$packages"
        failed="$failed$packages"
    fi
    # It starts by itself at the next start of the VM. This is for now, and fails when the VM has no channel for the agent.
    case $packages in *qemu-guest-agent*) systemctl start qemu-guest-agent 2>/dev/null || true;; esac
fi

# The helper goes last, so that a problem with it can't keep the agents out.
case " $want " in *" helper "*)
    case $(uname -m) in
        x86_64)
            new=$(mktemp -d)
            trap 'rm -rf "$new"' EXIT
            cp "$(dirname "$0")/virtmenu-helper-linux" "$new/virtmenu-helper"
            chmod 755 "$new/virtmenu-helper"
            "$new/virtmenu-helper" install || failed="$failed helper";;
        *)
            echo "The finished helper is for Intel and AMD processors. source/BUILD.md on this disc says how to compile it here."
            failed="$failed helper";;
    esac;;
esac
if [ -n "$failed" ]; then
    echo "Not installed:$failed. The reason is above."
    exit 1
fi
