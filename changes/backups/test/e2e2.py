import subprocess, sys, time, os, json, signal, glob
sys.path.insert(0,"/root/src/virtmenu")
import libvirt
from virtmenu import backup as b
I="/var/lib/libvirt/images/"; URI="qemu:///system"
c=libvirt.open(URI); d=c.lookupByName("w11"); U=d.UUIDString()
def job(*a): return subprocess.Popen(["python3","data/virtmenu-backup",*a],cwd="/root/src/virtmenu",stdout=subprocess.PIPE,text=True)
def out(p): t=p.communicate()[0]; return json.loads(t.strip().splitlines()[-1])
def hmp(x): return subprocess.run(["virsh","qemu-monitor-command","w11","--hmp",x],capture_output=True,text=True).stdout.strip()
def byte(path,at,fmt=None): return subprocess.run(["qemu-io","-U","-r",*(["-f",fmt] if fmt else []),"-c",f"read -v {at} 1",path],capture_output=True,text=True).stdout.split(":")[1].split()[0]
def check(what,ok): print("OK  " if ok else "FAIL",what)
def wait_now():
    while not b.running(): time.sleep(.02)
node=[l.split()[0] for l in hmp("info block").splitlines() if "w11.qcow2" in l]
nodes=hmp("info block -n"); 
import re
nn=""
# 1. guest writes in the middle do not get into the copy, and do reach the VM
p=job("run",URI,U); 
while not b.running() or "Copying" not in b.running()["step"]: time.sleep(.01)
r=hmp(f'qemu-io -d /machine/peripheral/virtio-disk0/virtio-backend "write -P 9 290M 5M"'); o=out(p); f=o["dir"]+"/vda.qcow2"
check("copy is of the first moment: "+r[:40], byte(f,"290M")=="05")
hmp(f'qemu-io -d /machine/peripheral/virtio-disk0/virtio-backend "flush"')
# 2. killed hard: leftovers end at the next one
p=job("run",URI,U); wait_now()
while "Copying" not in b.running().get("step",""): time.sleep(.01)
p.kill(); p.wait(); time.sleep(.3)
left=bool(b._try(lambda:d.backupGetXMLDesc(0))); check("a killed backup leaves its job: %s, not counted as running: %s"%(left,not b.running()), not b.running())
o=out(job("run",URI,U)); check("the next one works "+str(o),"dir" in o)
check("no scratch file is left", not [x for x in os.listdir(I) if re.search(r"\.\d{8,}$",x)])
print("leftover folders:",[x for x in glob.glob("/root/t/drive/*/*") if x.endswith(".unfinished")])
# 3. stopped nicely
p=job("run",URI,U); 
while "Copying" not in b.running().get("step",""): time.sleep(.01)
b.stop(U); o=out(p); check("stopped "+str(o),o=={"stopped":True} and not b._try(lambda:d.backupGetXMLDesc(0)))
# 4. two at once wait for each other
p,q=job("run",URI,U),job("run",URI,U); time.sleep(1.2); print("waiting:",len(b.waiting())); x,y=out(p),out(q); check("both done","dir" in x and "dir" in y and x!=y)
# 5. switched off in the middle, then again as off
p=job("run",URI,U)
while "Copying" not in b.running().get("step",""): time.sleep(.01)
d.destroy(); o=out(p); check("VM switched off meanwhile "+str(o),"dir" in o); n=json.load(open(o["dir"]+"/"+b.NOTE)); check("second try was of the VM that is off",not n["live"] and n["calm"]); check("holds the later bytes",byte(o["dir"]+"/vda.qcow2","290M")=="09")
print([x.name() for x in c.listAllDomains()])
json.dump([o["dir"],f],open("/root/t/last.json","w"))
