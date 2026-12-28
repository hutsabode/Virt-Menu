exec(open("/root/t/e2e2.py").read().split("# 1. guest")[0].replace('node=[','node=0 and ['))
import hashlib, xml.etree.ElementTree as ET
new,oldf=json.load(open("/root/t/last.json"))
def sha(p): return hashlib.sha256(open(p,"rb").read()).hexdigest()[:12]
# start while it is copied off
p=job("run",URI,U)
while "Copying" not in b.running().get("step",""): time.sleep(.01)
open(I+"gone.iso","w").close()
try: d.create(); print("started during the copy"); d.destroy()
except libvirt.libvirtError as e: print("start refused:",e)
out(p); os.unlink(I+"gone.iso")
# beside
t=time.time(); o=out(job("restore",new,"beside")); print(o, round(time.time()-t,1))
r=c.lookupByUUIDString(o["uuid"]); x=ET.fromstring(r.XMLDesc(0)); print(r.name(),x.findtext("title"),x.findtext("os/nvram"),[s.attrib for s in x.findall("devices/disk/source")],x.find("devices/interface/mac").attrib,x.find("devices/graphics").attrib)
nv=x.findtext("os/nvram"); tp=b.tpm_file(x)
check("nvram and TPM are those of the backup", sha(nv)==sha(new+"/nvram.fd") and sha(tp)==sha(new+"/tpm.state"))
subprocess.run(["ls","-l",nv,tp])
v=x.find("devices/disk/source").get("file"); check("disk has the later bytes", byte(v,"290M")=="09" and byte(v,"1M")=="05")
r.create(); time.sleep(6); check("it runs with its TPM", r.isActive()==1); subprocess.run(["ls","-l",tp]); r.destroy()
# in place, with a snapshot in the old one
subprocess.run(["virsh","-q","snapshot-create-as","w11","s1","--disk-only","--atomic"],capture_output=True)
o=out(job("restore",os.path.dirname(oldf))); print(o)
x=ET.fromstring(d.XMLDesc(0)); v=x.find("devices/disk/source").get("file"); print(v, d.snapshotNum()); check("old contents are back", byte(v,"290M")=="05")
d.create(); time.sleep(5); check("starts",d.isActive()==1)
o=out(job("restore",new)); check("refuses while it runs: "+str(o),"error" in o); d.destroy()
o=out(job("restore",new,"drop")); print(o); print(sorted(os.listdir(I)))
# deleted VM
c.lookupByUUIDString(U).undefineFlags(libvirt.VIR_DOMAIN_UNDEFINE_NVRAM|libvirt.VIR_DOMAIN_UNDEFINE_TPM|libvirt.VIR_DOMAIN_UNDEFINE_SNAPSHOTS_METADATA)
o=out(job("restore",new)); print(o); d=c.lookupByUUIDString(U); d.create(); time.sleep(5); check("a deleted VM is back and starts",d.isActive()==1); d.destroy()
print([p.name() for p in c.listAllStoragePools()],[x.name() for x in c.listAllDomains()]); print(len(b.found()), b.state_of(U))
