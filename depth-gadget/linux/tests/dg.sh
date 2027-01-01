#!/bin/bash
# dg.sh "EXTENSIONS" SCRIPT: a fresh simulated GNOME with these extensions, then the script in it
R=~/sim/root; EXT=$1; shift
mountpoint -q $R/proc || { mount -t proc proc $R/proc; mount --bind /dev $R/dev; mount -t tmpfs tmpfs $R/dev/shm 2>/dev/null; }
grep -q ^u: $R/etc/passwd || chroot $R useradd -m -u 1000 u
E=$R/usr/share/gnome-shell/extensions; rm -rf $E/depth-gadget@hutsabode $E/programs@virtual-virtman; mkdir -p $R/opt/sim $R/run/user/1000 $R/home/u/Desktop
cp -r ~/dg/linux/extension $E/depth-gadget@hutsabode; chroot $R glib-compile-schemas /usr/share/gnome-shell/extensions/depth-gadget@hutsabode/schemas
[ -n "$DEB" ] && { rm -rf $E/depth-gadget@hutsabode; cp ~/dg/dist/*.deb $R/tmp/; chroot $R sh -c "dpkg -i --force-depends /tmp/depth-gadget*.deb"; }
cp -r ~/vvsrc/virtmenu/data/gnome-extension $E/programs@virtual-virtman; cp ~/sim/*.py ~/sim/dgsess.sh $R/opt/sim/
rm -rf $R/run/user/1000/* $R/run/user/1000/.mutter* $R/tmp/.X* $R/home/u/.config/dconf; mkdir -p $R/tmp/.X11-unix; chmod 1777 $R/tmp $R/tmp/.X11-unix
chown -R 1000:1000 $R/run/user/1000 $R/home/u; chmod 700 $R/run/user/1000
mkdir -p $R/run/dbus; rm -f $R/run/dbus/*; chroot $R dbus-daemon --system --fork --print-pid > /tmp/sysbus.pid
setsid chroot --userspec=1000:1000 $R env -i EXT="$EXT" PRE="$PRE" PATH=/usr/bin:/bin USER=u LANG=C.UTF-8 bash /opt/sim/dgsess.sh >/tmp/sess.log 2>&1 & S=$!
sleep 9
chroot --userspec=1000:1000 $R env -i PATH=/usr/bin:/bin HOME=/home/u USER=u LANG=C.UTF-8 XDG_RUNTIME_DIR=/run/user/1000 XDG_CURRENT_DESKTOP=ubuntu:GNOME LIBGL_ALWAYS_SOFTWARE=1 DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus WAYLAND_DISPLAY=wayland-0 NO_AT_BRIDGE=1 DISPLAY=:0 GDK_BACKEND=${GB:-x11} XAUTHORITY=$(cd $R; ls run/user/1000/.mutter-Xwaylandauth.* 2>/dev/null | head -1 | sed 's,^,/,') timeout 100 python3 /opt/sim/"$@" 2>&1
grep -iE "JS ERROR|depth-gadget|extension.js|CRITICAL" $R/tmp/shell.log | sort | uniq -c | head -${LOGS:-12}
kill -- -$S; kill $(cat /tmp/sysbus.pid)
