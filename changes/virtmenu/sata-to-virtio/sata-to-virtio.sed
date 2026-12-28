# Connects the disks and CD drives of a VM through VirtIO (its virtio-scsi controller) instead of SATA.
# QEMU's simulated SATA controller can crash the VM when it has a virtual IOMMU.
# Only the <target> lines change. Names, files, boot order and addresses stay as they are.
/<target dev=/s/bus=\(['"]\)sata\1/bus=\1scsi\1/
