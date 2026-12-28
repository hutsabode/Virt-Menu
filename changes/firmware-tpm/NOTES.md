# Firmware and TPM of a VM that exists

`firmware-tpm.patch` goes on 1.36.0 (next-source.tar.gz, sha256 49842a87…) with `patch -p1`. The version number is unchanged. No helper changes, no new packages, no root command.

1. **New page Details, Basics, Firmware and TPM**, the same for every VM: UEFI, UEFI with Secure Boot, BIOS, and TPM 2.0 or none. `firmware.py` has the logic without GTK, `firmware_pages.py` the page.
2. **Settings file (NVRAM):** libvirt never replaces a file that is there, and an old one has no keys, so Secure Boot would stay off. Each kind of firmware gets its own file. The earlier one is noted in the VM's XML (`<metadata>`), comes back when that firmware is chosen again, and is deleted with the VM. A clone ignores the note.
3. **Warnings:** the start of each disk is read through libvirt (raw and qcow2, no password asked). It asks first when the system was installed for the other firmware, when that is not certain, or when an encrypted disk could lock because of the TPM. An empty disk needs no question.
4. **Fault corrected:** for a disc that was not recognized as Windows 11, Virt Menu made a VM with a TPM but without Secure Boot. Both now go together, and creating a Windows 11 VM without both shows a warning.
5. **One home:** Add hardware, TPM leads to the new page (`devices.ELSEWHERE`). The advice, the boot messages, the AI's jobs and `gpu.vm_advice()` lead there too.
6. `core._folder()` is the temporary storage pool that `_delete_file()` made before, now shared. When libvirt has a pool for that folder already (virt-clone leaves one), it uses that.

Tested on Ubuntu 26.04 packages (libvirt 12.0, QEMU 10.2, OVMF 2025.11) without KVM: VMs changed back and forth, started and deleted; Secure Boot read as ON, with keys, from the settings file; the page in the real window under Xvfb.
Unit tests: 1 fails and 1 file does not load (test_identify's log test, test_report), both also without the patch. test_host.py: 2 graphics tests fail, also without the patch.
Not tested: a real Windows Setup, a real BitLocker disk, AppArmor (off in the test system), a VM on another computer.
