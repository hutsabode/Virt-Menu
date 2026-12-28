set -u; export PATH=~/bin12:$PATH LIBGUESTFS_BACKEND=direct
I=/var/lib/libvirt/images; B=/root/t/drive; rm -rf $B; mkdir -p $B
for v in w11 ; do virsh -q destroy $v; virsh -q undefine $v --nvram --tpm --snapshots-metadata; done 2>/dev/null
for d in $(virsh -q list --all --name | grep restored); do virsh -q destroy $d 2>/dev/null; virsh -q undefine $d --nvram --tpm; done
rm -f $I/w11*; rm -rf ~/.local/state/virtmenu ~/.config/virtmenu/backup.json
qemu-img create -q -f qcow2 $I/w11.qcow2 3G; qemu-img create -q -f raw $I/w11b.img 300M
qemu-io -c "write -P 5 0 300M" $I/w11.qcow2 >/dev/null; qemu-io -f raw -c "write -P 6 1M 20M" $I/w11b.img > /dev/null
cat > /tmp/w11.xml <<X
<domain type='qemu'><name>w11</name><title>Client: Smith &amp; Co</title><memory unit='MiB'>256</memory><vcpu>1</vcpu><os firmware='efi'><type arch='x86_64' machine='q35'>hvm</type><loader secure='yes'/></os><features><acpi/><smm state='on'/></features>
<devices><disk type='file' device='disk'><driver name='qemu' type='qcow2'/><source file='$I/w11.qcow2'/><target dev='vda' bus='virtio'/><boot order='1'/></disk>
<disk type='file' device='disk'><driver name='qemu' type='raw'/><source file='$I/w11b.img'/><target dev='sdb' bus='sata'/></disk>
<disk type='file' device='cdrom'><source file='$I/gone.iso'/><target dev='sdc' bus='sata'/><readonly/></disk>
<interface type='user'><mac address='52:54:00:11:22:33'/><model type='virtio'/></interface>
<tpm model='tpm-crb'><backend type='emulator' version='2.0'/></tpm><graphics type='vnc' port='5977' autoport='no'/><video><model type='virtio'/></video></devices></domain>
X
touch $I/gone.iso; virsh -q define /tmp/w11.xml && virsh -q start w11 || exit 1; rm -f $I/gone.iso; sleep 12
U=$(virsh domuuid w11 | head -1); cd ~/src/virtmenu
python3 -c "
from virtmenu import backup as b
b.keep_settings(folder='$B',mount=b.mount_of('$B')); print(b.folder_notes('$B'), b.drives_of('$B'), b.kind_of_drive('$B'))"
echo "== running"; python3 data/virtmenu-backup run qemu:///system $U & P=$!
for i in $(seq 40); do virsh qemu-monitor-command w11 --hmp 'qemu-io libvirt-2-format "write -P 9 50M 5M"' >/dev/null 2>&1; [ -f ~/.local/state/virtmenu/backup/now.json ] && tr -d '\n' < ~/.local/state/virtmenu/backup/now.json && echo; kill -0 $P 2>/dev/null || break; sleep .3; done; wait $P
ls -la $I | grep w11; ls -laR $B; virsh list --all; cat "$B"/*/*/virtmenu-backup.json
