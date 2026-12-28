cd /var/tmp; n=$1; shift
exec timeout 420 qemu-system-x86_64 -M q35,kernel-irqchip=split -cpu qemu64,+vmx,+rdrand,+rdseed -m 2048 -smp 2 -nodefaults -display none \
 -device intel-iommu,intremap=on,caching-mode=on -drive file=pc.img,format=raw,if=virtio,snapshot=on \
 -device VGA,addr=5 -device secondary-vga,addr=6 -device qemu-xhci,addr=7 \
 -kernel vmlinuz -initrd initrd -append "root=/dev/vda rw console=ttyS0 systemd.mask=serial-getty@ttyS0.service $*" -serial file:/var/tmp/pc-$n.log -no-reboot
