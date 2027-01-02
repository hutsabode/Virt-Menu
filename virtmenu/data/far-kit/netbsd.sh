#!/bin/sh
# Gets virtual-virtman's Linux helper to run in NetBSD, so that programs of the other computer can be shown here as windows.
# Run as root, with the helper and its settings (what far.settings_for() makes) in the same folder:
#   sh netbsd-helper.sh [settings]
# The last lines are the helper's own answer, VERSION, CERT and DONE. virtual-virtman must know the CERT, or it sends this computer away.
#   sh netbsd-helper.sh off          takes the helper away again. The Linux packages stay, other programs may use them
PATH=/sbin:/bin:/usr/sbin:/usr/bin:/usr/pkg/sbin:/usr/pkg/bin; export PATH
L=/emul/linux; EXE=/usr/local/sbin/virtmenu-helper; here=$(cd "$(dirname "$0")" && pwd)
fail() { echo "PROBLEM $*"; exit 1; }
[ "$(id -u)" = 0 ] || fail "Run this as root."
if [ "$1" = off ]; then
  [ -x /etc/rc.d/vvhelper ] && service vvhelper onestop
  sed -i '/^vvhelper=/d' /etc/rc.conf
  [ -x $EXE ] && $EXE far off /tmp/vvhelper.answer && cat /tmp/vvhelper.answer
  rm -f /etc/rc.d/vvhelper $EXE /tmp/vvhelper.answer $L/run/systemd/seats/seat0
  exit 0
fi
settings=${1:-$here/settings}; [ -s "$settings" ] || fail "The settings file is missing."
[ -s "$here/virtmenu-helper" ] || fail "virtmenu-helper is not in $here."
USERNAME=$(sed -n 's/^default_user *//p' /usr/pkg/etc/slim.conf 2>/dev/null); [ -n "$USERNAME" ] || fail "No desktop user was found in slim.conf."

# NetBSD runs Linux programs itself. It needs the part of its kernel for that, and the Linux libraries: the C library and those of X
grep -qx compat_linux /etc/modules.conf 2>/dev/null || echo compat_linux >> /etc/modules.conf
modstat | grep -q '^compat_linux ' || modload compat_linux || fail "NetBSD's Linux layer could not be loaded."
# The whole name comes from pkgin's list, because pkgin wants it exact and NetBSD renews the packages (15.5, 15.5nb2). There are older ones of the same name for other programs, so 15 it is.
command -v pkgin >/dev/null || fail "pkgin is missing. Install it with: pkg_add pkgin"
for p in suse_base suse_x11; do
  pkg_info -e "$p>=15" >/dev/null && continue
  [ -n "$fresh" ] || { pkgin -y update || fail "The list of NetBSD's packages could not be fetched. Is the network up?"; fresh=1; }
  full=$(pkgin avail | sed -n "s/^\($p-15[^ ]*\) .*/\1/p" | tail -1)
  [ -n "$full" ] && pkgin -y install "$full" || fail "$p could not be fetched."
done

# A Linux program finds what is under /emul/linux first. These few files answer what the helper asks a Linux system for:
# who has accounts, who sits at the screen (systemd writes that in Linux), and which programs run (Linux' form of /proc).
mkdir -p $L/etc $L/run/systemd/seats $L/run/user $L/proc /usr/local/sbin
grep -E "^(root|$USERNAME):" /etc/passwd > $L/etc/passwd; cp /etc/group $L/etc/group
printf 'passwd: files\ngroup: files\nhosts: files dns\n' > $L/etc/nsswitch.conf
echo "ACTIVE_UID=$(id -u "$USERNAME")" > $L/run/systemd/seats/seat0
grep -q "$L/proc" /etc/fstab || echo "procfs $L/proc procfs rw,linux" >> /etc/fstab
mount | grep -q " $L/proc " || mount $L/proc || fail "Linux' form of /proc could not be mounted."

# It starts with NetBSD and, like under systemd, again when it ends
cat > /etc/rc.d/vvhelper <<'END'
#!/bin/sh
# PROVIDE: vvhelper
# REQUIRE: NETWORKING mountall modules
# BEFORE: LOGIN
$_rc_subr_loaded . /etc/rc.subr
name=vvhelper; rcvar=$name; log=/var/log/vvhelper.log; pid=/var/run/vvhelper.pid
start_cmd=helper_start; stop_cmd=helper_stop
helper_start() {
  echo "Starting vvhelper."
  ( trap 'kill $child 2>/dev/null; exit 0' TERM
    while :; do /usr/local/sbin/virtmenu-helper run >> $log 2>&1 & child=$!; wait $child; sleep 2; done ) > /dev/null 2>&1 < /dev/null &
  echo $! > $pid
}
helper_stop() { echo "Stopping vvhelper."; [ -s $pid ] && kill "$(cat $pid)" 2>/dev/null; rm -f $pid; sleep 1; pkill -f '^/usr/local/sbin/virtmenu-helper run'; :; }
load_rc_config $name; run_rc_command "$1"
END
chmod 555 /etc/rc.d/vvhelper
grep -q '^vvhelper=' /etc/rc.conf || echo 'vvhelper=YES' >> /etc/rc.conf
service vvhelper onestop >/dev/null 2>&1
chmod 755 "$here/virtmenu-helper"
"$here/virtmenu-helper" far on "$settings" /tmp/vvhelper.answer
sync; sync; sleep 2          # NetBSD writes contents up to half a minute later, and a VM that is forced off before that would lose the helper's key and its start
service vvhelper start; cat /tmp/vvhelper.answer; grep -q '^DONE' /tmp/vvhelper.answer
