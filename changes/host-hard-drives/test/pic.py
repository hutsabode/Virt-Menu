import sys; sys.path.insert(0,"/tmp/gui")
from common import *
D="/dev/disk/by-"
def r(n,size,kind="disk",ch=(),**k): return dict(dict(name=n,path="/dev/"+n,type=kind,size=size,model=None,tran=None,fstype=None,label=None,partlabel=None,parttypename=None,pttype=None),**k,children=list(ch))
rows=[r("sda",10**12,model="Samsung SSD 870 EVO 1TB",tran="sata",pttype="gpt",ch=[r("sda1",6*10**11,"part",fstype="ntfs",label="Games"),r("sda2",4*10**11,"part",fstype="ext4",label="Photos")]),
 r("sdb",4*10**12,model="WDC WD40EFRX",tran="sata"),r("nvme0n1",2*10**12,model="WD_BLACK SN850X",tran="nvme",pttype="gpt",ch=[r("nvme0n1p1",10**9,"part",fstype="vfat",partlabel="EFI System Partition"),r("nvme0n1p2",1999*10**9,"part",fstype="ext4")])]
S,W,N=(D+"id/"+x for x in ("ata-Samsung_SSD_870_EVO_1TB_S6PUNX0T","ata-WDC_WD40EFRX_WD-WCC7K1","nvme-WD_BLACK_SN850X_22511"))
named={"sda":{"id":S},"sda1":{"id":S+"-part1","uuid":D+"uuid/6A3C1B2E3C1AF5D1","label":D+"label/Games"},"sda2":{"id":S+"-part2","uuid":D+"uuid/0f2c61fe-9d0b-4b5e-8a3a-6a1f0c1a7d11","label":D+"label/Photos"},"sdb":{"id":W},
 "nvme0n1":{"id":N},"nvme0n1p1":{"id":N+"-part1","uuid":D+"uuid/4C1E-77A0"},"nvme0n1p2":{"id":N+"-part2","uuid":D+"uuid/5be0c0de-2f7e-4d3b-9a51-8e7a3f1f2b10"}}
F=dict(names=[],mounted=[],deep=False,swap=False)
f0=hd.find; hd.find=lambda: f0(rows,named,lambda n: dict(F,mounted=[("nvme0n1p2","/"),("nvme0n1p1","/boot/efi")]) if n.startswith("nvme") else F)
a=start(); a.move(0,0); a.resize(1500,1300); spin(1); U=gpu.URI
d=a.manual_draft(U,dict(system="windows11",title="Windows 11",name="win11")); a.start_draft(d); a.after_filling(U,"disk"); spin(1); f=d.forms["disk"]; pk=f.rows["drive"][1]; f.rows["disk"][1].buttons["drive"].clicked(); spin(1)
pk.lines["/dev/sda1"].clicked(); pk.kinds["uuid"].clicked(); spin(.5); shot("pic1"); pk.kinds["id"].clicked(); pk.lines["/dev/nvme0n1"].clicked(); shot("pic2")
os._exit(0)
