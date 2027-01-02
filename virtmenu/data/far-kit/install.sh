#!/bin/sh
# Connects this computer to the virtual-virtman that made this folder, so that its programs can be shown here as windows. No MeshCentral is needed.
#   sh install.sh             as root, on the computer that shall show the windows
#   sh install.sh replace     takes it over from another virtual-virtman
#   sh install.sh off         takes the helper away again. After the installation, "virtual-virtman-helper off" does the same, without this folder
# It is the same command in every system, and what differs is done below. What the helper says at the end goes to the file answer-NAME in this folder. virtual-virtman must read it, because it
# lets nobody in whose certificate it doesn't know. The file holds no secret: the helper's key stays on this computer.
PATH=/usr/local/sbin:/sbin:/bin:/usr/sbin:/usr/bin:/usr/pkg/sbin:/usr/pkg/bin; export PATH
here=$(cd "$(dirname "$0")" && pwd); kept=/usr/local/sbin/virtual-virtman-helper; exe=/usr/local/sbin/virtmenu-helper; system=$(uname -s)
fail() { echo "PROBLEM $*"; exit 1; }
[ "$(id -u)" = 0 ] || fail "Run this as root."

if [ "$1" = off ]; then
  if [ "$system" = NetBSD ]; then
    [ -f "$here/netbsd.sh" ] && n="$here/netbsd.sh" || n=$kept-netbsd
    sh "$n" off
  elif [ -x $exe ]; then
    a=$(mktemp); $exe far off "$a"; cat "$a"
    # A helper that stays, because it is a VM's own one, notices only at its start that this line is gone
    grep -q 'DONE removed' "$a" || systemctl restart virtmenu-helper.service
    rm -f "$a"
  fi
  rm -f $kept $kept-netbsd
  exit 0
fi

[ -s "$here/settings" ] && [ -s "$here/virtmenu-helper" ] || fail "This folder is not complete. Save it again in virtual-virtman."
case $(uname -m) in x86_64|amd64) ;; *) fail "The helper is made for Intel and AMD processors, and this one is $(uname -m).";; esac
# Work on a copy: the folder can be on a stick or a CD, where no program may start and nothing can be written
work=$(mktemp -d /var/tmp/virtual-virtman.XXXXXX) || fail "There is no room in /var/tmp."
trap 'rm -rf "$work"' EXIT
cp "$here/settings" "$here/virtmenu-helper" "$here/netbsd.sh" "$here/install.sh" "$work/" && chmod 700 "$work/virtmenu-helper" || fail "The files could not be copied."
[ "$1" = replace ] && { sed 's/^replace=0$/replace=1/' "$work/settings" > "$work/s" && mv "$work/s" "$work/settings"; }

case $system in
  Linux)
    # The computer that made this folder would lend itself its own monitors, and its VMs have a quicker line already
    boot=$(cat /proc/sys/kernel/random/boot_id 2>/dev/null)
    [ -n "$boot" ] && grep -qx "boot=$boot" "$here/not-these" 2>/dev/null && fail "This is the computer on which virtual-virtman runs."
    board=$(cat /sys/class/dmi/id/product_uuid 2>/dev/null | tr 'A-F' 'a-f')
    [ -n "$board" ] && grep -qx "vm=$board" "$here/not-these" 2>/dev/null && fail "This is a VM of that computer, and its programs come here already."
    (cd "$work" && ./virtmenu-helper far on settings answer) >&2
    name=$(. /etc/os-release 2>/dev/null; echo "$PRETTY_NAME");;
  NetBSD)
    sh "$work/netbsd.sh" "$work/settings" > "$work/said" 2>&1
    cat "$work/said" >&2
    grep -E '^(DONE|VERSION|CERT|TAKEN|PROBLEM)' "$work/said" > "$work/answer"
    cp "$work/netbsd.sh" $kept-netbsd; name=;;
  *) fail "There is no helper for $system yet.";;
esac
[ -s "$work/answer" ] || fail "The helper did not start here."
mkdir -p /usr/local/sbin && cp "$work/install.sh" $kept && chmod 755 $kept
{ cat "$work/answer"; echo "SYSTEM ${name:-$system $(uname -r)}"; echo "NAME $(hostname | cut -d. -f1)"; } > "$work/all"
cat "$work/all"
cp "$work/all" "$here/answer-$(hostname | cut -d. -f1)" 2>/dev/null || cp "$work/all" "/var/tmp/answer-$(hostname | cut -d. -f1)"
grep -q '^DONE' "$work/answer"
