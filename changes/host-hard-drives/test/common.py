import os,sys,time,traceback,json,subprocess
sys.path.insert(0,"/root/chk/virtmenu"); os.environ["GDK_BACKEND"]="x11"
import gi
gi.require_version("Gtk","3.0"); gi.require_version("GtkSource","4")
from virtmenu import app,gpu,host_drives as hd,core,disk_use
from gi.repository import Gtk,GLib
gpu.TOOL="/tmp/gui/tool"
MODEL={"loop0":("Samsung SSD 870 EVO 1TB","sata"),"loop1":("WDC WD40EFRX","sata"),"loop2":("DataTraveler","usb"),"loop3":("Test Drive","nvme")}
real=hd.read
def read():       # the loop devices stand in for real drives. udev isn't here, so blkid says what is on them
    rows=json.loads(core.tool(["lsblk","--json","--bytes","-o",hd.COLUMNS,*("/dev/"+n for n in MODEL)]))["blockdevices"]
    def bl(r):
        t=dict(l.split("=",1) for l in subprocess.run(["blkid","-p","-o","export",r["path"]],capture_output=True,text=True).stdout.splitlines() if "=" in l)
        r.update(fstype=t.get("TYPE"),label=t.get("LABEL"),partlabel=t.get("PART_ENTRY_NAME"),pttype=t.get("PTTYPE"))
    for r in rows:
        r["type"]="disk"; r["model"],r["tran"]=MODEL[r["name"]]; bl(r)
        for c in r.get("children") or (): bl(c)
    return rows
hd.read=read; import re; hd.NO_DRIVES=re.compile("zram")
def ok(w,g,*d): print("PASS" if g else "FAIL",w,*(() if g else d),flush=True)
wrong=[]; sys.excepthook=lambda *e:(wrong.append(e),traceback.print_exception(*e))
def spin(s=1.0,until=lambda:False):
    end=time.monotonic()+s
    while time.monotonic()<end and not until():
        while Gtk.events_pending(): Gtk.main_iteration()
        time.sleep(.01)
asked=[]; answer=[True]
app.App.first_bridge=lambda s:None
app.App.ask=lambda s,*a,**k: asked.append(a) or answer[0]
app.App.message=lambda s,*a,**k: asked.append(("MSG",)+a)
def every(w):
    yield w
    if isinstance(w,Gtk.Container):
        for c in w.get_children(): yield from every(c)
def shot(n): spin(.6); subprocess.run(["import","-window","root",f"/tmp/gui/{n}.png"])
def start():
    a=app.App(); a.resize(1500,1000); spin(6,lambda:isinstance(a.data.get(gpu.URI),dict)); return a
def texts(w): return " | ".join(x.get_text() for x in every(w) if isinstance(x,Gtk.Label) and x.get_mapped())

virt=core.Host.virt       # Ubuntu 24.04's virt-install doesn't know this option yet, 26.04's does
core.Host.virt=lambda s,p,*x,**k: virt(s,p,*(re.sub(r",?loader\.stateless=\w+","",y) if isinstance(y,str) else y for y in x),**k)
