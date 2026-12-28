import sys,os,json; sys.path.insert(0,"/root/src/virtmenu")
os.environ["LIBGUESTFS_BACKEND"]="direct"
import guestfs, time, subprocess, shutil
from virtmenu import inside_backup as i, backup as b
f="/root/t/fake"; shutil.rmtree(f,ignore_errors=True); os.makedirs(f)
g=guestfs.GuestFS(python_return_dict=True); g.disk_create(f+"/vda.qcow2","qcow2",400<<20); g.add_drive_opts(f+"/vda.qcow2",format="qcow2"); g.launch()
g.part_init("/dev/sda","gpt"); g.part_add("/dev/sda","p",2048,400000); g.part_add("/dev/sda","p",400001+47,800000)
g.mkfs("ntfs","/dev/sda1",label="Windows"); g.mkfs("ext4","/dev/sda2",label="data")
g.mount("/dev/sda1","/"); g.mkdir_p("/Users/Ann/Documents/Taxes"); g.write("/Users/Ann/Documents/Smith invoice.docx",b"hello"*1000); g.write("/Users/Ann/Documents/Taxes/übersicht 2026.txt","äöü".encode()); g.umount_all()
g.mount("/dev/sda2","/"); g.mkdir("/home"); g.write("/home/a.txt",b"a"); g.ln_s("/etc/passwd","/home/link"); g.umount_all(); g.shutdown(); g.close()
json.dump(dict(uuid="x",at=1.0,name="Fake",disks=[dict(target="vda",file="vda.qcow2")]),open(f+"/"+b.NOTE,"w"))
to="/tmp/out"; shutil.rmtree(to,ignore_errors=True); os.mkdir(to); os.chown(to,1000,1000)
asks=[dict(do="list",drive=0,path="/Users/Ann/Documents"),dict(do="copy",drive=0,paths=["/Users/Ann/Documents"],to=to),dict(do="copy",drive=0,paths=["/Users/Ann/Documents/Smith invoice.docx"],to=to),dict(do="copy",drive=1,paths=["/home"],to=to),dict(do="copy",drive=1,paths=["/home/a.txt"],to="/root"),dict(do="list",drive=1,path="/nope")]
t=time.time(); os.chmod("/root/t",0o755)
print(i.serve(f,[json.dumps(a) for a in asks],print,1000),time.time()-t)
subprocess.run(["ls","-lnR",to])
