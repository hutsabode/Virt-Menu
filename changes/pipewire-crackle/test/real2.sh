cd /root; mkdir -p /var/lib/libvirt/images; cp vmlinuz init.cpio /var/lib/libvirt/images/; chmod 644 /var/lib/libvirt/images/*; ls g/*.wav g/ | head -20
for v in "plays-through-spice|<audio id='1' type='spice'/>|<graphics type='spice'><listen type='none'/></graphics>" "silent|<audio id='1' type='none'/>|<graphics type='vnc' autoport='yes'/>" "keep-this-one|<audio id='1' type='spice'/>|<graphics type='spice'><listen type='none'/></graphics>" "has-pipewire|<audio id='1' type='pipewire' runtimeDir='/run/virtmenu/sound/1000'/>|"; do
IFS='|' read n a g <<X
$v
X
virsh -c qemu:///system destroy $n >/dev/null 2>&1; virsh -c qemu:///system undefine $n >/dev/null 2>&1
cat > /tmp/v.xml <<X
<domain type='qemu'><name>$n</name><memory unit='MiB'>512</memory><vcpu>1</vcpu><cpu mode='maximum'/><os><type arch='x86_64' machine='q35'>hvm</type><kernel>/var/lib/libvirt/images/vmlinuz</kernel><initrd>/var/lib/libvirt/images/init.cpio</initrd><cmdline>console=ttyS0 quiet rate=48000</cmdline></os><features><acpi/></features><devices>
<serial type='file'><source path='/var/lib/libvirt/images/$n.ser'/></serial><sound model='ich9'/>$a$g</devices></domain>
X
virsh -c qemu:///system define /tmp/v.xml; done
rm -rf /home/desk/.config/virtmenu; mkdir -p /home/desk/.config/virtmenu; echo '{"connections":["qemu:///system"],"bridge_offered":true}' > /home/desk/.config/virtmenu/config.json; chown -R desk /home/desk
cat > /home/desk/drive.py <<'P'
import sys, json, subprocess, time, xml.etree.ElementTree as ET
sys.path.insert(0,"/usr/lib/virtmenu")
import gi; gi.require_version("Gtk","3.0"); gi.require_version("GtkSource","4")
from gi.repository import GLib, Gtk
from virtmenu import app, core, sound
w=app.App(); uri="qemu:///system"; h=w.hosts[uri]; t0=time.time()
log=lambda *a: print(f"{time.time()-t0:5.1f}",*a,flush=True)
def shot(n): subprocess.run(["import","-window","root",f"/tmp/{n}.png"])
def dialogs(): return list(w.cards)
def walk(x):
    yield x
    if isinstance(x,Gtk.Container):
        for c in x.get_children(): yield from walk(c)
def audio():
    for d in h.open().listAllDomains():
        r=ET.fromstring(d.XMLDesc(2)); log("  ",d.name(),*ET.tostring(r.find("devices/audio"),encoding="unicode").split())
seen=[None]
def wait():
    d=dialogs()
    st=(sorted(sound.found), h.sound_ways, w.asking_sound, w.surveying, w.jobs, bool(w.full), bool(w.cards), [x.get_title() for x in Gtk.Window.list_toplevels() if x.get_modal() and x.get_visible()], bool(w.editor and w.editor.text!=w.editor.original))
    if repr(st)!=seen[0]: seen[0]=repr(st); log(st)
    if not d: return time.time()-t0<30 or (log("NO QUESTION", sound.found), Gtk.main_quit(), False)[2]
    GLib.timeout_add(1500, answer); return False
def answer():
    d=dialogs()[0]; log("found:",sound.found); log("asked:",[x.get_text() for x in walk(d) if isinstance(x,Gtk.Label)][:3])
    ticks=[x for x in walk(d) if isinstance(x,Gtk.CheckButton) and x.get_label() in ("plays-through-spice","silent","keep-this-one","has-pipewire")]
    log("ticks:",[(x.get_label(),x.get_active()) for x in ticks])
    [x.set_active(False) for x in ticks if x.get_label()=="keep-this-one"]
    GLib.timeout_add(700, lambda: (shot("offer"), d.response(Gtk.ResponseType.OK), GLib.timeout_add(9000,after)) and False); return False
def after():
    log("after yes:"); audio(); log("asked again:",len(dialogs())); log(json.load(open(core.CONFIG)).get("sound_asked")); Gtk.main_quit(); return False
audio(); GLib.timeout_add(500,wait); Gtk.main()
P
su desk -c 'cd; export XDG_RUNTIME_DIR=/run/user/1000 DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus; timeout -k 2 45 xvfb-run -a -s "-screen 0 1280x800x24" sh -c "openbox & sleep 1; python3 /home/desk/drive.py"' 2>&1 | grep -vE "Warning|WARNING|dconf|^\s*$|from gi" | tail -40
