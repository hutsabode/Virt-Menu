# builds /var/tmp/pc.img + initrd: a copy of this system with a boot reservation for 0000:00:06.0
set -e
export LC_ALL=C.UTF-8
cd /var/tmp; rm -rf pcroot pc.img; mkdir pcroot
tar --one-file-system -C / --exclude=./var/tmp --exclude=./tmp --exclude=./proc --exclude=./sys --exclude=./dev --exclude=./src --exclude=./var/lib/libvirt/images --exclude=./usr/share/doc --exclude=./var/cache/apt --exclude=./var/lib/apt/lists --exclude=./usr/share/fonts --exclude=./run -cf - . | tar -C pcroot -xf -
R=pcroot; mkdir -p $R/{proc,sys,dev,run,tmp,src,var/tmp,var/lib/libvirt/images}; chmod 1777 $R/tmp $R/var/tmp
rm -rf $R/usr/lib/virtmenu; mkdir -p $R/usr/lib/virtmenu; cp -r /src/virtmenu $R/usr/lib/virtmenu/; cp /src/data/vfio-bind $R/usr/lib/virtmenu/
rm -rf $R/etc/libvirt/qemu/*.xml $R/etc/libvirt/qemu/autostart/*; rm -f $R/usr/sbin/policy-rc.d
sed -i '/^namespaces\|^cgroup_controllers\|^security_driver\|^user\|^group/d' $R/etc/libvirt/qemu.conf
python3 -B - <<'P'
import sys; sys.path.insert(0,'/src')
from virtmenu import gpu
class D: vendor='1234'; device='1111'; is_gpu=True
gpu.ROOT='/var/tmp/pcroot'
gpu.iommu_state=lambda:(True,'',False)
plans={'99999999-2222-3333-4444-555555555555':dict(vm='other',uuid='99999999-2222-3333-4444-555555555555',mode='boot',devices=['0000:00:06.0','0000:00:07.0'])}
class E(D): vendor='8086'; device='293e'
class U(D): vendor='1b36'; device='000d'; is_gpu=False
f=gpu.system_files(plans,{'0000:00:06.0':D,'0000:00:07.0':U})
gpu.put_files(f); import json; gpu.write(gpu.PLANS,json.dumps(plans),0o644)
print(open('/var/tmp/pcroot'+gpu.UDEV_RULE).read())
P
udevadm verify --root=$PWD/$R /etc/udev/rules.d/10-virtmenu-vfio.rules || true
cat > $R/etc/fstab <<'P'
/dev/vda / ext4 defaults 0 0
P
cp /src/tests/pc/selftest.py $R/usr/local/sbin/selftest
cp /src/tests/pc/*.service $R/etc/systemd/system/
mkdir -p $R/etc/systemd/system/multi-user.target.wants
ln -s /etc/systemd/system/selftest.service $R/etc/systemd/system/multi-user.target.wants/
ln -s /etc/systemd/system/fakedesktop.service $R/etc/systemd/system/display-manager.service
for t in proc sys dev; do mount --bind /$t $R/$t; done
chroot $R update-initramfs -u -k all 2>&1 | tail -3
for t in proc sys dev; do umount $R/$t; done
cp $R/boot/vmlinuz-* vmlinuz; cp $R/boot/initrd.img-7* initrd; chmod 644 vmlinuz initrd
lsinitrd initrd | grep -E 'virtmenu|vfio-bind|vfio' 
mke2fs -q -t ext4 -d $R pc.img 9G; ls -la pc.img initrd
