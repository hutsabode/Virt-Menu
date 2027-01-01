import json, subprocess, sys, time
from gi.repository import Gio, GLib
bus = Gio.bus_get_sync(Gio.BusType.SESSION)
def js(code):
    ok, out = bus.call_sync("org.gnome.Shell", "/org/gnome/Shell", "org.gnome.Shell", "Eval", GLib.Variant("(s)", (code,)), None, 0, 20000, None).unpack()
    if not ok: print("JS FAILED", out[:300])
    return json.loads(out) if ok and out else None
def report(): return bus.call_sync("org.gnome.Shell", "/org/gnome/Shell/Extensions/DepthGadget", "org.gnome.Shell.Extensions.DepthGadget", "Report", None, None, 0, 3000, None).unpack()[0]
ps = []
def win(*a): ps.append(subprocess.Popen([sys.executable, "/opt/sim/win.py", *map(str, a)])); return ps[-1]
js("""(()=>{Main.overview.hide(); const {Clutter,Shell,Gio}=imports.gi; globalThis.C=Clutter; globalThis.Sh=Shell; globalThis.Gi=Gio; const s=C.get_default_backend().get_default_seat(); globalThis.vp=s.create_virtual_device(C.InputDeviceType.POINTER_DEVICE);
globalThis.W=t=>global.get_window_actors().map(a=>a.meta_window).find(w=>w.title===t);
globalThis.order=m=>global.display.sort_windows_by_stacking(global.get_window_actors().map(a=>a.meta_window).filter(w=>!w.minimized&&w.get_monitor()===m&&!w.is_skip_taskbar()&&!w.is_override_redirect())).map(w=>w.title).reverse().join('');
globalThis.keys=()=>global.display.focus_window?.title??'-'; return 1})()""")
def move(x, y): js(f"vp.notify_absolute_motion(0,{x},{y}); 1"); time.sleep(.15)
def press(b="PRIMARY"): js(f"vp.notify_button(0,C.BUTTON_{b},1); 1"); time.sleep(.05); js(f"vp.notify_button(0,C.BUTTON_{b},0); 1"); time.sleep(.3)
def shot(name):
    js(f"(()=>{{const s=new Sh.Screenshot(); const f=Gi.File.new_for_path('/tmp/{name}.png').replace(null,false,0,null); s.screenshot(true,f,()=>f.close(null)); return 1}})()"); time.sleep(1.5)
bad = 0
def check(what, got, want):
    global bad
    bad += got != want; print("ok  " if got == want else "BAD ", what, got, "" if got == want else f"wanted {want}")
