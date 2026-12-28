#!/bin/bash
# Moves the disk and CD drive of your two Ubuntu VMs from SATA to VirtIO, because
# QEMU's SATA crashes a VM that has a virtual IOMMU. Needs no other file.
#   sudo bash fix-ubuntu-vms.sh         change them
#   sudo bash fix-ubuntu-vms.sh undo    put them back as they were
VMS=("ubuntu-studio-26.04" "ubuntu-studio-26.04-NVIDIA")
KEEP=/var/lib/fix-ubuntu-vms
export LC_ALL=C LIBVIRT_DEFAULT_URI=qemu:///system
if [ "$(id -u)" != 0 ]; then echo "Start it like this:  sudo bash $0 $*"; exit 1; fi
if [ -n "$1" ] && [ "$1" != undo ]; then echo "Only the word undo can follow. Nothing was changed."; exit 1; fi
mkdir -p "$KEEP" && chmod 700 "$KEEP" || exit 1
new=$(mktemp) || exit 1
trap 'rm -f "$new"' EXIT
bad=0
problem() { echo "  PROBLEM: $*"; bad=1; }

for vm in "${VMS[@]}"; do
  echo "$vm"
  if ! state=$(virsh domstate "$vm" 2>&1); then problem "$state"; continue; fi
  state=$(echo "$state" | head -n 1)
  if [ "$state" != "shut off" ] && [ "$state" != "crashed" ]; then problem "it is $state. Shut it down, then run this again."; continue; fi
  copy="$KEEP/$vm.xml"
  if [ "$1" = undo ]; then
    if [ ! -s "$copy" ]; then echo "  This script did not change it."; continue; fi
    if said=$(virsh define "$copy" 2>&1); then mv "$copy" "$copy.used"; echo "  OK: it is as it was before."; else problem "$said"; fi
    continue
  fi
  if ! virsh dumpxml --inactive --security-info "$vm" > "$new" 2>&1; then problem "$(cat "$new")"; continue; fi
  if ! grep -q "<target .*bus=.sata" "$new"; then echo "  OK: nothing on SATA, so nothing to do."; continue; fi
  if ! grep -q "<controller type=.scsi. index=.0. model=.virtio-scsi" "$new"; then problem "it has no VirtIO SCSI controller. Use Virt Menu 1.8.4 for it."; continue; fi
  if ! cp "$new" "$copy"; then problem "no copy could be made, so nothing was changed."; continue; fi
  sed -i "/<target /s/bus=\(['\"]\)sata\1/bus=\1scsi\1/" "$new"
  if ! said=$(virsh define --validate "$new" 2>&1); then problem "$said"; continue; fi
  if virsh dumpxml --inactive "$vm" | grep -q "<target .*bus=.sata"; then problem "the change was not kept."; else echo "  OK: moved to VirtIO."; fi
done

echo
if [ "$bad" = 0 ]; then echo "All done."; else echo "Something went wrong. Please send everything above."; fi
exit "$bad"
