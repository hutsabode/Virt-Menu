# Dash to Panel at the bottom with GNOME's bar kept, as on Hollis's computer. Then a dialog, 50 windows, and virtual-virtman's list of parts for a VM's monitor
from common import *
js("""(()=>{for (let i=0;i<50;i++) imports.gi.GLib.spawn_command_line_async(`/usr/bin/true`); return 1})()""")
code = '''
import gi; gi.require_version("Gtk","3.0")
from gi.repository import Gtk
for i in range(50):
    w = Gtk.Window(title=chr(0x4e00+i)); w.set_default_size(900, 500); w.show_all(); w.maximize() if i % 2 else None
    if i == 49:
        d = Gtk.Dialog(title="d", transient_for=w); d.set_default_size(200, 100); d.show_all()
Gtk.main()'''
ps.append(subprocess.Popen([sys.executable, "-c", code])); time.sleep(7)
print(report()[:1500]); shot("d2p")
first = js("order(0)"); bars = [l for l in report().split("\n") if "window list" in l and "seen" in l]; print(bars)
p = js("(()=>{const b=[]; const go=a=>{if(a.name==='depth-gadget'&&a.mapped){const [x,y]=a.get_transformed_position(),[w,h]=a.get_transformed_size(); b.push([x+w/2,y+h/2])} a.get_children().forEach(go)}; go(global.stage); return b})()"); print(p)
low = [q for q in p if q[1] > 900 and q[0] < 1920]
if low:
    move(1000, 600); move(*low[0]); seen = [js("order(0)")[0]]
    for i in range(50): press(); seen.append(js("order(0)")[0])
    tops = ["X" if c == "d" else c for c in seen]; check("50 clicks in the window list: back at the first", tops[50], tops[0]); check("all 50 were in front once", len(set(tops[:50])), 50)
    check("same order as before", js("order(0)"), first)
# as virtual-virtman sees a VM's monitor
print(js("""(()=>{const P=imports; const ext=Main.extensionManager.lookup('programs@virtual-virtman').stateObj; return Object.keys(ext)})()"""))
ps[-1].kill(); time.sleep(1)
subprocess.run(["gnome-extensions", "prefs", "depth-gadget@hutsabode"]); time.sleep(4); shot("prefs")
