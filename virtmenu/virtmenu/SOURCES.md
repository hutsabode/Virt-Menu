# Sources

Where virtual-virtman's compendium of motherboards, graphics cards and guest systems comes from. Updated 2026-12-22.

## Places where people share their experience

These have lasted for years and still get new posts or data. We opened each of them in December 2026.

- [Level1Techs forum, Virtualization](https://forum.level1techs.com/c/software/vfio/132): the best place for passthrough at home. Boards, IOMMU groups and reset trouble, card by card.
- [Proxmox forum, threads about VFIO](https://forum.proxmox.com/tags/vfio/): many solved cases with full logs. Proxmox uses the same KVM and QEMU as Ubuntu, but its commands differ.
- [Unraid forum, VM Engine (KVM)](https://forums.unraid.net/forum/51-vm-engine-kvm/): home servers with gaming VMs, video BIOS files and USB controllers.
- [Linux Hardware Database](https://linux-hardware.org/): records of real computers running Linux. Look up a board or device by its ID.

Older, but still worth reading:

- [VFIO tips and tricks](https://vfio.blogspot.com/): the blog of Alex Williamson, who writes about assigning devices with VFIO. The last post is from 2016. It explains how groups work.

Well known, but we could not open them from here to check:

- [Arch Linux wiki: PCI passthrough via OVMF](https://wiki.archlinux.org/title/PCI_passthrough_via_OVMF)
- [Reddit: r/VFIO](https://www.reddit.com/r/VFIO/)

## Bibliography

### Manuals from board makers

1. ASRock B550 Rock WiFi BIOS guide. <https://download.asrock.com/Manual/Software/B550%20Rock%20WiFi/Software_BIOS%20Setup%20Guide_English.pdf>
2. ASRock B560M-HDV manual. <https://www.manualowl.com/m/ASRock/B560M-HDV/Manual/636336?page=65>
3. ASRock Intel 800 series BIOS guide. <https://download.asrock.com/Manual/Software/Intel%20B860/Software_BIOS%20Setup%20Guide_English.pdf>
4. ASUS AMD 800 series BIOS manual. <https://dlcdnets.asus.com/pub/ASUS/mb/13MANUAL/E25269_AMD_800_Series_BIOS_manual_EM_WEB.pdf>
5. ASUS ROG STRIX B550-I BIOS manual. <https://dlcdnets.asus.com/pub/ASUS/mb/SocketAM4/ROG_STRIX_B550-I_GAMING/E17670_ROG_STRIX_B550-I_BIOS_manual_EM_WEB.pdf>
6. ASUS ROG STRIX B760 series BIOS manual. <https://dlcdnets.asus.com/pub/ASUS/mb/LGA1700/ROG_STRIX_B760-I_GAMING_WIFI/E21631_ROG_STRIX_B760_series_BIOS_EM_WEB.pdf>
7. ASUS ROG STRIX X670E-F BIOS manual. <https://www.manualowl.com/m/Asus/ROG-STRIX-X670E-F-GAMING-WIFI/Manual/683433?page=46>
8. Gigabyte AMD 800 series BIOS manual. <https://download.gigabyte.com/FileList/Manual/mb_manual_amd800-bios_e_0822.pdf>
9. Gigabyte AMD AM4 BIOS manual (older menu layout). <https://www.gigabyte.com/FileUpload/Global/WebPage/940/images/AMD-AM4-BIOS_e.pdf>
10. Gigabyte AMD X670/B650 BIOS manual. <https://download.gigabyte.com/FileList/Manual/mb_manual_amd600series-bios_e_261019.pdf>
11. Gigabyte B550/A520 BIOS manual. <https://www.gigabyte.com/FileUpload/Global/WebPage/954/images/B550_A520%20BIOS_e_Web.pdf>
12. Gigabyte Intel 700 series BIOS manual. <https://download.gigabyte.com/FileList/Manual/mb_manual_intel700-X-bios_e.pdf>
13. Gigabyte Intel 800 series BIOS manual. <https://download.gigabyte.com/FileList/Manual/mb_manual_intel800-bios_e.pdf>
14. MSI AMD 800 series BIOS guide. <https://download-2.msi.com/archive/mnu_exe/mb/AMDAM5800BIOS_English.pdf>
15. MSI AMD AM5 BIOS guide. <https://download-2.msi.com/archive/mnu_exe/mb/AMDAM5BIOS.pdf>
16. MSI AMD X570/B550 BIOS guide. <https://download-2.msi.com/archive/mnu_exe/mb/AMDX570BIOS.pdf>
17. MSI Intel 600 series BIOS guide. <https://download-2.msi.com/archive/mnu_exe/mb/Intel600BIOS.pdf>
18. MSI Intel 800 series BIOS guide. <https://download-2.msi.com/archive/mnu_exe/mb/Intel800BIOS_English.pdf>

### Notices from makers of systems and hardware

19. CERT VU#382314: IOMMU not set up early enough. <https://kb.cert.org/vuls/id/382314> Used for: The maker has a BIOS update for the IOMMU.
20. docs.kernel.org/gpu/amdgpu/driver-misc.html. <https://docs.kernel.org/gpu/amdgpu/driver-misc.html>
21. documentation.ubuntu.com/release-notes/26.04. <https://documentation.ubuntu.com/release-notes/26.04/>
22. Gigabyte security notice 2338. <https://www.gigabyte.com/Support/Security/2338> Used for: The maker has a BIOS update for the IOMMU.
23. learn.microsoft.com/windows-hardware/design/minimum/supported/windows-11-supported-amd-processors. <https://learn.microsoft.com/windows-hardware/design/minimum/supported/windows-11-supported-amd-processors>
24. learn.microsoft.com/windows-hardware/design/minimum/supported/windows-11-supported-intel-processors. <https://learn.microsoft.com/windows-hardware/design/minimum/supported/windows-11-supported-intel-processors>
25. Microsoft: Windows 11 requirements. <https://learn.microsoft.com/windows/whats-new/windows-11-requirements> Used for: Windows 11 needs a TPM and Secure Boot.
26. support.apple.com/105113. <https://support.apple.com/105113>
27. support.apple.com/120282. <https://support.apple.com/120282>
28. support.apple.com/122867. <https://support.apple.com/122867>
29. www.amd.com/en/support. <https://www.amd.com/en/support>

### Linux kernel: source, bugs and mailing lists

30. Linux kernel bug 203957. <https://bugzilla.kernel.org/show_bug.cgi?id=203957> Used for: A 2019 BIOS update broke passthrough.
31. Linux kernel bug 204975. <https://bugzilla.kernel.org/show_bug.cgi?id=204975> Used for: A 2019 BIOS update broke passthrough.
32. Linux kernel list: passthrough blocked by AMD firmware tables. <https://lkml.iu.edu/hypermail/linux/kernel/2603.3/10600.html> Used for: The BIOS blocks passthrough of any card.
33. Linux kernel list: replies to that patch. <https://ratatoskr.run/linux-iommu/2026/03/3486858/t> Used for: The BIOS blocks passthrough of any card.
34. Linux kernel list: RTX 50 function reset. <https://ratatoskr.run/lkml/2026/04/3515801/t> Used for: The card can hang the whole computer.
35. Linux kernel: quirk for broken interrupt remapping on 55xx. <https://lore.kernel.org/all/513D340E.5030908@redhat.com/T/> Used for: Interrupt protection is broken in this chipset.
36. Linux source: iommu.c. <https://github.com/torvalds/linux/blob/master/drivers/iommu/iommu.c> Used for: The BIOS blocks this device.
37. Linux source: iommufd/device.c. <https://github.com/torvalds/linux/blob/master/drivers/iommu/iommufd/device.c> Used for: Interrupts cannot be kept apart.
38. Linux source: pci.c. <https://github.com/torvalds/linux/blob/master/drivers/pci/pci.c> Used for: The card does not wake up.
39. Linux source: rom.c. <https://github.com/torvalds/linux/blob/master/drivers/pci/rom.c> Used for: The card's video BIOS cannot be read.
40. Ubuntu bug 1865988: resetting AMD USB and sound locks the computer. <https://launchpad.net/bugs/1865988> Used for: The board's own USB or sound can freeze the computer.

### Source code of QEMU and libvirt

41. libvirt source: qemu_tpm.c. <https://github.com/libvirt/libvirt/blob/master/src/qemu/qemu_tpm.c> Used for: The VM's security chip did not start.
42. libvirt source: virpci.c. <https://github.com/libvirt/libvirt/blob/master/src/util/virpci.c> Used for: libvirt cannot reset the device.
43. QEMU source: container-legacy.c. <https://github.com/qemu/qemu/blob/master/hw/vfio/container-legacy.c> Used for: Something else in the card's group is still used by Ubuntu.
44. QEMU source: pci-rom.c. <https://github.com/qemu/qemu/blob/master/hw/vfio/pci-rom.c> Used for: The card's video BIOS cannot be read.
45. QEMU source: vfio/pci.c. <https://github.com/qemu/qemu/blob/master/hw/vfio/pci.c> Used for: The card does not wake up.

### Projects and guides

46. dortania.github.io/OpenCore-Install-Guide. <https://dortania.github.io/OpenCore-Install-Guide/>
47. Dortania: GPU buyer's guide for macOS. <https://dortania.github.io/GPU-Buyers-Guide/>
48. Dortania: GPU buyer's guide for macOS. <https://dortania.github.io/GPU-Buyers-Guide/modern-gpus/amd-gpu.html>
49. i915-sriov-dkms: splitting Intel graphics. <https://github.com/strongtz/i915-sriov-dkms> Used for: Built-in Intel graphics can be split between VMs.
50. KSTRL Works: the AMD reset bug by generation. <https://kstrlworks.com/blog/amd-gpu-reset-bug-vendor-reset/> Used for: The card may not start a second time; Whether it resets depends on the card's maker.
51. Nicholas Sherlock: working around the AMD reset bug. <https://www.nicksherlock.com/2020/11/working-around-the-amd-gpu-reset-bug-on-proxmox/> Used for: The card may not start a second time.
52. NVIDIA vBIOS VFIO Patcher. <https://github.com/Marvo2011/NVIDIA-vBIOS-VFIO-Patcher> Used for: The card may need its video BIOS as a file.
53. Oracle: installing VirtIO drivers during Windows setup. <https://docs.oracle.com/en/operating-systems/oracle-linux/kvm-virtio/kvm-virtio-InstallingtheOracleVirtIODriversforMicrosoftWindowsDuringMicrosoftWindowsGuestInstallation.html> Used for: Windows setup finds no disk.
54. Proxmox wiki: PCI passthrough. <https://pve.proxmox.com/wiki/PCI_Passthrough> Used for: Resizable BAR can cause Code 43; NVIDIA allows this card in a VM; The card may need its video BIOS as a file; Ubuntu's start screen still holds the card; The card's video BIOS cannot be read; Windows has no room for a card with much memory; Windows shows Code 43; Sound over HDMI crackles; Some programs crash the VM.
55. Riot Games: enabling IOMMU, by board maker. <https://support.riotgames.com/en-us/riot/support-tools/enabling-iommu>
56. StorageReview: NVIDIA allows GeForce cards in VMs. <https://www.storagereview.com/news/nvidia-enables-beta-support-for-virtualization-on-geforce-gpus> Used for: NVIDIA allows this card in a VM.
57. vendor-reset: reset fix for older Radeon cards. <https://github.com/gnif/vendor-reset> Used for: The card may not start a second time.
58. www.tomshardware.com/pc-components/gpus/nvidia-confirms-end-of-game-ready-driver-support-for-maxwell-and-pascal-gpus-affected-products-will-get-optimized-drivers-through-october-2025. <https://www.tomshardware.com/pc-components/gpus/nvidia-confirms-end-of-game-ready-driver-support-for-maxwell-and-pascal-gpus-affected-products-will-get-optimized-drivers-through-october-2025>

### Measured data

59. Linux Hardware Project: start-up logs of real computers. <https://github.com/linuxhw/Dmesg> Used for: iommu option has no effect on AMD.

### Owners' reports

60. Arch Linux forum: MSI 890FXA-GD70. <https://bbs.archlinux.org/viewtopic.php?pid=1270950> Used for: The BIOS describes the IOMMU wrongly.
61. ASRock forum: B550 Taichi ACS. <https://forum.asrock.com/topic26092.html> Used for: Only the top graphics slot is separate.
62. ASRock forum: no IOMMU setting in BIOS 3.70. <https://forum.asrock.com/topic14679.html> Used for: The IOMMU setting is missing.
63. ASRock forum: two cards on the B550M Pro4. <https://forum.asrock.com/topic25174.html> Used for: The board starts on the wrong card.
64. ASRock forum: X399 Taichi IOMMU groups. <https://forum.asrock.com/topic6523.html> Used for: First-generation Threadripper boards need a late BIOS.
65. ASRock forum: X470D4U2-2T. <https://forum.asrock.com/topic19446.html> Used for: Do not turn on DMA Protection here.
66. ASUS ROG forum: passthrough broken on PRIME X470-PRO. <https://rog-forum.asus.com/t5/other-motherboards/amd-vi-iommu-vfio-pci-passthrough-broken-on-prime-x470-pro/td-p/823094> Used for: A 2019 BIOS update broke passthrough.
67. CloudRift: NVIDIA RTX 50 reset fault. <https://labs.cloudrift.ai/research/bug-bounty-nvidia-reset-bug> Used for: The card can hang the whole computer.
68. GitHub gist: GA-990FXA-UD3 rev 4.0. <https://gist.github.com/oakwhiz/1dcec793e5f728556459> Used for: The BIOS describes the IOMMU wrongly.
69. HPE forum: device is ineligible for IOMMU domain attach. <https://community.hpe.com/t5/proliant-servers-ml-dl-sl/device-is-ineligible-for-iommu-domain-attach-due-to-platform/td-p/6751904> Used for: HP servers keep memory areas that block passthrough; The BIOS keeps memory for this device.
70. IOMMU groups of a ROG STRIX X670E-E. <https://gist.github.com/issmirnov/52ea759aff0e54e9e4b18a55a0c04485> Used for: Devices on the second chipset share one group; The built-in graphics may not start twice.
71. Level1Techs: AM5 boards and IOMMU. <https://forum.level1techs.com/t/am5-iommu-vfio-best-motherboard/189720> Used for: Devices on the second chipset share one group.
72. Level1Techs: Arc A770 passthrough. <https://forum.level1techs.com/t/make-intel-arc-a770-a750-a380-vfio-passthrough-work/191709> Used for: The card may show nothing, or crash the computer.
73. Level1Techs: Arc B580 passthrough. <https://forum.level1techs.com/t/fixed-intel-arc-b580-pcie-passthrough-issues/223070> Used for: Old QEMU versions give Code 43.
74. Level1Techs: ASRock X470 Taichi BIOS 3.60. <https://forum.level1techs.com/t/pci-quirk-on-agesa-1-0-0-3-abb/146118> Used for: A 2019 BIOS update broke passthrough.
75. Level1Techs: B550 IOMMU groups. <https://forum.level1techs.com/t/anybody-have-a-b550-board-coming-and-want-to-tell-us-the-iommu-groups/158513> Used for: Only the top graphics slot is separate.
76. Level1Techs: choosing an AM5 board for passthrough. <https://forum.level1techs.com/t/choosing-vfio-am5-mb-2025/239567> Used for: Devices on the second chipset share one group.
77. Level1Techs: MSI X570 Unify and Gigabyte X570 Master. <https://forum.level1techs.com/t/msi-meg-x570-unify-vs-gigabyte-x570-aorus-master-for-vfio/156193/13> Used for: This board has no ACS setting.
78. Level1Techs: RTX 50 reset fault by card. <https://forum.level1techs.com/t/do-your-rtx-5090-or-general-rtx-50-series-has-reset-bug-in-vm-passthrough/228549> Used for: The card can hang the whole computer.
79. Level1Techs: RX 6700 XT reset bug. <https://forum.level1techs.com/t/6700xt-reset-bug/181814> Used for: This card usually resets well; Whether it resets depends on the card's maker.
80. Level1Techs: RX 9070 XT on recent kernels. <https://forum.level1techs.com/t/9070xt-passthrough-on-latest-kernels-improvements/252915> Used for: The card may not reset after Windows shuts down.
81. Level1Techs: the state of RX 7000 passthrough. <https://forum.level1techs.com/t/the-state-of-amd-rx-7000-series-vfio-passthrough-april-2024/210242> Used for: Starting the VM twice is unreliable.
82. Level1Techs: USB controller passthrough restarts the computer on X670E. <https://forum.level1techs.com/t/passing-usb-controller-with-connected-usb3-device-reboots-host-on-x670e/192335> Used for: Handing over a USB controller restarts the computer.
83. Level1Techs: X399 AORUS XTREME BIOS F5j. <https://forum.level1techs.com/t/gigabyte-aorus-extreme-rev-1-0-improved-iommu-support/149384> Used for: First-generation Threadripper boards need a late BIOS.
84. Level1Techs: X670E Taichi notes. <https://forum.level1techs.com/t/ryzen-7950x-x670e-taichi-vfio-success-with-notes/189567/1> Used for: Early BIOS versions made the groups worse.
85. Level1Techs: X870E and IOMMU. <https://forum.level1techs.com/t/x870e-iommu-and-general-vfio-things/227540> Used for: Devices on the second chipset share one group.
86. Proxmox forum: AM4 boards with good IOMMU groups. <https://forum.proxmox.com/threads/trying-to-find-an-am4-motherboard-with-good-iommu-groups.175555/post-814589> Used for: Only the top graphics slot is separate.
87. Proxmox forum: ASUS TUF B550-Plus IOMMU groups. <https://forum.proxmox.com/goto/post?id=374392> Used for: Only the top graphics slot is separate.
88. Proxmox forum: BAR 1 can't reserve. <https://forum.proxmox.com/threads/dual-gpu-one-passes-through-other-fails-with-bar-1-cant-reserve.113404/> Used for: Ubuntu's start screen still holds the card.
89. Proxmox forum: firmware asks for a 1:1 IOMMU mapping. <https://forum.proxmox.com/threads/vfio-firmware-has-requested-this-device-have-a-1-1-iommu-mapping.184799/> Used for: The BIOS blocks passthrough of any card.
90. Proxmox forum: GTX 1660 Super passthrough. <https://forum.proxmox.com/threads/nvidia-gtx-1660-super-gpu-passthrough-to-win10-vm.65019/> Used for: The card has four parts.
91. Proxmox forum: JGINYUE X99. <https://forum.proxmox.com/threads/iommu-issues.172046/> Used for: The BIOS has no VT-d setting.
92. Proxmox forum: ProArt X870E and X670E. <https://forum.proxmox.com/posts/806887> Used for: Resizable BAR can stop the VM's card.
93. Proxmox forum: Radeon 6800 XT and beyond. <https://forum.proxmox.com/threads/gpu-passthrough-radeon-6800xt-and-beyond.86932/> Used for: Pass the graphics part, not the bridges; Resizable BAR can cause Code 43.
94. Proxmox forum: RTX 3090 fixed by turning Resizable BAR off. <https://forum.proxmox.com/threads/120677> Used for: Resizable BAR can stop the VM's card.
95. Proxmox forum: RTX 50 reset fault. <https://forum.proxmox.com/threads/passthrough-rtx-6000-5090-cpu-soft-bug-lockup-d3cold-to-d0-after-guest-shutdown.168424/latest> Used for: The card can hang the whole computer.
96. Proxmox forum: RTX 5090 drops to x8 on ASUS X870E. <https://forum.proxmox.com/posts/873361/> Used for: An RTX 5090 drops to half its slot speed.
97. Proxmox forum: Ryzen 9000 built-in graphics on X870E. <https://forum.proxmox.com/threads/solved-proxmox-8-3-5-kernel-6-11-11-1-unable-to-passthrough-amd-igpu-ryzen-7-9800x3d-granite-ridge-on-x870e-mobo.163873/> Used for: The built-in graphics may not start twice.
98. Proxmox forum: Windows is slow with processor type host. <https://forum.proxmox.com/goto/post?id=779868> Used for: Windows is slow with the processor type host.
99. Qubes OS forum: B450M Pro4. <https://forum.qubes-os.org/t/iommu-settings-for-asrock-b450m-pro4-r2-0/29505> Used for: The IOMMU setting is missing.
100. Reddit r/VFIO: B550 boards. <https://lr.eu.psf.lt/r/VFIO/comments/1b3rl5z/gpu_passthrough_with_b550_any_motherboard> Used for: The board starts on the wrong card.
101. Tom's Hardware: Z390 I AORUS PRO WIFI ignores the setting. <https://forums.tomshardware.com/threads/initial-graphic-output-setting-is-ignored-on-gigabyte-z390-i-aorus-pro-wifi.3684662> Used for: The board starts on the wrong card.
102. Unraid forum: ASRock X570 Taichi. <https://forums.unraid.net/topic/87547-asrock-x570-taichi-has-no-options-to-passthrough-any-pcie-devices-in-vm-creation-wrong-bios-settings-help/> Used for: IOMMU on Auto means off.
103. Unraid forum: ASRock Z490 Taichi. <https://forums.unraid.net/topic/102247-asrock-z490-taichi-iommu-groups-and-bios-settings/> Used for: Both graphics cards share one group.
104. Unraid forum: device stuck in D3. <https://forums.unraid.net/topic/61190-vfio-unable-to-power-on-device-stuck-in-d3-gpu-passthrough-issue/> Used for: A 2019 BIOS update broke passthrough.
105. Unraid forum: Gigabyte X570 AORUS. <https://forums.unraid.net/topic/85374-gigabyte-x570-aorus-elite-pro-wifi-ultra-tips-tricks/> Used for: Two more settings separate the groups.
106. Unraid forum: RTX 3060 stays black in an Ubuntu VM. <https://forums.unraid.net/topic/200164-solved-nvidia-gpu-passthrough-to-ubuntulinux-vm-black-screen-despite-nvidia-smi-working-gsp-firmware-issue/> Used for: The screen goes black when NVIDIA's driver loads.
107. Unraid forum: TRX40 boards. <https://forums.unraid.net/topic/85811-trx40-motherboards/page/2/> Used for: The board's sound cannot go to a VM.
108. Unraid forum: X399 DESIGNARE EX. <https://forums.unraid.net/topic/70887-gigabyte-x399-designare-ex-threadripper/> Used for: First-generation Threadripper boards need a late BIOS.
109. vendor-reset issue 41: RX 6000 cards. <https://github.com/gnif/vendor-reset/issues/41> Used for: This card usually resets well; Whether it resets depends on the card's maker.
110. vfio-users list: Intel 55x0 chipset and VT-d. <https://listman.redhat.com/archives/vfio-users/2016-March/001962.html> Used for: Interrupt protection is broken in this chipset.
111. vfio-users list: Z170X IOMMU groups. <https://listman.redhat.com/archives/vfio-users/2016-September/003068.html> Used for: Chipset slots share one group.

The start-up logs come from [linuxhw/Dmesg](https://github.com/linuxhw/Dmesg) by the Linux Hardware Project, licence CC-BY-4.0, snapshot of January 2025. virtual-virtman holds counts made from them, not the logs.
