from common import *
move(900,500)
def vv(m, v=None): return bus.call_sync('org.gnome.Shell', '/org/virtmenu/Windows', 'org.virtmenu.Windows', m, v, None, 0, 3000, None).unpack()
# virtual-virtman keeps the window in front for some seconds while monitors change. A window that was sent back has to stay there
win("R", 200, 150, 700, 400, "red"); time.sleep(.6); win("S", 200, 150, 700, 400, "red"); time.sleep(.6)
js("for (const t of 'RS') W(t).move_to_monitor(0); 1"); time.sleep(.5); print('Hold', vv("Hold", GLib.Variant("(as)", (["Meta-0", "Meta-1"],)))); vv("Release"); time.sleep(.3)
move(3300, 800); move(1000, 500); move(1917, 3); press(); time.sleep(1); check("sent back while monitors change", js("order(0)+keys()"), "RSR")
print(vv('Kept'), report()[-400:])
for p in ps: p.kill()
