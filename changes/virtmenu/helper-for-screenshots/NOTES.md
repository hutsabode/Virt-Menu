# Reading a VM's picture on the host

Copy of the Virt Menu 1.2.0 in-VM helper. The original keeps changing in Virt Menu; copy it, do not edit it here.
All code is our own; none comes from Looking Glass.

## Parts
- `helper/` : C source. `build.sh OUT.exe` (MinGW) makes the Windows one, `build-linux.sh OUT` (Zig) the Linux one.
  Built files are in `helper/bin/`. `picture.h` is the shared layout.
- `picture_memory.py` : host reader for shared memory (`Memory`).
- `link.py` : the same reader over the private network (`LinkMemory`, subclass of `Memory`).
- `guest.py` : puts the helper into a VM that is off (libguestfs) or through the guest agent. Imports Virt Menu modules
  (`gpu`, `drivers`), so take what you need. Never write to the disk of a VM that is on.

## Two ways the picture arrives
1. Shared memory (ivshmem): a file such as `/dev/shm/virtmenu-lg-<first 8 of uuid>`. Used by Ubuntu 26.04 VMs.
2. Private network: Windows 11 no longer accepts the ivshmem driver, so the helper connects out over TCP to
   10.213.77.1, port 47800 + NN, from the network card with MAC 52:54:00:76:6d:NN on libvirt network `virtmenu-picture`.
   Only one program can listen on that port, so a separate program cannot do so while Virt Menu shows the VM.

## Taking one still
    m = Memory(path, look_only=True)      # look_only: writes nothing, safe while Virt Menu is open
Read `m.state()`; the picture is BGRA, `width*4` bytes a row, slot `latest`, at `PIC_FRAMES_AT + latest * slot size`
(`m.frame(w, h, index)`). The helper only copies while a host is there: `host_beat` must keep changing
(`Memory` without look_only does that with `tick()`, call it every 100 ms or so). To avoid tearing, set `reading`
to slot + 1 while you copy, or with look_only check that `seq` moved on by less than 2 during the copy.
On Windows the mouse pointer is separate (`m.cursor()`); on Linux it is already in the picture.
Only one program may be the active reader.

## Tested
Windows helper under Wine only, by both ways. Linux helper in an Ubuntu 26.04 VM with Weston and virtio-gpu.
Not tested: real Windows 11, real NVIDIA or AMD cards.
Without a GPU passed through, a still of SPICE/VNC screens needs no helper: libvirt `virDomainScreenshot`.
