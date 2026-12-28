"""Runs inside a simulated Ubuntu 26.04 PC with two graphics cards and an IOMMU."""
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, "/usr/lib/virtmenu")
from virtmenu import gpu  # noqa: E402

UUID = "11111111-2222-3333-4444-555555555555"
HOST, SPARE, USB = "0000:00:05.0", "0000:00:06.0", "0000:00:07.0"
fails = 0


def sh(c):
    r = subprocess.run(c, shell=True, capture_output=True, text=True)
    return (r.stdout + r.stderr).strip()


def check(what, ok, detail=""):
    global fails
    fails += not ok
    print(f"RESULT {'PASS' if ok else 'FAIL'} {what} {'' if ok else detail}", flush=True)


try:
    off = "virtmenu_off" in open("/proc/cmdline").read()
    drv = gpu.current_driver
    print(sh("uname -r; virtmenu-gpu scan; virtmenu-gpu check-system; journalctl -b -o short-monotonic | grep -iE 'vfio|bochs|0000:00:0[567]' | head -30"))
    print(sh("cat /sys/bus/pci/devices/0000:00:05.0/modalias; udevadm test --action=add /sys/bus/pci/devices/0000:00:05.0 2>&1 | grep -iE 'kmod|load|run|virtmenu|goto|modalias' | tail -20; modprobe -v bochs; sleep 2; lsmod | grep -iE 'bochs|drm'; dmesg | tail -5"))
    if not os.path.exists(f"/sys/bus/pci/devices/{HOST}"):
        check("the last graphics card stays with Ubuntu", drv(SPARE) != "vfio-pci", drv(SPARE))
        check("other reserved hardware still goes to the VM", drv(USB) == "vfio-pci", drv(USB))
        raise SystemExit
    if off:
        check("virtmenu_off leaves the spare card to Ubuntu", drv(SPARE) != "vfio-pci", drv(SPARE))
        check("virtmenu_off leaves the USB controller to Ubuntu", drv(USB) == "xhci_hcd", drv(USB))
        raise SystemExit
    check("spare card reserved at boot", drv(SPARE) == "vfio-pci", drv(SPARE))
    check("USB controller reserved at boot (driver is built into the kernel)", drv(USB) == "vfio-pci", drv(USB))
    check("main card stays with Ubuntu", drv(HOST) == "bochs-drm", drv(HOST))
    sh("systemctl start display-manager; systemctl start libvirtd")
    time.sleep(3)
    check("desktop is running", gpu.active("display-manager.service"), sh("systemctl status display-manager"))
    open("/root/d.xml", "w").write(f"""<domain type='qemu'><name>nested</name><uuid>{UUID}</uuid><memory unit='MiB'>128</memory>
<vcpu>1</vcpu><os><type arch='x86_64' machine='q35'>hvm</type></os><devices><video><model type='vga'/></video>
<graphics type='vnc' port='-1'/></devices></domain>""")
    print(sh("virsh define /root/d.xml"))
    # both cards in this VM: the spare one is reserved elsewhere, so only take the main one
    plan = dict(uuid=UUID, mode="switch", devices=[HOST], no_video=True)
    if "quick" not in open("/proc/cmdline").read():      # only the picture part
        out = sh(f"virtmenu-gpu apply '{json.dumps(plan)}'")
        check("setup succeeds without a restart", "READY" in out, out)
        out = sh("virsh start nested")
        check("VM starts with the only host card", "started" in out, out + sh("tail -40 /var/log/virtmenu-gpu.log; tail -30 /var/log/libvirt/qemu/nested.log"))
        check("card now belongs to the VM", drv(HOST) == "vfio-pci", drv(HOST))
        check("desktop closed", not gpu.active("display-manager.service"))
        check("QEMU really holds the card", "vfio-pci" in sh("cat /proc/$(pgrep -f guest=nested | head -1)/cmdline | tr '\\0' ' '"))
        out = sh("virsh destroy nested")
        time.sleep(3)
        check("card returned to Ubuntu", drv(HOST) == "bochs-drm", drv(HOST) + sh("tail -40 /var/log/virtmenu-gpu.log"))
        check("desktop reopened", gpu.active("display-manager.service"), sh("systemctl status display-manager"))
        # a VM that cannot start must not cost the user their desktop
        sh("virt-xml nested --edit --memory 900000")
        out = sh("virsh start nested")
        time.sleep(3)
        check("a VM that fails to start gives everything back", "started" not in out and drv(HOST) == "bochs-drm" and
              gpu.active("display-manager.service"), out + drv(HOST) + sh("tail -40 /var/log/virtmenu-gpu.log"))
        out = sh(f"virtmenu-gpu undo {UUID}")
        check("undo cleans the VM", "READY" in out and "hostdev" not in sh("virsh dumpxml --inactive nested")
              and "type='vga'" in sh("virsh dumpxml --inactive nested"), out)
    # the picture of the only card cannot be shown, the picture of a second one can
    plan["window"] = dict(mib=32, size="1920x1080")
    out = sh(f"virtmenu-gpu apply '{json.dumps(plan)}'")
    check("picture refused when Ubuntu would have no card left", "second GPU" in out, out)
    plans = gpu.load_plans()
    next(iter(plans.values()))["devices"] = [USB]        # the other VM lets go of the spare card
    gpu.write(gpu.PLANS, json.dumps(plans), 0o644)
    sh("virsh define /root/d.xml")
    plan.update(mode="boot", devices=[SPARE], no_video=False)
    out = sh(f"virtmenu-gpu apply '{json.dumps(plan)}'")
    check("setup with picture succeeds", "READY" in out, out)
    out = sh("virsh start nested")
    check("VM with picture starts", "started" in out, out + sh("tail -40 /var/log/virtmenu-gpu.log; tail -30 /var/log/libvirt/qemu/nested.log; "
          "dmesg | grep -iE 'apparmor.*denied' | tail -5; ls -la /dev/shm; id libvirt-qemu"))
    cmd = sh("cat /proc/$(pgrep -f guest=nested | head -1)/cmdline | tr '\\0' ' '")
    memory = gpu.frame_path(gpu.load_plans()[UUID])
    check("QEMU got the picture memory", memory in cmd, cmd[-1500:])
    check("the private picture network is up", "10.213.77.1/24" in sh("ip -4 addr show virbr-vmpic"), sh("ip addr; virsh net-list --all"))
    check("QEMU runs as an ordinary user", "root" not in sh("ps -o user= -p $(pgrep -f guest=nested | head -1)"))
    if sh("cat /sys/module/apparmor/parameters/enabled") == "Y":
        label = sh("cat /proc/$(pgrep -f guest=nested | head -1)/attr/current")
        check("AppArmor confines the VM", "enforce" in label, label)
    qtree = sh("virsh qemu-monitor-command nested --hmp 'info mtree -f' | grep -i shmem; "
               "virsh qemu-monitor-command nested --hmp 'info pci' | grep -A6 '1af4:1110'")
    check("the VM sees the memory as a card", "1af4:1110" in qtree, qtree)
    check("desktop stays open", gpu.active("display-manager.service"))
    sh("virsh destroy nested")
    sh("mount --bind /bin/true /usr/sbin/update-initramfs")     # takes many minutes in here and is not what this checks
    out = sh(f"virtmenu-gpu undo {UUID}")
    left = sh("virsh dumpxml --inactive nested; virsh net-list --all")
    check("undo removes the picture memory and network", "virtmenu-" not in left, left)
    print(sh("cat /var/log/virtmenu-gpu.log"))
except SystemExit:
    pass
except Exception as e:
    check("self-test ran", False, repr(e))
print(f"RESULT DONE fails={fails}", flush=True)
time.sleep(5)                               # let the journal reach the console
os.system("systemctl poweroff --force --force")
