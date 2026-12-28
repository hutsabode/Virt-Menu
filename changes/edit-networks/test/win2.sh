libvirtd -d; virtlogd -d; export HOME=/run/home; mkdir -p $HOME; sleep 1; virsh -q net-start default 2>/dev/null
virsh -q net-define /root/t/as.xml; virsh -q net-start allshot; rm -f /tmp/.X7-lock /tmp/.X11-unix/X7
virsh -q net-define /root/t/as.xml; virsh -q net-start allshot
Xvfb :7 -screen 0 1250x820x24 >/dev/null 2>&1 & export DISPLAY=:7 NO_AT_BRIDGE=1; for i in $(seq 20); do [ -S /tmp/.X11-unix/X7 ] && break; sleep .3; done
timeout 95 dbus-run-session /usr/bin/python3.12 -I "$1" 2>&1 | grep -vE "Warning|WARNING|^$"
