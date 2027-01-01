# The package as installed; virtual-virtman's view of a VM's monitor; real programs, maximized, for the place of the button
from common import *
print(subprocess.run("gsettings get org.gnome.shell enabled-extensions; XDG_CURRENT_DESKTOP=ubuntu:GNOME depth-gadget --first-time; echo $?; gsettings get org.gnome.shell enabled-extensions; ls ~/.config/depth-gadget", shell=True, capture_output=True, text=True).stdout)
time.sleep(1); print(report()[:30])
parts = []
bus.signal_subscribe(None, "org.virtmenu.Windows", "Parts", None, None, 0, lambda *a: parts.append(json.loads(a[5].unpack()[1])))
def vv(m, v=None): return bus.call_sync("org.gnome.Shell", "/org/virtmenu/Windows", "org.virtmenu.Windows", m, v, None, 0, 3000, None).unpack()
def pump(s):
    l = GLib.MainLoop(); GLib.timeout_add(int(s*1000), l.quit); l.run()
for n in "PQ": win(n, 200, 150, 700, 400, "red"); time.sleep(.6)
js("for (const t of 'PQ') W(t).move_to_monitor(1); 1"); time.sleep(.5)
print("Lend", vv("Lend", GLib.Variant("(sb)", ("Meta-1", True)))); pump(1.5); print("the VM's monitor shows", parts[-1] if parts else None)
move(1700, 500); move(3300, 800); move(3840-260, 10)
for r in range(4): m = js("order(1)"); press(); check("VM's monitor", js("order(1)"), m[1:] + m[0])
vv("Return", GLib.Variant("(s)", ("Meta-1",)))
# virtual-virtman keeps the window in front for some seconds while monitors change. A window that was sent back has to stay there
win("R", 200, 150, 700, 400, "red"); time.sleep(.6); win("S", 200, 150, 700, 400, "red"); time.sleep(.6)
print("Hold", vv("Hold", GLib.Variant("(as)", (["Meta-0", "Meta-1"],)))); vv("Release"); time.sleep(.3)
move(3300, 800); move(1000, 500); move(1917, 3); press(); time.sleep(1); check("sent back while monitors change", js("order(0)+keys()"), "RSR")
for p in ps: p.kill()
import os
os.environ["GDK_BACKEND"] = "wayland"
real = [subprocess.Popen(c) for c in (["nautilus", "--new-window"], ["gnome-text-editor"], ["ptyxis"])]; time.sleep(7)
js("global.get_window_actors().map(a=>a.meta_window).filter(w=>!w.is_skip_taskbar()).forEach(w=>{w.move_to_monitor(1); w.maximize()}); 1"); time.sleep(1.5)
for i in range(3): shot(f"real{i}"); move(3300,800); move(3840-260, 10); press(); move(3300, 800); time.sleep(.3)
