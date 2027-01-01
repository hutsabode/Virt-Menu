# A simulated GNOME with two monitors, Ubuntu's desktop icons and our extension
export XDG_RUNTIME_DIR=/run/user/1000 XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=ubuntu:GNOME LIBGL_ALWAYS_SOFTWARE=1 HOME=/home/u NO_AT_BRIDGE=1
export DBUS_SESSION_BUS_ADDRESS=unix:path=$XDG_RUNTIME_DIR/bus
dbus-daemon --session --fork --address=$DBUS_SESSION_BUS_ADDRESS
gsettings set org.gnome.desktop.interface enable-hot-corners false
gsettings set org.gnome.shell enabled-extensions "[$EXT]"
gsettings set org.gnome.shell welcome-dialog-last-shown-version 99
pipewire >/tmp/pw.log 2>&1 &
sleep 0.3; wireplumber >/tmp/wp.log 2>&1 &
eval "$PRE"
gnome-shell --headless --wayland --unsafe-mode --virtual-monitor 1920x1080 --virtual-monitor 1920x1080 >/tmp/shell.log 2>&1 &
sleep 5
dbus-update-activation-environment WAYLAND_DISPLAY=wayland-0 DISPLAY=:0 XDG_CURRENT_DESKTOP XDG_RUNTIME_DIR LIBGL_ALWAYS_SOFTWARE
wait
