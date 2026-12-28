import sys,os,subprocess,json,time,datetime
sys.path.insert(0,"/usr/lib/virtmenu")
from virtmenu import backup as b, core
import libvirt
print("uid",os.getuid(), b.__file__)
c=libvirt.open("qemu:///system"); d=c.lookupByName("w11"); U=d.UUIDString()
B="/home/ubuntu/bk"; b.keep_settings(folder=B,mount=b.mount_of(B),folders=[B]); b.keep_vm(U,days=1,hour=20,keep=2)
def run(*a): r=subprocess.run(["python3","/usr/bin/virtmenu-backup",*a],capture_output=True,text=True); return r.returncode,(r.stdout+r.stderr).strip()[-300:]
print("by hand",run("run","qemu:///system",U))
print("due now?",b.due(U,datetime.datetime.now()))
for i in range(4):
    b.remember(U,ok=time.time()-3*86400); print("due",run("due"))
f=b.found(); print([(x["auto"],os.path.basename(x["dir"])) for x in f])
print("not due",run("due"),len(b.found()))
b.keep_settings(folder="/home/ubuntu/gone"); b.remember(U,ok=time.time()-3*86400); print("no drive",run("due"),b.state_of(U)); b.keep_settings(folder=B)
code,out=run("restore",f[0]["dir"],"beside"); print("back",code,out)
# a drive that the system can't read: libvirt doesn't see the image, so it is handed over
real=b.pool; import contextlib
@contextlib.contextmanager
def blind(conn,folder,build=False):
    if folder.startswith(B): raise_=libvirt.libvirtError("x"); raise_.err=(libvirt.VIR_ERR_SYSTEM_ERROR,0,"no",0,"","","",0,0); raise raise_
    with real(conn,folder,build) as p: yield p
b.pool=blind; print("by hand-over",b.bring_back(f[0]["dir"],True))
b.pool=real
from virtmenu import advice
h=core.Host("qemu:///system"); print([t["text"] for t in advice.about_vm(h,U,True,16,4) if t["go"] and "backups" in str(t["go"])])
print([v["name"] for v in h.snapshot()["vms"]], [p.name() for p in c.listAllStoragePools()])
for x in c.listAllDomains():
    if "restored" in x.name(): print(x.name(), h.delete(x.UUIDString(), [s["path"] for s in h.storage(x.UUIDString())]))
