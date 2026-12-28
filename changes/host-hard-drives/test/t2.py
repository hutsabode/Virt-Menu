import sys; sys.path.insert(0,"/tmp/gui")
from common import *
import xml.etree.ElementTree as ET
from virtmenu import builder, build_pages
a=start(); U=gpu.URI
# the build that installs by itself
d=a.build_draft(dict(system="ubuntu24.04",name="auto1",user="me",password="abc12345",again="abc12345",network="network=default")); a.start_draft(d); a.after_filling("ai","disk"); spin(2)
f=d.forms["disk"]; pk=f.rows["drive"][1]; f.rows["disk"][1].buttons["drive"].clicked(); spin(1.5)
ok("size hidden",not f.rows["size"][1].get_mapped()); pk.lines["/dev/loop3"].clicked(); spin(1); shot("auto"); ok("value",d.parts["disk"]["value"].startswith("loop3, Test Drive"),d.parts["disk"]["value"])
ok("nothing missing",not any(p["needs"] for p in d.parts.values()),[p["needs"] for p in d.parts.values()])
got=[]; app.App.approve_build=lambda s,*r: got.append(r)
b=[b for b in every(d) if isinstance(b,Gtk.Button) and b.get_label()=="Create this VM"][0]; b.clicked(); spin(20,lambda:bool(got) or any(x[0]=="MSG" for x in asked)); print(asked)
spec=got[0][0]; print(builder.steps(spec)[:3]); ok("plan has the drive","nvme-Test_Drive_123" in spec["xml"] and "auto1.qcow2" not in spec["xml"])
# as root: a small stand-in for Ubuntu's image is written
os.makedirs(builder.CACHE,exist_ok=True); img=f"{builder.CACHE}/{builder.IMAGES['ubuntu24.04'][1]}"
subprocess.run(["qemu-img","create","-q","-f","qcow2",img,"3G"],check=True); subprocess.run(["qemu-io","-c","write -P 0x5a 1M 1M","-c","write -P 0x77 2G 64k",img],check=True,capture_output=True)
subprocess.run(["dd","if=/dev/urandom","of=/dev/loop3","bs=1M","count=8","conv=notrunc"],capture_output=True)
spec["image"]=img; r=builder.RootHelp(spec,{},[]); bd=builder.Build(spec,a.hosts[U],r); bd._fill_drive()
rd=lambda at,n: os.pread(os.open("/dev/loop3",os.O_RDONLY),n,at)
ok("written",rd(1<<20,4)==b"\x5a"*4 and rd(2<<30,4)==b"\x77"*4 and rd(5<<20,64)==bytes(64))
spec["settings"]["disk_path"]="/dev/disk/by-label/photos"; r.close(); r=builder.RootHelp(spec,{},[]); before=rd
h=subprocess.run("md5sum /mnt/photos/x",shell=True,capture_output=True,text=True).stdout
try: builder.Build(spec,a.hosts[U],r)._fill_drive(); ok("a mounted drive is not written",False)
except builder.BuildError as e: ok("a mounted drive is not written",os.path.ismount("/mnt/photos") and subprocess.run(["blkid","-p","-s","LABEL","-o","value","/dev/loop2"],capture_output=True,text=True).stdout.strip()=="photos"); print(e)
r.close()
spec["settings"]["disk_path"]="/etc/hostname"; r=builder.RootHelp(spec,{},[])
try: builder.Build(spec,a.hosts[U],r)._fill_drive(); ok("a file is not written",False)
except builder.BuildError as e: ok("a file is not written",True); print(e)
r.close()
# to the own installer and back keeps the drive
f.rows["disk"]; d.forms["system"].rows["how"][1].buttons["own"].clicked(); spin(5,lambda:U in a.drafts); spin(1.5)
m=a.drafts.get(U); ok("own installer keeps the drive",m and m.answers()["disk_path"].endswith("nvme-Test_Drive_123"),m and m.answers())
# a system that is there already: the button beside the image
m.forms["disc"].rows["method"][1].buttons["import"].clicked(); a.go(f"part|{U}|disc"); spin(1.5); shot("import")
def later():
    c=next(w for w in every(a) if type(w).__name__=="DrivePicker" and w.get_mapped()); spin(1); c.lines["/dev/loop1"].clicked(); spin(.5); shot("card")
    [b for b in every(a) if isinstance(b,Gtk.Button) and b.get_label()=="Use this one" and b.get_mapped()][0].clicked(); return False
GLib.timeout_add(1500,later)
[b for b in every(m) if isinstance(b,Gtk.Button) and (b.get_label() or "").startswith("Hard drives of")][0].clicked(); spin(1)
ok("import takes a drive",m.answers()["source"]=="/dev/disk/by-id/ata-WDC_WD40EFRX_WD-WCC7K",m.answers()["source"])
# Add hardware
x="<domain type='qemu'><name>add1</name><memory>65536</memory><os><type machine='q35'>hvm</type></os></domain>"; u=a.hosts[U].open().defineXML(x).UUIDString(); a.data[U]=a.hosts[U].snapshot(); a.go(f"add|{U}|{u}"); spin(1.5)
F=[w for w in every(a.stack) if type(w).__name__=="Form" and "device" in w.rows][-1]; F.rows["source"][1].set_active_id("drive"); spin(1.5); p=F.rows["drive"][1]; p.lines["/dev/loop1"].clicked(); spin(.5); shot("add")
ok("add: one field",p.get_mapped() and not F.rows["path"][1].get_mapped() and not F.rows["size"][1].get_mapped())
[b for b in every(a.stack) if isinstance(b,Gtk.Button) and b.get_label()=="Add" and b.get_mapped()][0].clicked(); spin(8,lambda:"by-id" in ET.tostring(a.hosts[U].xml(u),encoding="unicode"))
ok("added","ata-WDC_WD40EFRX" in ET.tostring(a.hosts[U].xml(u),encoding="unicode"),asked[-2:])
ok("no errors",not wrong); os._exit(0)
