export HOME=/run/home$2; mkdir -p $HOME; n=$2; rm -f /tmp/.X$n-lock
Xvfb :$n -screen 0 1500x1000x24 >/dev/null 2>&1 & x=$!; export DISPLAY=:$n NO_AT_BRIDGE=1; sleep 1
timeout 110 dbus-run-session /usr/bin/python3.12 -I "$1" 2>&1 | grep -vE "Warning|WARNING|^$"; kill $x
