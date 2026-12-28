# Virt Menu

A shell like virt-manager that runs over top of kvm virtual machines that displays the screen directly from the passthru GPU so that there is very little lag. This shell can be closed and opened without affecting running virtual machines. It allows you assign a virtual machines to any one of your monitors and even works with meshcentral, so you may organize for best effect. It allows usb devices to be installed on the fly and in the creation process. It attempt to streamline the creation of Virtual machine, especially those with GPU passthru. It contains a small AI model that will attempt to point out anything you are doing wrong and displays warnings and notes about your hardware. An attempt to automate a program like barrier and deskflow is configured when you use the program to install deskflow. It works with deskflow machines on your network so you may easily share mouse and keyboard between any computer with deskflow or barrier installed. All modification to system files are presented to the user for approval before being written. It should be noted that a vague familiarity with qemu/kvm is required to use it.

Intel computers: Virt Menu is written for both AMD and Intel processors, but it has not been tested on an Intel computer yet. Reports are welcome.

The rest of the text below is a discription in detail of exactly what the program does written by Claude.


A virtual machine manager for Ubuntu 26.04. The display area is below the back arrow and resizes
with the window. Beside it is the hardware of the chosen VM, and at the far edge the list of your VMs (**Computer > Virt Menu itself > Layout** mirrors the window, for example for left-handed use).
It opens with the list of your virtual machines.

The buttons above the display switch one VM between **Direct Access**, **QEMU Screen**, **RDP**, **SPICE**, **VNC**,
and **Terminal**. In the same row, **Full screen** enlarges the display. Its arrow chooses which of the VM's screens you see. **Send Key**, below the picture, sends the VM a key that Ubuntu would keep for itself.
Below the display are the button for the helper, **More** (scaling, a screenshot, the XML, and turning displays on or off), and what there is to know. The display comes first:
it always has the area of a 1920 x 1080 screen, whatever resolution the VM uses, and text only gets the room that is left. In a low window, **More and notes** at the bottom brings it up.

A click on a VM that runs opens the fastest display that works, in this order: Direct Access (the picture of the graphics card that the
VM owns), or QEMU Screen for a VM without a card of its own, then RDP, SPICE, VNC. A display that isn't set up or doesn't answer yet is skipped, so you also see the VM while it starts.
Each VM's VNC has a port of its own, counted up from 5900, which only this computer can reach. That port has the virtual screen.

**QEMU Screen** takes the picture straight from QEMU, the program that runs the VM and draws its virtual screen. So you see the VM from the moment it gets power: its BIOS, the boot
menu, an installer, and every error. Mouse and keyboard work there, too. It needs nothing inside the VM: no helper, no RDP, and SPICE and VNC can both be off. Every VM with a virtual screen has it.

- When you start a VM in Virt Menu, its definition gets one line for this, `<graphics type="dbus" p2p="yes"/>`, also when it has a graphics card of its own. It opens no port. To do
  without it for one VM, press **Single pictures only…** under **Turn on or off, set up**, and Virt Menu does not add it again.
- A VM that started without that line, and one on another computer, shows as single pictures, a few each second. They are smooth from the next start on this computer.
- A VM without a graphics card of its own opens with it. One with a card opens with Direct Access, and QEMU Screen shows its virtual screen beside that, just as smoothly.
- What a VM draws on its own card never passes through QEMU. So a VM with a card and no virtual screen has no picture here, and the page says so. **Add a virtual screen…** gives it one from its next
  start. The VM then has two monitors, and Windows may put its desktop on either. The page tells how to choose the main one.
- In Arrange, too, a VM without a card comes straight from QEMU, on as many monitors as you like, also on monitors at another VM's card. Only the VM that owns such a card needs the helper.
- Sound and copy and paste of pictures come over SPICE beside it, while the VM has SPICE. The helper still adds copy and paste of text, and the shared mouse and keyboard.
- Before the VM's system runs, the VM's mouse can't tell places. A click into the picture then holds the mouse, and Ctrl+Alt lets it go.

**RDP and VNC show the VM's main screen**, also when that is on a graphics card of its own:

- **VNC** shows the virtual screen while the VM starts, and changes to the main screen by itself a few seconds after the VM's system runs. It follows when you make another screen the main one.
  It needs Direct Access to be set up, and nothing else in the VM: no guest agent. Both screens are ordinary VNC servers (RFC 6143), so any VNC viewer on this computer can open them, too.
  Their addresses are under **More**, **Turn displays on or off…**. As with every VM's VNC, there is no password, and other computers can't reach them.
  SPICE is QEMU's own server and shows the virtual screen.
- **RDP in Ubuntu** shares the main screen of whoever is signed in on the VM's own screen. Ubuntu does not share a locked screen or the sign-in, so use VNC to unlock it or to sign in.
- **RDP in Windows Pro** moves your desktop with its task bar to one screen in this window, and locks the VM's own screens meanwhile.

The column about the chosen VM has all of them in one place. **Turn on or off, set up** there turns SPICE, VNC and RDP on or off and sets up Direct Access.
RDP comes from the system in the VM. Virt Menu can turn it on in Windows Pro and in Ubuntu with GNOME, if the VM has the guest agent. Windows Home has no RDP.
The virtual screen can be turned off, so that the VM uses only its card, and comes back as it was.
While it is on, it shows the start of the VM. As soon as the card shows a picture, the VM's desktop uses only the card's screens, so that no window opens where nobody looks. To use the virtual screen as one more
screen, open the arrow beside *Full screen* and pick *The VM's desktop uses the virtual screen, too*. This needs helper 2.6.7 in the VM. It was tried in Linux VMs with GNOME, KDE and X11, but not yet in a real Windows.
The VM's screen keeps its size in every display. While you look at SPICE, which can only show the virtual screen, that one repeats the picture of the card in the same size. QEMU Screen does the same.
Windows can refuse to duplicate a picture from one card to another. Then helper 2.13.0 in the VM turns the virtual screen on beside the card's monitor and draws the picture there itself. That goes on, and costs the VM a little
work, until you open Direct Access again. RDP asks the VM for the size that Direct Access showed last.
If the VM's system shows the same picture on several monitors, the arrow beside *Full screen* says so at that screen.

- Five buttons stay at the bottom of the menu: **All VMs**, **This VM**, **Networking**, **Computer** and **MeshCentral**, which has a list of its own, see [MeshCentral](#meshcentral). Virt Menu starts with **All VMs** and the first VM chosen: the left window shows the screen of the VM that has the cursor in the list, without starting it, and the keyboard stays in the list until you click the picture. **This VM** is a switch. While it is pressed, the left window has the information about that VM in place of its screen. Another click on it, **All VMs** or **Launch** brings the screen back. A click on a VM that runs always brings up its screen, whatever the left window has. With the arrow keys, or a click on a VM that is off, the AI, Networking, Computer and a new VM stay open. **Computer** has a menu of its own inside the left window. Opening a branch there closes the others.
- **Everything opens in the left window**, the one with the border: pages, screens of VMs, questions, warnings, forms and the choice of files. It has the same size and place whatever it shows, and longer pages scroll. The list of VMs and the column beside it stay as they are. Under the pages of Networking and Computer is the information about the VM that has the cursor.
- **Warnings** is a button in the row below a VM's screen, next to **Insert Deskflow CD**, and in the same place below every other page. It opens what the checks say in the left window, see [Warnings](#warnings). Its word is red when there is a problem, and orange when there is a warning or something to do.
- **Ways out:** the arrow at the top left goes back one step and names where it leads, and **Close** beside it goes straight back to the chosen VM. Esc is the arrow, except while a VM's screen has the keyboard. In a field, the first Esc only leaves the field. On a question, Esc is **Cancel**. When something that you typed or edited would be lost, Virt Menu asks first.
- **Between the list and those** are four more buttons, on every screen. **Create** makes a virtual machine, and asks on which computer when you have several connections. **Input** is the mouse and keyboard for all VMs.
  **RemoteDesktop** lists the connections you saved, and **RDP/VNC/SPICE** makes a new one.
- **AI** gives the AI the whole left side. The two columns on the right stay.
- **The list of VMs** has the oldest on top and the newest at the bottom. For VMs that were there before Virt Menu 1.23, that order is an
  estimate from their files. Right-click a VM and pick **Higher in the list** or **Lower in the list** to correct it.
- **Every list looks and works the same**: it lies in an opening of the panel, a click highlights the whole line, and the buttons for the chosen line are at its right.
- **The list of VMs** has columns for the name and the state. In a narrower list the text gets smaller, and in a very narrow one the state stands behind the name.
- **In the lists of VMs** the names are blue. A VM that runs is green on a green bar for as long as it runs. Where the highlighted line is on a running VM, it is red instead of your desktop's colour.
- **Click a VM** in the list to choose it. **Shut down**, beside Launch, asks the chosen VM's system to shut down. For this computer it asks first and names the VMs that would stop with it, and it asks for computers of MeshCentral, too. **Force off** is in the right-click menu. **Add hardware**, below the column beside the list, is for the VM that has the cursor. **Launch**, below the list or in the right-click menu, starts it if it is off and opens its screen. The column beside the list has everything about the VM that has the cursor: every way to see it, its hardware, passthrough, snapshots and tools. It follows the cursor, also with the arrow keys, which also only choose. It names the real hardware, with the cards and USB devices of this computer that the VM gets at the top. Both columns stay while you open pages from them. **Double-click** it to give it another title, which every list and page then shows instead of its name. Enter saves it, Esc leaves it as it was, and an empty title brings the name back. The name itself does not change, so this also works while the VM runs. Press Enter on a VM, or choose **This VM**, to see its screen without starting it. A VM that is off has a dark screen with **Start** in the same place and of the same size. The menu is the same for every VM.
- **The hardware** of a VM is grouped by kind: **Disks**, **Network**, **Cards and USB**, **Display and sound** and **Other devices**. Click a group for all its parts on one page, as
  **Settings** or as **XML**. Under **Disks** you see what is in each CD drive, and change or eject it, also while the VM runs.
- **Details** first shows everything the VM has now. Click a part to see what is possible, with the present choice selected and the best one starred. Its own **XML** is one tab
  away, and **Overview and XML**, under **Basics**, has the whole definition. The tab stays while you go from part to part. Changes are shown side by side before they are saved.
- **Firmware and TPM**, under **Details**, **Basics**, changes a VM that exists between UEFI, UEFI with Secure Boot and BIOS, and adds or removes a TPM 2.0. Windows 11 needs
  Secure Boot and a TPM. Virt Menu looks at the VM's disks first, only reading, and warns when the installed system would not start any more or an encrypted disk could ask for
  its recovery key. The earlier firmware keeps its settings, so you can go back to it. Secure Boot needs the Q35 chipset.
- **Right-click a VM** (or press the Menu key) to run, suspend, resume, shut down, restart, force off, clone, move, delete or edit it.
- **Delete** asks what to delete: only the definition, or the virtual disks as well. It lists each disk with its folder, type, size
  and last change, and you tick the ones to erase. Installation discs, shared disks and disks that another VM uses always stay.
  A copy of the definition is kept in `~/.local/state/virtmenu/deleted`.
- A passed-through card is listed as **Graphics Card: NVIDIA** and **Sound Card: NVIDIA**, or AMD or Intel, and only in the VM that has it.
- Channels, controllers and other parts that hardly anyone changes have a page of their own, **More hardware**.
- **Arrange** and **Set Screens** are the last two buttons there. *Arrange* opens the page *Arrange* from any other one, also while your monitors show the arrangement. *Set Screens* puts everything on the
  monitors as you arranged it, like *Show* on that page, and says there what is missing. It is lit while they show it, and a second click ends that.
  Each of this computer's monitors that shows a screen then has a bar at its upper edge. It shows for a few seconds at first, and drops down when the mouse goes to the middle of that edge. *Take it off this
  monitor* there brings back the desktop on that one monitor, while the others go on. *End all*, or F11, ends everything. The arrangement stays as it is.
  When you come from a VM's screen, *Arrange* begins with that VM: it goes on this computer's main monitor by itself, unless it is on a monitor already, which is chosen then. If something else was there, *Put … back* undoes it.
- **Kill All** and **Clear Screens** are below them. *Kill All* asks once, and then asks every running VM to shut down. What still runs after 5 minutes is forced off, which loses unsaved work in it. The
  button shows the time that is left, on every page. Click it again to stop the countdown or to force them off at once. A VM that somebody started again meanwhile is left alone, and so are paused ones.
  Virt Menu has to stay open for it, and says so when you close it. *Clear Screens* takes everything off the monitors that Virt Menu put there, also at VMs' cards, and empties the arrangement. The VMs go on
  running. *Saved arrangements* under *Arrange* has the old one as *Before Clear Screens*.
- **All VMs** says how much memory the running VMs hold. They give it back when they are shut down.
- When a VM needs more memory than is free, Virt Menu asks before it starts. It can start with less, for this time only. The VM's setting stays as it is.
- The title bar shows the version. After an update, a window that was open offers to restart as the new version.
- **Create**, below the list of All VMs, asks for a name and the system, and fills in the rest. The arrow at the top goes on.
- **Details > Disks** has every disk, drive, floppy and USB stick of the VM on one page. You put images in, swap them and take them out while the VM runs. Drives and sticks are added at its end.
- **More**, below a VM's screen, leads to the snapshots, a shared folder, the BIOS setup, and to clone, move or delete.
- **Terminal** opens a command prompt inside a running VM, also when it has no working screen. In a Linux VM with the guest agent it is a root shell.
  While a VM starts, the page waits and the terminal opens by itself. It says what is missing only when no guest agent is in the VM. A VM with an old helper gets both with
  one step: **Insert Deskflow CD** there brings the new helper and the guest agent. A Linux VM without the agent that has a sign-in on its serial port opens that instead.
  It is a page of its own where you type at the prompt. In Windows, **Get a full prompt** sets up Windows' own SSH server for this computer only. Until then each
  line runs by itself. **Bring the DOS prompt here** shows the one command that DOS needs (`ctty com1`).
- **Disk type** starts at the fastest that the VM's system has a driver for: VirtIO for Linux, BSD and Windows, IDE for DOS, SATA when the system is not known.
- **Display driver:** new VMs get virtio, also those that Virt Menu builds itself or with the AI. Systems without a driver for it keep the display that suits them, such as
  Windows 7 and older, DOS, macOS and Linux from before about 2016. Until Windows has Red Hat's driver, virtio shows a plain picture. *Add Drivers* puts the driver in.
  VMs that exist already keep their display. To change it, open the VM's **Details**, **Display and sound**, and choose another model for the video card.
- **Driver disc:** a new VM with a VirtIO disk gets a second CD drive with one disc in it: Fedora's Windows drivers 0.1.302 and the helper, both for Windows
  and Linux. Windows Setup looks for drivers there by itself. Nothing is downloaded for this. Untick it if you don't want it.
- **Text size:** Ctrl and + or - on every page, Ctrl and 0 to go back, or **Preferences**.

## Install

    sudo apt install ./virtmenu-drivers_0.1.302_all.deb ./virtmenu_1.70.0_amd64.deb

The first file holds Fedora's drivers and the helper for VMs. You need it only once, later updates are just the second file.

This also updates older versions. Looking Glass is no longer used, and its package is removed.

On Fedora:

    sudo dnf install ./virtmenu-drivers-0.1.302-1.noarch.rpm ./virtmenu-1.70.0-1.x86_64.rpm

Use `dnf`, not `rpm -i`: it fetches what Virt Menu needs from Fedora.

SELinux stays on. Fedora 45 lets the script run that hands a graphics card to a VM and takes it back. Should a system block it, the installer adds a small rule of its
own, `virtmenu`, and says so. Removing Virt Menu takes the rule out again. The first RPMs, from 1.58.0 on, turned on SELinux's switch `virt_hooks_unconfined`. That was
not needed, and updating turns it off again.

On openSUSE Tumbleweed and Leap 16:

    sudo zypper install --allow-unsigned-rpm ./virtmenu-drivers-0.1.302-1.noarch.rpm ./virtmenu-1.70.0-1.x86_64.rpm

These are the same files as for Fedora. They carry no signature, which is why zypper needs that option.

On all of them:

Log out and back in once, then open **Virt Menu** from the app list.

## Build a whole VM

**All VMs > Create** goes from a system and a name to a finished VM.

1. After the system and the name, the build screen opens with everything filled in for that system. For one that installs itself, only
   your account is left to choose. Click a part to change it, or go through them with *Next*. Each part has its XML one tab away. A warning
   sign marks what still needs you. For memory, processor and disk a star marks what fits best. **Warnings** checks
   every part of your computer against a list for the chosen system. Most entries link to their source.
2. *Create this VM* is on every step. What it still needs stands next to it, and a click goes there. It first goes through every change, one at a time and side by side: how it is now on
   the left, how it will be on the right, with the differences in colour. Approve it, edit the right side and
   approve that, or skip a system file. At the end your answers are listed. Before you agree there, nothing changes.
3. Virt Menu gets the system, installs it without questions, passes the graphics card through,
   adds the picture helper and checks that the VM answers.
4. The last page reads the finished VM back and lists every choice as the VM really has it. What differs is marked, with a button
   that leads to the place where it is set.

Ubuntu and Windows 11 install themselves. Choose *I click through the installer* under *System* to do that yourself. Other systems
always work that way: *Create this VM* starts their installer on the VM's screen.

The system you choose only sets the hardware. Any disc may go with it, for example AROS with the hardware of Windows 11. A disc that Virt Menu
cannot install by itself starts its own installer.

- What a disc holds is read from the disc, not from its name. The newest disc on this computer that holds
  the chosen system is filled in, and its name is shown. The others are listed next to it.
- What the motherboard wires together with a card is found and added by itself. When Ubuntu needs a part of it, Virt Menu says so
  and does not go on.
- **Ubuntu** is downloaded from Ubuntu, and its signature is checked. **Windows 11** needs the ISO
  file from microsoft.com. Microsoft only lets a browser download it, so Virt Menu opens the page.
- If Ubuntu's desktop is using the card, one restart frees it, and the plan says so. Open Virt Menu again
  afterwards and it carries on by itself.
- If a step fails, *Go on* repeats it and *Give up and delete it* removes the unfinished VM.
- With only one graphics card, start the VM yourself at the end, because Ubuntu's desktop closes.
- **macOS** (Intel versions) starts from what you have: a macOS VM that is here already, its XML
  file, or your own disk images. Virt Menu checks the hardware, proposes settings and passes the
  card through. It keeps everything that is in an existing VM's XML. Apple's licence allows macOS in a
  VM only on Apple computers. Virt Menu does not include or download macOS, a boot image or
  Apple's key, so those are up to you.
- The compatibility list is `/usr/lib/virtmenu/virtmenu/guests.json`. A copy in
  `~/.config/virtmenu/compat.json` is used instead of it for the check before a build.

### Hardware for the new VM

*Graphics card and hardware* lists the graphics cards and, under *Other hardware*, the drives, network cards, USB controllers and sound of this computer. It is the same for every VM.

- **Whole groups:** the motherboard wires some devices together. Such an IOMMU group can only go to a VM as a whole, so one tick takes all of it, and unticking one takes all of it back. Each line names its
  group, and below the list stands what goes along. The parts of a graphics card, such as its sound, always go with it.
- **Vital hardware:** the AI warns at once when the VM would take something that Ubuntu needs: a disk in use, the only network connection, every keyboard or mouse, a part of the chipset, or the graphics card
  of its screen. The warning comes from checks of this computer and not from the model, so it is there without a model, too. It is on the new VM's own page, under **Warnings** and on the AI's page.
- **You decide:** nothing is grey. Before something grave, Virt Menu asks *Do it anyway?*, and then does it.
- A disk that Ubuntu uses for other files is unmounted when the VM starts, and mounted again afterwards. While files on it are open, the VM does not start, and the message names the folder. With the disk
  that Ubuntu itself runs from, the computer freezes when the VM starts.
- **A VM that exists already:** *Add hardware*, *Host PCI device* has the same list, with the same groups, warnings and question. It also lists parts that few people give away, such as those of the chipset, and
  marks what the VM has. The change is shown before it is made, and a VM that runs gets the hardware at its next start. Only a single device that Ubuntu does not need is plugged in at once.
- **A VM on another computer:** *Add hardware* takes the whole group there too, but Virt Menu cannot see what that computer needs itself, so it always asks first.

### Old and unusual systems

- Choose **DOS or early Windows** or **An older system** in the list, or any other system. The entry only sets the hardware, so any disc goes with it.
- Virt Menu reads from the image how it starts (UEFI, BIOS or both) and whether it is a disc, a floppy or a USB stick. It then picks the
  firmware, the chipset and the age of the hardware. What you pick yourself stays.
- **DOS or early Windows** has BIOS, one processor, 64 MB, a 2 GiB IDE disk, a floppy drive, Cirrus graphics, a Sound Blaster 16 and an
  AMD PCnet network card, for which AMD made DOS and Windows 3.1 drivers. Virt Menu includes no DOS and no Windows. Use your own disks.
- For a set of floppies, put the images in one folder. Under **Details > Disks** a button then puts in the next one.
- **Copy files onto it** copies files from Ubuntu onto a floppy or stick. While the VM runs, Virt Menu takes it out for that and puts it back.
  New floppies and sticks are files in `~/virtmenu-media`.

### Not finished yet?

**Save for later** keeps your choices. The VM stands in the menu as "not built yet", also after a restart. When you change something and leave,
it is kept by itself. Passwords and product keys are never written down, so you type them again. The files are in `~/.local/share/virtmenu/drafts`.

### What is free now

Recommendations look at what the running VMs leave free: memory, processor threads and room on the disk. Cards and USB devices that another
VM has now are marked.

## DOSBox

DOSBox runs old DOS programs and games. It is optional, and Virt Menu does not install it. Until you say where it is, one line under **Computer** is all that shows of it.

- **Computer > DOSBox** asks where DOSBox is, such as `/usr/bin/dosbox`. A DOSBox that is installed already is offered there, and you confirm it. DOSBox, DOSBox-X and DOSBox Staging all work.
  After that, DOSBox stands among the systems of **Create**, and its machines stand in the list of VMs. **Stop using DOSBox** takes all of it out of the menus again and deletes nothing.
- **Import** takes a disk image (a floppy, a hard disk or a CD), a folder with DOS programs, or the `.conf` file of a DOSBox setup. You say what it is. Virt Menu only suggests it from the name and size.
  Images and folders are copied, unless you switch that off, so your original stays as it is. DOSBox reads plain (raw) disk images. Virt Menu tells you when one is of another kind.
- A machine starts with DOSBox's own DOS, or from the floppy or hard disk image when that has a system on it.
- The screen shows where a VM's screen shows, with full screen, Send Key and Next VM. A machine goes on when Virt Menu closes.
- **Mouse:** normally it goes in and out of the picture freely. For games that turn the view with it, choose *A click holds it* in the settings. Ctrl+Alt lets it go.
- **Settings** has the drives, the program to start, the graphics card, memory, speed, sound card and keyboard. **Whole settings file** has everything else that DOSBox knows.
- DOS has no shutting down, so **Shut down** closes DOSBox at once. Save your work in the DOS program first.
- The picture comes through Xvfb, a small program that the package recommends. Without it Virt Menu says how to install it.

## Warnings

The page behind the button **Warnings** is about the VM that has the cursor in the list, about this computer, or about the new VM that you are putting together. It lists what still needs you,
warnings, suggestions, known issues and passed checks, with a button to act on them where that is possible. It comes from fixed checks and the compendium, so it is there at once and works
without the AI. **Back** or **Close** leads back to the VM's screen.

System files that passthrough needs are worked out for your computer and shown before they are written:

- Kernel options go into `/etc/default/grub.d/90-virtmenu.cfg`. GRUB reads it together with `/etc/default/grub`, which stays as it is.
  Options that you have already are not added again, and the ones that concern passthrough are explained.
- Ubuntu leaves the VMs' graphics cards alone, by their place in the computer: `/etc/udev/rules.d/10-virtmenu-vfio.rules`, and the same goes
  into the startup image. That does the job of lines in `/etc/modules` and `/etc/initramfs-tools/modules`.
- *Undo passthrough* removes all of them together.

Virt Menu also compares what your settings intend with what is really in effect. When a card is meant for VMs (by `vfio_pci.ids`, a file in
`/etc/modprobe.d` or driverctl) and Ubuntu's driver has it anyway, Warnings says so, *Explain* tells why, and *Fix it* leads to giving the card to a VM, which fixes it for all of them.
On Ubuntu 26.04 the usual reasons are lines in `/etc/initramfs-tools/modules`, which dracut does not read, and driverctl, whose package puts
its startup rule into the wrong folder. After a restart, Warnings shows which driver each part really has.

*GPU passthrough > Driver settings* lists every file that controls drivers: what it is for, whether this computer reads it, and what each line
in it does. *Explain* behind a warning, or in the comparison, tells the full story.

Each installed kernel has its own startup image. When one is older than your settings, Warnings says so and offers to make it again. The
low-latency kernel of Ubuntu 26.04 is the normal kernel with other options, so it uses the same image.

### When the VM gets the card

- *From the start*: Ubuntu never uses the card, and the desktop never has to close. This needs one restart, and another card for Ubuntu.
- *Only while it runs*: Virt Menu takes only that card, by its place, when the VM starts, and gives it back afterwards. The desktop closes only
  when it uses the card. With a single card it stays closed while the VM runs, and it comes back even when the VM fails to start.

If you have your own libvirt hook for the VM, the comparison asks. Approve, and it is set aside until you undo the passthrough. Skip, and it stays
and does the hand-over alone. One script for all VMs is never touched.

## The AI

The button **AI** below the list of VMs opens its page. It takes questions and changes, such as "give it more memory" or "which BIOS settings
does passthrough need?". They are about the VM that has the cursor in the list. Each VM has a conversation of its own. The arrow keys in the list go from one to the next. A click on a VM that runs shows its screen, and **AI** then its conversation.
The conversations are kept until you close Virt Menu. Everything else works without the AI.

- On a VM's pages it does what you ask: it opens the right page ("the monitor stays dark", "how do I turn on RDP?"), or shows a change of memory or processors side by
  side. Nothing is saved before you approve it. In the list of all VMs, name the VM: "give win11 more memory". The AI only decides which page or change you mean.
  Every number and explanation comes from the program. It never starts, stops or deletes a VM.

- The AI runs on your computer, on the processor only, and sends nothing to the internet. It uses about 5 GiB of memory while it
  works, and gives it back after five minutes without use.
- The model comes in the package `virtmenu-ai`, together with everything that runs it. Keep that file and it is yours for good.
  Without it, Virt Menu can download the same model once, under **Preferences > AI model**. It is Qwen3.5 4B, under the Apache 2.0 licence.
- Questions about the motherboard, its BIOS or a graphics card are answered only from the compendium that comes with the program
  (**Sources** in the menu lists where it comes from). When nothing is on record, it says so.
- The program checks every answer: a VM never gets more memory or processors than you have. What you chose yourself stays.
- **Problems found** reads the messages of the kernel and of libvirt while a VM runs or is built, and lists likely fixes for known
  problems. Virt Menu has to be open for that. The AI can look at other messages too, and its answer is marked as a guess.

## Find what's wrong
Every VM has **Find what's wrong** under Tools. It is for problems that Virt Menu has no fixed answer for. Say what is wrong: the sound, the speed, the start, the picture or the network. Or type
"the sound is crackly" on the Ask line, which opens the same page.

- **Test the sound** plays a short sample by itself, first on this computer and then inside the VM: left, right, then both. You don't have to start anything in the VM. Virt Menu says whether the
  VM's sound arrives here, whether it breaks off, and whether something is muted on the way. **Only this computer** and **Only the VM** play it on one side. The VM has to be running with the
  guest agent in it, and in Windows somebody has to be signed in. Virt Menu can hear the VM when its sound goes to PipeWire. With SPICE, JACK or a sound output of the VM's own, listen yourself.
- **Listen** hears what the VM plays for 5 seconds and counts how often the sound breaks off. It hears only this VM, starts only when you press it, and deletes the recording at once.
- **Compare** lists the settings that differ from a VM that works well. The AI ticks the ones that may cause the problem. That is a guess, and it is marked as one. Without the AI you get the plain list.
- **Show the change…** copies what you ticked. You see the change before it is saved. If it did not help, **No, put them back…** on the same page undoes it.

The AI can only point at real differences, and only values that the working VM has are copied. Disks, processors and memory are shown but not copied, because they have to fit the VM.

## Sound

A VM's **Sound** page chooses how its sound reaches you: PipeWire, JACK (through PipeWire), SPICE, or not at all. Virt Menu finds out which of them
work on this computer by starting a tiny test VM for a second, and stars the one with the least lag. New VMs start with that one.
If one doesn't work, the page says why and offers the fix: starting PipeWire, or one line in a system file for JACK, which you see before it is written.
**Check this computer** also looks at this computer's own sound. Where real PulseAudio runs, it offers to put PipeWire in its place; programs made for PulseAudio
keep working, you see everything that is installed and removed first, and the same page brings PulseAudio back. Sound that already works through PipeWire is left alone.
Inside a VM, the page also offers a shorter delay: PipeWire waits about 64 thousandths of a second in a VM, and the two files Virt Menu writes make that about 16.

Virt Menu looks at the sound settings of every VM on this computer, also of those that you import or that another program made. When they may crackle, or are meant
for an account of another computer, it shows the change that corrects them and asks. If you choose **Leave it as it is**, the VM stays as it is and the question doesn't
come again. You can still correct it later: open its **Sound** page, choose PipeWire and press **Use this way**. Virt Menu never changes a VM's sound by itself.

New VMs on this computer start with PipeWire. When the sound of a VM that exists already goes another way, or nowhere, Virt Menu offers PipeWire for it, once a test VM was heard
that way. All such VMs are in one window with a tick box for each, and you see the change of each. What you untick or leave stays as it is, and the question doesn't come again unless
the VM's sound goes yet another way later. JACK is left alone, and so is a VM without a sound card: Warnings tells you when a VM has none.

PipeWire and JACK play without an open window. The VM reaches only the sound of the account that chose it, and only while that account is signed in.

## VMs that start with the computer

**All VMs** has a tick box for each VM that says whether it starts with the computer: under **Boot**, before the name. A right click on the VM has the same for one. Virt Menu says when two of them need the same disk or graphics card, because those can't run together.

**This computer** stands below the VMs in the same list. A click on it shows its own screen in the left window, like that of a VM, and **This VM** shows the information about it instead. With several monitors it is one that Virt Menu is not on. The desktop asks once which monitors Virt Menu may show. **USB devices** below it lists every device and who has it: **Add** brings one back from a VM, and **Remove** gives one to a VM that you choose. Its page, the first line in the column beside the list, leads to its hardware, storage and settings. It can also be suspended, restarted or shut down there. Virt Menu asks first and names the VMs that would stop with it.

## Backups

A backup is a copy of a whole VM in another place, best on another drive: its disks, its settings, the memory of its firmware, and its TPM. A snapshot is inside the VM's own disk and is lost together with it.
**Backups** is under **More** below every VM's screen, in the menu of a right click, and under **Details**, **Tools**. **Computer**, **Backups** has those of all VMs, also of VMs that were deleted.

- **Back up now** works while the VM runs, also with a graphics card passed through, and you can go on working in it. The copy is of the moment when it began. With a guest agent, the VM's system writes everything down first.
  Without one, the copy is like after a power cut, which today's systems get over. Closing the window does not end a backup.
- **A VM that is off can't start while its backup runs.** Launch offers to stop the backup. A backup that begins while the VM runs is never in the way.
- **Every backup is compared** with the VM's disk when it is done, unless you turn that off under **Computer**, **Backups**. It is compressed, and empty parts of a disk take no room. Each one is complete, so none needs another one.
- **Get files out…** opens a backup like a folder. Copy out single files or whole folders. Disks that are encrypted inside the VM (BitLocker, LUKS) can't be opened like that. Bring the VM back as a new one for those.
- **Bring back…** makes a new VM beside the present one, or puts the VM back as it was, also when it was deleted. The disks that it had until then stay as files unless you tick that they go. Its settings from before are kept in `~/.local/state/virtmenu`.
- **Automatic backups:** every day, every week or every 30 days for each VM, from an hour that you choose, and how many to keep. They need no open window, but you have to be signed in. What was missed, because the computer was off or the drive was not there, is made up for within an hour.
  Only automatic backups are ever deleted by themselves, and only after a newer one has worked. **Warnings** says when a VM has no backup, an old one, or one that failed.
- **Not in a backup:** snapshots, discs in CD drives, shared folders, drives behind a controller that is passed through, and memory. Each of these VMs starts from off. If a disk is encrypted by libvirt outside of the VM, its copy is not encrypted.
- **While a backup runs**, its disks can be read, but not changed, through a port that only this computer reaches. As with the VMs' VNC, there is no password, so another person who is signed in on this computer could read them in that time.
- **Without Virt Menu:** each disk is an ordinary qcow2 image, and `vm.xml` is libvirt's definition. In a terminal: `virtmenu-backup help`.

## One disk or card in two VMs

Several VMs can have the same disk, drive, graphics card or USB device in their settings, for example one installation that you start with one card or with another. They take turns.
**Two VMs that have something in common never run at the same time.** That would destroy the files on a disk, so there is no way around it, also not for a disk that is marked as shareable.

- **When you start the second one**, Virt Menu names the first one and what both have. You can shut the first one down and start this one, give this one a copy of the disk, or start it without a USB device or card.
- **The same goes for a drive that this computer itself is using**: mounted, as swap, or in an open RAID, LVM or encrypted volume. If only folders of yours are on it, **Unmount it and start** frees it.
- **It counts for every start**: also with the computer, from virsh and virt-manager, and when a saved VM or a snapshot goes on. libvirt asks Virt Menu's hook each time. Plugging a disk or device into a VM
  that runs is refused in Virt Menu, too. The one gap: if you plug a real drive in with **virsh attach-disk** or virt-manager, libvirt asks nobody.
- What nobody writes to can be in several VMs at once, such as a CD, a disk that is read only in all of them, or a common base image.
- Virt Menu asks, but leaves it to you, when the other VM is saved, or is off and its disk builds on this one. Both could be damaged later.
- **Disks**, in the hardware of a VM, says at each hard disk whether another VM uses it, too. **Give this VM a copy…** makes a full copy, which this VM uses from then on. Both can then be on at once. If their
  network cards had the same address, this VM gets a new one. Snapshots stay with the old file.

## Notes and work done

For whoever looks after several computers. Every VM, every MeshCentral computer and this computer has a page **Notes**: right-click a VM, or use **More** below its screen, or the column beside the list.

- **Client or owner** and **Good to know** are saved while you type. They also show in the information about the computer, and the search field above the MeshCentral computers finds a computer by them.
- **What was done here** is a list with a day and, if you count them, minutes. For the day, `-1` is yesterday.
- **Computer**, **Work done** has all of it: for one client or all, for a month or any time. **Copy as text** is for a message to the client, and **Save as a table** makes a CSV file for a spreadsheet.
- Work belongs to the client that the computer had when you wrote it down. If the computer goes to somebody else, the earlier work stays with the earlier client. **Rename the client** changes a name everywhere.
- What you did on a VM stays in the list when the VM is deleted.
- **Where it is:** in `~/.config/virtmenu/notebook.json`, which only your account can read. It is not encrypted. It isn't sent anywhere, the AI doesn't get it, and it isn't in a Debug report. Put this file in your own backups.

## Networks and Wi-Fi

The networks are listed as in virt-manager's Connection Details: details on the right of the list, and buttons to create, start and stop. The same
list is on a VM's **Network card** page. Below the networks for VMs come this computer's own: bridges, wired cards and **Wi-Fi**, which lists the networks in reach and connects or disconnects them. A bridge doesn't work over Wi-Fi,
so VMs use a virtual network then.

Every network has **Edit…**, **Restart** and **Remove** in the same place. Remove asks first, names the VMs that use the network, and says when this computer's own connection runs through it. For Wi-Fi it forgets the network. The changes are shown side by side before they are saved. Before a restart, Virt Menu names the VMs that run on the network, and it
plugs them in again afterwards, which libvirt itself does not do. For `br0`, other bridges and Wi-Fi it says when this computer's own connection runs through them. If the network does not come back
within 45 seconds after a change, the old settings return by themselves.

- **Wired cards:** a card that is part of a bridge shares the bridge's settings, so its buttons lead there. A card without a cable can be edited, too. The settings count once it has one.
- **Wi-Fi:** every remembered network has **Edit…**, also when it is out of reach. A new password and **Forget this network** are there as well.
- **Bridges made by hand or by a script:** NetworkManager looks after them once you have saved a change here.
- **Networks of Docker, LXD, Podman and Ubuntu's server network service:** nothing is locked. A change is made on the running network, and the page says how long it counts and how to make it last.
- **Remove on a network card** takes away the settings saved for it. The card then connects by itself.

## The network bridge br0

The first time it runs, Virt Menu makes a bridge called `br0` on the wired network connection
and asks for your password. The network stops for a few seconds. New VMs then use `br0`, so
they get an address on your home network like any other computer. If the network does not come
back through the bridge, everything is put back as it was.

- Wi-Fi cannot be bridged. Without a wired connection, VMs use the standard virtual network.
- To make or remove it later: **Virtual networks**, or `sudo virtmenu-gpu bridge create` and
  `sudo virtmenu-gpu bridge remove`.
- A bridge called `br0` that already exists is used as it is.

## GPU passthrough

1. Turn on VT-d (Intel) or IOMMU and SVM (AMD) in the BIOS setup.
2. Create a VM with UEFI and Q35, which are the defaults, and install its system.
3. Open **GPU passthrough > Automatic setup**, check the choices and press *Set up passthrough*.
   You see every file that changes, before and after, and can edit it before you approve.

- **One GPU:** the desktop closes when the VM starts and returns when it shuts down.
  The VM then gets your keyboard and mouse, or nobody could control it. Other USB devices are chosen below the VM's screen.
- **Several GPUs:** Ubuntu keeps one and leaves the others alone, so your desktop stays open when a VM takes one.
- **Nothing is reserved for a VM.** A VM takes its hardware when it starts and gives it back when it stops. That goes for cards, USB controllers, drives and all the rest. A card
  is marked *in use by* a VM only while that VM runs. Setups from older versions that reserved a card change over by themselves, without a restart.
- **Your motherboard** names your board and shows where its BIOS settings are, with the maker's menu
  names where they are known, general steps where they are not, and known problems. Each has its source.
- **One card for several VMs:** any VM can get a card that other VMs have. All of them keep it, and one of them can run at a time. When you
  start one while another is running, Virt Menu offers to shut that one down first.
  Or press *Start without the card this time*: the VM then shows its virtual screen for this one start, and its setup stays.
- **A VM that is running**, for example during an installation, can be set up as well. It gets the card the next time it starts: shut it down and press *Run*.
- **A card that counts as taken although nothing runs:** Virt Menu says what holds it, such as a process that was left behind, and offers to free it.
- **The check only warns.** What probably goes wrong is red, for example when Ubuntu would have no picture left. *Do it anyway* does it, and the warning says how to get back.
  Only what Linux itself can't do stays impossible, such as giving away the disk that Ubuntu runs from.
- **Choose hardware** lets you pick any device: cards, USB controllers, network, drives, sound.

**Changing hardware:** nothing is tied to a brand or model. Each choice remembers which
device it was, not only its slot. When a card was moved, swapped or removed, the VM does not
start and nothing is handed over. Virt Menu says what changed and fills in the new choices.
If the only graphics card left is one that a VM has, Ubuntu keeps it for its own screen.

**Cards that no setting mentions:** **Warnings** also finds a card that a VM names in its definition while Ubuntu's driver has it, and a card that Ubuntu's
desktop doesn't need, and leads to the page that gives it to a VM.

**Starting from scratch:** `clean-start.py`, in the folder `clean-start`, sets your own settings for passthrough aside and keeps copies. `sudo python3 clean-start.py aside`
takes them away, `sudo python3 /var/lib/clean-start/clean-start.py back` puts everything back. Without a word after its name it only looks.

**Cards that don't wake up:** Linux puts a card that waits for a VM into deep sleep while no VM uses it, and some cards don't come back. Every program that looks
at such a card waits up to a minute. Virt Menu itself no longer wakes cards when it lists them, and it keeps a VM's cards awake from the first time the VM starts. **Warnings** offers **Keep it awake**, one option for the driver
`vfio-pci`, which you see before it is written. It counts from the next restart. A card that is stuck already needs the power supply off for half a minute.

**A monitor that stays dark:** shut the VM down, open **Display**, *Turn on or off, set up*, and press **Reset** below "The card's own monitor stays dark". It resets the
card together with its connection to this computer, and refuses when a VM or Ubuntu uses the card or when the card no longer answers. In a terminal: `sudo virtmenu-gpu card-reset 0000:01:00.0`.

## Nested Virtualization

A VM can run Virt Menu itself and hand its graphics card on to a VM inside it. On the real computer, select the VM and open **Nested Virtualization**, or **Add hardware**, *Virtual IOMMU*.
Every VM has the same choice there: the virtual IOMMU **On** or **Off**. *Show the changes* shows them before anything is saved. For a VM that runs, they count after it is fully shut down and started again.

- **On** adds a virtual IOMMU of the Intel kind (also on AMD processors, because QEMU 10.2.1 has a fault in the AMD kind) and, if the VM lacks it, the real processor. The card's HDMI sound
  leaves the VM when it shares a group with the picture. The file `/etc/modprobe.d/virtmenu-inside.conf` lets the card's memory be cut into more pieces.
- **Off** takes the virtual IOMMU out and undoes all of that. One that Virt Menu did not add can be taken out, too. The other settings then stay as they are.
- **Disks and CD drives on SATA** can move to VirtIO or stay. QEMU 10.2.1's simulated SATA controller crashes a VM that has a virtual IOMMU. Windows starts from VirtIO only when it has used the driver before, and it gains nothing from a virtual IOMMU.
- **The old chipset i440FX** changes to Q35, because QEMU has a virtual IOMMU only there. Linux mostly takes that well, but its network card can get another name. Windows may stop with a blue screen. Virt Menu warns, and *Off* puts the old chipset back.

**The programs that fit:** Hyper-V, and possibly VirtualBox, in a Windows VM, and QEMU/KVM in a Linux VM. VirtualBox in a Windows VM needs only the real processor. It was not tried yet, and it is slower when Hyper-V is on in Windows too.

**Windows VMs:** the page looks which Windows is in the VM, and says when a release has no Hyper-V, such as a Home edition or Windows 7. The edition comes from the guest agent
while the VM runs, or from the last look into its disk under *Windows drivers*. For all others there is the choice **Hyper-V in Windows**:

- **On** gives the VM the real processor, and hides from Windows that it is virtual. Hyper-V then starts as on a real computer. Neither the virtual IOMMU nor the disks have to change for that. **Off** puts it back.
- Turn it on here first, then turn on Hyper-V in Windows. **Make a backup before that.** With some processors, Windows no longer starts once Hyper-V is on. On an AMD EPYC 7302P, Windows hung with a hidden hypervisor even without Hyper-V, since the updates of January 2026. On a Ryzen 7700 it ran. Each is a single report, and we have not tried it with a real Windows yet.
- If Windows no longer starts, shut the VM down and choose **Off**. If it still fails, open *Troubleshoot*, *Advanced options*, *Command Prompt* on its repair screen, and type `bcdedit /set {default} hypervisorlaunchtype off`. Don't reset Windows.
- **Windows updates:** with *On* selected, the page compares the exact version of Windows with a list of updates that broke Hyper-V. It says for each whether Microsoft has confirmed it, several people report it, or only one person does. *Read the Windows version* asks the guest agent, or reads the disk of a VM that is off. The page also says when an update waits for a restart.
- That list comes with each release and shows its date. *Get the newest list* reads the newest one from Virt Menu's repository on GitHub, `virtmenu/hyperv_updates.json`. Nothing about your computer is sent.
- Hyper-V in Windows 10 and 11 can't hand a graphics card on to a VM inside. Microsoft offers that only in Windows Server. Use a Linux VM for it.

The virtual IOMMU is a part of the VM's hardware, so it is added from outside. No program in the VM can do that, not even the helper. Ubuntu 26.04 inside the VM uses it by itself. Other Linux systems can need the kernel option `intel_iommu=on`. Virt Menu inside the VM says so under *Check this computer*, and adds the option when you set up passthrough there.

A VM with a virtual screen and several cards of its own keeps the one with the monitor for its desktop, and Virt Menu ticks only the others. In a VM, Virt Menu never sends you to a BIOS; it says what the computer outside has to change. This worked with a real Radeon card (Ryzen 9 7900X, Ubuntu 26.04, QEMU 10.2.1). It was not tried with an NVIDIA card yet.

## Direct Access: the card's picture in the window

Works with VMs you already have, also when the GPU was passed through with virt-manager.
The monitor on the VM's card keeps showing the picture too. Ubuntu needs a second graphics
source, such as built-in graphics. With only one GPU, the VM has it and Ubuntu has nothing
to draw the window with.

1. Shut the VM down. In Windows, hold Shift while you click *Shut down*, so that it shuts down fully.
2. Open the VM's **Direct Access** and press **Add Deskflow**.
3. Plug a monitor or a dummy plug into the VM's card, and have the card's driver in the VM.

A small helper has to run inside the VM, because the finished picture is in the card's own
memory, which the computer around the VM cannot read fast enough. Virt Menu puts the helper
in by itself, for Windows 11 and Ubuntu 26.04, and can remove it. It never writes to the
disk of a VM that is on, asleep, or encrypted. For those it offers the helper disc instead, see *By hand* below. Windows 11 often encrypts
its disk by itself.

**All Shot uses the same helper.** Install it from either program, once per VM. The other one
finds it there. It also replaces the separate helper that All Shot had before 1.2.0. Removing
it takes it away from both. In Windows it is listed as *Virt Menu and All Shot Helper*.
To check that a VM has the genuine one, run this in PowerShell in the VM and compare:

    Get-FileHash "C:\Program Files\Virt Menu Helper\virtmenu-helper.exe"
    10A143A3A96C958AD16F0BD66427EF1F166134C9C189EC4A44E1FEF07E0E3C3A

It has no paid signature, so Windows may warn about it.

- **How the picture travels:** Ubuntu VMs use memory that the VM and the window share.
  Windows 11 no longer accepts the driver this needs
  ([Microsoft's policy](https://support.microsoft.com/en-us/windows/hardware/drivers/the-windows-driver-policy)),
  so there it goes over a private network that ends inside your computer. VMs with Secure Boot need it as well.
  Virt Menu asks before it creates that network, `virtmenu-picture`, and says what you lose without it. There is one for all VMs,
  and All Shot uses it too. VMs that don't need it don't get it.
- **Mouse and keyboard:** click the picture and type. Scroll Lock locks the mouse into the VM
  for games, and releases it.
- **A VM with several screens:** the window opens with the VM's main screen, the one with the task bar or panel.
  The arrow on **Full screen** lets you pick another one, which then takes its place, or **All screens**: one picture of all of them,
  up to eight, placed as they stand on the VM's desktop. **Full screen** or F11 enlarges what you see, and you can also change to another
  one there. It gets as large as fits and keeps its proportions, so there can be black beside it. In the normal window there is none. The lists of your VMs and their hardware are 40 characters wide each and stay that way: a larger window gives its room to the VM's screen. Drag the border to change that. The VM's virtual screen, which SPICE shows, is one of them when the desktop in the VM uses it.
  The VM's main screen is Screen 1, but a screen on its own graphics card always comes before the simulated one, which the VM only booted on. The same list makes another one the main one,
  where the desktop has its panel and opens new windows. That changes the display settings in the VM, which keeps them. GNOME asks there whether to keep the change.
  The helper in the VM has to be 2.5.0 or newer: press **Add Deskflow** below its screen once.
  **More > Identify** (in full screen: **Identify** in the bar at the top) puts a label on each screen for five seconds: the VM's name, the number
  of the screen, its monitor, graphics card and resolution. The monitor's name needs helper 2.6.1.
  **Next VM** in the same bar goes to the next running VM, in the order of your list and round again. It begins with the VM that is highlighted in the list, if another one shows, and the highlight goes along. So do the Pause key, a click with the wheel, and
  Ctrl+F11, in full screen and in the window. Another key, and a tick box that gives the wheel's click back to the VMs: **Computer > Virt Menu itself > Next VM**. After the last VM comes this computer itself: its own screen shows in the window, like that of a VM. The desktop asks once which monitors Virt Menu may show.
  With several monitors it is one that Virt Menu is not on, or the picture would contain itself again and again. The arrow beside **Full screen** chooses another one. It is there to look at: clicks and keys in it do nothing.
  In full screen, the monitor's own desktop comes back in its place, and the same key there leads on to the first VM. For that, the key and Ctrl+F11 are shortcuts of GNOME while Virt Menu runs and isn't in front. A tick box on the same page
  leaves this computer out.
  While VMs fill monitors in windows of their own, such as on a second monitor, the same keys, the wheel and **Next** in the bar there go through the running VMs on a monitor that no VM has under **Arrange**. A VM that
  has a monitor of its own there is left out. If every monitor has a VM, the others show where the key was pressed, one after the other, and then that monitor's own VM comes back.
  A second tick box there takes the click with the wheel on this computer's desktop, too, while Virt Menu runs but isn't in front. Other programs then don't get
  that click, but moving, scrolling and the other buttons never pass through Virt Menu. A small service (`virtmenu-wheel`) does it, so the first time asks for your
  password. `sudo virtmenu-gpu wheel off` removes the service.
  VMs that have no screen to show, for example because their displays are off, are passed over.
  **Screenshot** in the same bar (in the window: **More > Take a screenshot**) saves what you see as a file in your Pictures folder, without the bar,
  and copies it, so that you can paste it. It works with every display.
  The arrangement comes from the display settings in the VM, and follows when you change it there. In a Linux VM whose desktop is neither
  GNOME nor KDE Plasma, the pointer hops around for a moment instead, because the helper finds out where each screen sits.
- **Copy and paste** works for text with Direct Access, QEMU Screen, SPICE and VNC. Virt Menu's helper in the VM does it, or SPICE's agent if the VM has that. Copy on
  Ubuntu, click into the VM's screen and paste. The other way round, copy in the VM and click outside its screen. A VM can neither see nor change what is
  copied here while you do not work in it. **Copy and paste…** under **More** says whether it works for the VM, and what is missing if not.
- **Ctrl+V during an installation:** Windows Setup, an Ubuntu installer, a BIOS screen and a sign-in have nothing that takes copied text. As long as that is so,
  Ctrl+V in the VM's screen types the text on the VM's own keyboard, about 16 characters a second. Esc stops it. Once the helper or SPICE's agent answers in the VM,
  normal copy and paste takes over by itself. After Ctrl+C or Ctrl+X in the VM, Ctrl+V belongs to the VM until you copy something on Ubuntu again.
  Virt Menu asks first when the text has several lines, is long, or has characters that the VM's keyboard does not have. A Windows product key is typed without its dashes,
  which Setup adds. **Type the copied text…** under **More** does the same for screens where Ctrl+V means something else, and has the choice of the VM's keyboard layout.
  The text is never written to a log.
- **Add Drivers** and **Add Deskflow** are below the screen of every VM, always in the same place.
  *Add Drivers* puts Red Hat's newest virtio drivers into a Windows VM. Linux has its own. *Add Deskflow* puts Virt Menu's own helper in. It does the work of Deskflow,
  so that program itself is not installed. An older helper, or the same one, is written over without a question. Virt Menu asks only before it shuts the VM down,
  which a running VM with a guest agent does not need once it is set up, and before it creates the private network.
- **Put in a CD** is beside them. It opens the choice of files at once. The same window takes a disc out again, and offers the CD drive of your computer if it has one. It works
  while the VM runs and while it is off. A VM without a free drive gets one more, and a disc that you put in earlier is swapped. A drive that was added that way goes again when you take its disc out. The driver disc and the helper disc stay in.
- Both look at the VM's disk first. When it is empty, they say that a system has to be installed, and change nothing. When it is encrypted, *Add Deskflow* says so while the VM still runs.
- The window of *Add Drivers* also has **Insert Driver CD**, for every VM. BitLocker keeps Virt Menu from writing to a Windows disk, but the drivers can still be installed inside Windows, from the CD.
- **By hand:** if one of them fails, the window that says so has a button that inserts the disc. **Insert Deskflow CD** is also always
  below the screen, beside **Put in a CD**, and *Insert Driver CD* is under **More** and in the window of *Add Drivers*. Both are on the page **Direct Access**, too.
  Both start the VM if it is off and always lead to its screen, where the next step stands below the picture. In Windows, open the CD drive and run `virtio-win-guest-tools` or `virtmenu-helper`.
- **The Deskflow CD does the whole job of Red Hat's guest tools, too**, in one installation, if `virtmenu-drivers` is installed on your computer. In Windows, `virtmenu-helper` shows four
  ticks: the drivers, the guest agent, the SPICE tools and Virt Menu's helper. Untick what you don't want. What the VM has already, in the same or a newer version, stays. The first three are Red Hat's own packages, unchanged,
  because Windows only loads drivers that Microsoft has signed. Each has its own entry in Installed apps. In Ubuntu, `sudo sh install.sh` installs the helper, the guest agent and SPICE's agent, the last two from
  Ubuntu. To choose: `sudo sh install.sh helper agent spice`. For scripts in Windows: `virtmenu-helper.exe install /quiet /parts:drivers,agent,spice,helper`.
- *Add Drivers* puts the guest agent and the SPICE tools in with the drivers. A running VM only gets the SPICE tools, because its guest agent is what does the work.
- The shared folder driver needs [WinFsp](https://winfsp.dev) in Windows. Red Hat's guest tools don't have that either.
- The drivers are taken from the driver disc if `virtmenu-drivers` is installed, otherwise from Fedora, and the program checks who signed them.
- Other systems show on the VM's own monitor, or over SPICE, VNC or RDP.

**If you see SPICE instead of the card:** the VM may have put its desktop on the emulated screen. Turn the virtual screen off under **Display**,
then let Virt Menu restart the VM. **Warnings** tells you when the card has no driver or no monitor in the VM.

**All screens together:** Direct Access, QEMU Screen, RDP, SPICE and VNC can all be set up on one VM, and the buttons above the screen change between them at any time. The one you choose stays chosen,
also when the VM or Virt Menu starts again. Every VM shows all of these buttons. When SPICE or VNC is off, its button opens a page that turns it on, or both together. RDP comes from the system in the VM (Windows Pro, not Home), so it is not in the VM's definition. QEMU allows one SPICE and one VNC screen per VM.

## Boot messages

What a VM writes from the moment it is switched on: its BIOS first, then its system. **Boot messages** is under **Display** of every VM. Virt Menu names known problems
there with what to do, and says so at the bottom of the window when a VM meets one. The last start stays readable, also when the VM is off.

- Every VM can have it, Windows and Linux. The first time Virt Menu starts a VM without it, it asks to add what is needed to the VM's definition: a serial port that libvirt keeps.
  For a VM that starts in another way, for example with the computer, press **Keep them…** once.
- While **Direct Access** waits for the card's picture, it shows this live, as a real terminal. You can type there, mark and copy, and scroll back. It fills the window until the
  card shows something, so when a start fails, its errors stay. The old BIOS does not write text, so it shows only as a picture of the virtual screen.
- A system that writes no text shows as a picture of the virtual screen, if there is one. For a Linux VM press **Show it as text…** below it once and start the VM again. Then its
  whole start comes as text, with a sign-in at the end. Windows cannot do that: you see its BIOS, and then the card's picture.
- **Start into BIOS setup** is on that page and in the menu that a right-click on a VM opens. It starts the VM, or resets one that runs after asking, and presses F2 for you until
  the setup is open. It shows in the window, also when the VM has a graphics card of its own, and the arrow keys, Enter and Esc work there. VMs with the old BIOS have no setup.
- **Type here** opens the same as a text console, for example for the BIOS setup or an emergency prompt.
- **Linux:** the helper (2.2.0) now starts early, before the desktop and the network. It writes down what fails and says at the end how the start went. **Set up in the VM…**
  also lets the kernel report errors from its first moment, for a start that ends before the helper. It adds one line to the VM's GRUB settings, and the VM then shows
  text instead of a logo while it starts. In the VM: `sudo virtmenu-helper bootlog on` or `off`.
- **Windows** writes nothing there while it starts, and no program of ours can run that early. You see the BIOS. **Ask the system** reads afterwards what Windows noted about its last
  starts, blue screens included. It needs the guest agent.
- The files are `/var/log/libvirt/virtmenu-boot-….log`. The group libvirt can read them. What you type in the VM's terminal is in them too, until the next start.

## Mouse and keyboard

Use this computer's mouse and keyboard on the VM's own monitor, as if it stood next to Ubuntu's. This replaces Deskflow for VMs on this computer.
Open the VM's **Mouse and keyboard**, press **Add Deskflow**, then **Open the grid** and drag it into place. Virt Menu puts its helper into the VM and gives the VM a card on the private
network, without a restart if it can. A small program (`virtmenu-share`) then runs in the background after every sign-in, also without Virt Menu's window.

- Ubuntu's desktop asks at every start, so after each sign-in and each update of Virt Menu. Turn on the switch in its window, then click *Share*. GNOME 50 cannot
  remember the answer. Tick *Start without Ubuntu's question*, and Virt Menu takes the mouse from GNOME directly. That changes no setting of Ubuntu. If GNOME does
  not offer it, for example after an upgrade, the question comes back.
- While Virt Menu shows a VM in full screen, the edges of all monitors stay closed, and the keyboard stays with the VM. Press F11 first to go to another screen of the grid. Only
  the monitors that you put in place under *Arrange* can be reached in full screen, too.
- The corners of your screens stay closed as well, about 90 pixels from each end. The buttons of a large window are there.
- The edge of full screen: the arrow beside *Full screen* lets you choose what the mouse does at the left, right or lower edge when the VM has another screen there. It stays, it goes on
  to a real monitor at the VM's card, or this monitor shows the VM's next screen. From the VM's own monitor the mouse comes back the same way, or with *Scroll Lock*. The upper edge is always the bar's.
- Full screen as if the VM ran on this computer: the same arrow has a choice with that name. Virt Menu looks at the real monitors of this computer and how they stand, puts the VM's main
  screen on your main monitor, and each other one where it fits best. With Direct Access and helper 2.9.0 in the VM, the VM's desktop is arranged like your monitors, too, until full
  screen ends. A monitor at the VM's own card keeps its place beside them, and the mouse goes on to it. Tried with KDE and GNOME, but not yet in a real Windows.
- Arrange: press *Arrange* below the list of VMs, or choose *Arrange* in the arrow beside *Full screen*. Both open the same page, on every click. Above are all your monitors on a grid, and below is everything that they can
  show: the screens of every VM, and MeshCentral computers. Drag a screen onto a monitor, or click the screen and then the monitor. *Show* puts all of it in full screen at once. The keyboard
  follows the mouse from one to the other. *F11* ends it, and so does the bar at the middle of each upper edge. This computer's own monitors stand as in its display settings, and follow when those
  change. You can drag them in the first step, too: the display settings then change to match, and GNOME asks whether to keep that. Monitors at a card that a VM has wait beside the grid until you drag them to their place once. They appear while that VM runs with the helper, and stay on the page afterwards. With
  helper 2.9.0, Virt Menu knows them by their serial number, so one with cables to both counts once. Another VM's screen gets to such a monitor through the VM that has the card, which could see
  it. The page says so when you put a screen there. A MeshCentral computer can go there, too. Its keys then go by their place on
  the keyboard. RDP doesn't work on this page yet.
- The mouse on all monitors: a VM's monitor that was put in place there is reached like one of this computer's. Push the mouse over the edge where it stands, and it goes on at the same height,
  with the keyboard, and on to the next VM's monitor or back. This works without full screen, and while a VM or the arranged screens fill
  your monitors. Putting the monitor in place is enough: a VM with the helper then gets its square under *All VMs*, *Input* by itself. The delay and
  double tap chosen there don't count between these monitors. *Super+Shift+Escape* always brings the mouse back. A tick box on the page turns it off.
- Two steps: when a monitor at a VM's card has no place yet, both pages first ask where your monitors stand. Each one says which graphics card it is on, and *Number the monitors* puts a
  large number on every one for a few seconds. *2. Screens* leads on to the screens. The places are kept, so the first step only opens by itself for a monitor that is new. The buttons *1. Layout* and *2. Screens* are always there, and the menu beside *Full screen* and the bar of the arranged screens lead to the layout, too. *Clear the layout* starts it from scratch, and *Bring the layout back* undoes that.
- Cards for VMs: the first step lists every graphics card that is hidden from this computer or that a VM has, with what is known about its monitors and what is missing. Each gets a monitor to
  drag even while its VM is off. A monitor with cables to both this computer and a VM's card is there once. If you have two of the same kind, click it and press *There are two of this kind*.
- Each screen is there once: a screen that you put on a monitor leaves the list below. Drag it from monitor to monitor to move it. To clear one monitor, right-click it, press *Delete* or *Clear
  this monitor*, or drag the screen off the grid. The screen is in the list again then, also when you put another one in its place.
- Several VMs can take turns with a graphics card. Its monitors then go with the VM that runs with the card. When nothing can show there, the page names the card, the VM and what is missing. Click the monitor: *Connect* leads to the page that brings the VM a newer helper, and *Start* starts the VM. Direct Access works with older helpers than this page does, so a VM can show its picture and still not tell of its monitors.
- The mouse wheel only scrolls. It never changes a list, a number or a slider that comes under the pointer, on no page.
- *Make it the main screen* on a VM's own monitor moves its taskbar there. If the mouse doesn't go to a monitor, a click on that monitor says why.
- Small pictures: each screen in the rows shows what is on it now, a new picture about every two seconds, and so does the monitor where you drop it. A MeshCentral computer has one only while its
  screen is open in Virt Menu, because a connection just for that could show a message to the person there. This computer's own desktop has none, and neither does a VM that is off.
- One VM on the monitors that you chose: what a VM has under *Arrange* is also where its own full screen goes, on one monitor or on several. *Full screen of …* on the page shows this VM alone.
  It is about the VM on the monitor that you clicked, or the one whose screen was open before. That VM has all its possible screens in the list, also those that it doesn't have now.
  In the arrow beside *Full screen*, choosing one monitor moves the VM's place there. The other choices there leave the arrangement as it is, until you put that VM on a monitor again.
  What you chose earlier under *Choose where each screen goes…* is on this page now. If the arrangement had something else for the same monitors, it is under *Saved arrangements* instead.
  A monitor at the VM's own card shows its own screen by itself, so just put it where it stands. One
  at another VM's card can show a screen of this VM, too. If you choose only such monitors, nothing opens on this computer's own, and Virt Menu stays as it is; F11 on the VM's page
  ends it. With helper 2.9.0, the VM's desktop is arranged like your monitors until full screen ends, so the mouse goes on over every edge,
  also onto the monitors at VMs' cards and back. Where a monitor stands above, it goes up along the whole edge, and the bar comes when the pointer rests at the middle of the edge for a moment. With RDP, Windows makes a screen for each of
  this computer's monitors that you chose. SPICE and VNC use one monitor. Tried with simulated monitors so far.
- More screens for a VM: a VM offers as many screens as its graphics card has monitors. *Add a screen to a VM* on the page gives it another one without a cable.
  First its virtual screen joins the desktop, at once. After that, each step adds a virtual video card, which is there after the VM was off once. This needs Direct Access. Take such a card out
  again under *Display and sound*. Not tried with Windows yet.
- MeshCentral computers in the arrangement: the page shows the servers first. Double-click one for its groups, and a group for its computers. That connects to none of them.
- **A MeshCentral computer with several monitors** shows its first one. After the first time that Virt Menu has shown it, each of its monitors is in the rows by itself, such as *office-pc: LG TV*, and
  so is *all in one*. Two of them can be on two monitors at once.
- **Match its size**, beside the drawing when a VM's screen is chosen, asks the VM for the size of the monitor, so that no black bars are left. It works for a VM without a card of its
  own that has a VNC screen. For others, choose the size inside the VM.
- While the mouse is on another screen, this computer's own pointer is hidden. It comes back with the mouse, also when Virt Menu is stopped or fails.
  With helper 2.14.0, a VM's own pointer is hidden in the same way once the mouse has left it, and also comes back when a mouse of the VM's own moves. Deskflow and Barrier do this by themselves.
- *Scroll Lock* keeps the mouse in the VM for games. *Super+Shift+Escape* always brings it back. A VM that hangs loses it after about three seconds.
- The grid shows this computer in the middle, the VMs, and computers with Deskflow or Barrier. The pointer goes from each screen straight to the next one in its
  row or column. It passes over gaps and over whatever is off. There is always a free row and column around what is there, and more come while you hold a screen at
  the edge. The squares shrink so that all of them stay in the window, as far as the names stay readable. Beyond that, the grid scrolls. Point at a square to see its
  whole name. The grid is under **All VMs**, **Input**.
- A VM is shown with its title, also when it joins with Deskflow or Barrier, and the grid follows when you change the title. Copies of a VM, which have the same name and certificate, get a square each. A VM that joined with the helper and with Deskflow counts once.
- To remove a VM or computer, click it in the grid, then click **Remove** below the grid. The Delete key does the same, and so does **Remove** in the menu of a right click. It asks first. A VM itself is not deleted.
- A VM with Virt Menu's helper is in the grid by itself, unless you removed it there. When **Add Deskflow** has put the helper into a new VM, Virt Menu
  opens the grid with that VM marked, so that you can drag it to where its monitor stands.
- Right click a square and choose **Edit** for its settings, as Deskflow's server has them: name, other modifier keys, dead corners and fixes. A VM's new name is
  its title everywhere. **Settings for all screens** has the switch delay, double tap, copied text, hotkeys and the locks. Hotkeys work while the mouse is on another screen.
- To add a VM or computer, drag the empty computer below the grid into a free square. Its setup opens: choose a VM, or allow a computer with Deskflow or Barrier.
  The square stays in the grid until that is done. Click it to go on with the setup or to remove it.
- Copied text goes along with Windows and KDE, not with GNOME inside the VM.
- The VM's part can only send copied text right after the mouse was in it, and nothing else. It needs the helper 2.1.0 or newer.

### Computers and VMs with Deskflow or Barrier

Off until you turn it on under **Mouse and keyboard** in the menu. Then Virt Menu is the server for clients with Deskflow, Barrier 2.4 or newer, or
Input Leap, on VMs and on other computers. Type the address that the page shows into the client, and allow the client on the page.

- It listens on port 24800, or on another one that you choose on the page. A computer that you have not allowed gets nothing. Each one is known by its certificate.
- A computer in your home network with TLS turned off in its Deskflow can join, too. The page says that it does not encrypt and asks you for that computer alone.
  Others in your network could then read what you type and copy there, passwords too. It is known only by its name and address, so with a new address it asks
  again. Once you turn TLS on there, allow it again, and it takes the same place in the grid. A VM on a network that ends inside this computer needs no encryption.
- Mouse, keys and copied text work. Files do not.
- Deskflow 1.26 on X11 scrolls two steps for each one. That is a mistake in Deskflow, which newer versions have corrected.

## USB devices

Below a VM's screen is the list of all **USB devices** that are plugged into this computer, in the same place for every VM. Click one to choose it, hold Ctrl for
several, and press **Add** or **Remove** beside the list. A running VM gets them at once. Nothing has to be edited by hand: Virt Menu also writes them into the VM's
XML, so the VM gets them at every start, and it starts as well when one is not plugged in.

- What is free is at the top. Below it is what is in use: by this VM, by Ubuntu itself, or by another VM. The end of each line says which.
- **Add** takes a device from whoever uses it. Only when a running VM has it does Virt Menu say so and ask first. That VM keeps it in its settings, but only one of
  the two can run with it at a time.
- The list reaches down as far as the window has room, and scrolls when there are more.
- Below the list you read what matters about the chosen devices and what came of a click, for example that Ubuntu loses its keyboard, mouse or network.
- A stick or drive that is open in Ubuntu is ejected first, also when a VM gets it at its start. If files on it are open, Virt Menu names the program, and you can take the drive anyway, or start the VM without it.
  Only a drive that Ubuntu itself runs from can't be added.
- Before a VM gets a device, Virt Menu takes this computer's driver off that one device, and puts it back when you remove the device or the VM shuts down. Other devices with the
  same driver keep it. *Add* and *Remove* can ask for your password for this, a VM's start and shutdown do not.
- **Bluetooth** adapters can need more. After *Add*, Virt Menu asks whether Bluetooth works in the VM. *Unload it and add again* unloads the whole Bluetooth driver of this
  computer, and does so from then on for this adapter. It stays loaded while another adapter here uses it. The file `/etc/virtmenu/usb-whole-driver` lists such adapters.
- A device that you unplug and plug in again goes back to Ubuntu. Press **Add** once more.
- Of two devices of exactly the same model, a VM's settings can't say which one is meant. Those can only be added while the VM runs, and only until it shuts down.
- A click on **USB devices** folds the list away, for all VMs.

## Windows drivers

**Windows drivers** in the menu is for Fedora's virtio drivers, which make the fast types of
disk, network and memory work in Windows 10 and 11. Linux VMs have them already.

- It shows which driver version each VM has, and Fedora's releases.
- **Add Drivers** on this page adds, updates or goes back to an earlier release. Every release you
  download is kept. Downloads are only used when Microsoft's signature on them is right.
- A VM that is off gets them on its disk, and Windows installs them when it starts. A running
  VM needs the guest agent.
- When you go back, the disk drivers stay at the newer version, because Windows may start from
  them. Take a snapshot first if you want to be able to undo everything.

## Full screen

**Full screen** shows only the VM's display. **F11** leads back to the normal window, also while the VM has the mouse and keyboard, and
also when the VM hangs. So does the mouse: move the pointer to the middle of the top edge of the screen and a bar drops down with *Back to normal window*.
It goes again when the mouse leaves it, or rests on it beside the buttons, so that you get to the VM's own menus. F11 also works while the mouse is locked for a game.
A note says this for a few seconds each time that full screen starts. The desktop's own keys work, too, when you use them twice.

If this computer has more than one monitor, full screen opens on another one than the main one, or on the one that you gave the VM under *Arrange*. Only the VM's picture goes there, and Virt Menu
stays where it is, ready to use. If Virt Menu's window is on that monitor itself, the window becomes the full screen. Virt Menu's window is never moved to another monitor. RDP and SPICE have one connection, so their picture itself goes to the other monitor meanwhile and comes back afterwards. The arrow beside *Full screen* lets you choose a monitor for
each VM, also the main one, and Virt Menu keeps that.

If this computer has only one monitor and you chose nothing for the VM, full screen looks for another place in this order: a monitor at the graphics card of another running VM, where nothing else shows; the monitor at the VM's own card, where the VM is already,
so Virt Menu says so and offers to fill this computer's monitor as well; and then this computer's monitor. For monitors at VMs' cards, the helper has to run in the VM that has the card. F11 ends it, in Virt Menu and on that monitor. With RDP, it is always this computer's monitor. *Arrange* still starts on the main monitor.

A VM that has a place under *Arrange* always goes to that monitor, whichever it is. A VM without one goes before those that have one: with *Full screen* or *Set Screens*, it takes a monitor also when another VM is arranged there. That one comes back when the first is taken off or ended,
and when you open it and press *Full screen* or *Set Screens*. The saved arrangement doesn't change.

## Virt Menu on a VM's own monitors

### Take a whole monitor

A running VM can lend one of its monitors: **On this VM's monitors**, **Show**. Another VM's screen or Virt Menu then fills that monitor, while the VM keeps running underneath. **Give back**, or
Scroll Lock on that monitor, ends it. It is the same for Windows and Linux.

- It needs helper 2.7.0 in the VM that the monitor belongs to, which **Add Deskflow** brings. In Linux, somebody has to be signed in.
- What is shown goes through the VM that lends the monitor. A harmful program there could see it and use it. Virt Menu says so before the first time.
- A VM with Direct Access is shown straight from its graphics card, and one without over its VNC screen. If it has several screens, choose which one.
- Two VMs can swap their monitors, so that each shows the other. In Windows this needs helper 2.11.0 in both: it leaves the picture that covers a monitor out of what it sends. A Linux VM or an
  older helper sends the covering picture too, so the monitor shows that one, and in a swap both change only every few seconds.
- The monitor also goes back by itself: when the VM that is shown is turned off, when monitors are plugged in or out, when Virt Menu closes, and within three seconds when it hangs or crashes.
- The picture arrives a little later than on a monitor of this computer. How much, for each step, is in the Debug report under *Monitors taken from VMs*.
- Ctrl+Alt+Del always goes to the VM that lends the monitor. Sound does not move with the picture.

### In a window of the VM

The monitors that are plugged into a VM's graphics card can show Virt Menu, too, so that you can start and switch VMs from there. It is off until you turn it on for a VM: **On this VM's monitors**, in the
column of the VM. It is the same for Windows and Linux.

- It is a second Virt Menu of its own, not a copy of the first window. It runs on this computer, and the VM's web browser shows it. **Put the icon into** the VM makes an icon there, and it can open by itself at each sign-in.
  The VM's guest agent puts it there, or Virt Menu's own helper from version 2.8.0 on, so a VM without an agent can have it, too.
- Pictures for a taken monitor go to the VM packed from helper 2.10.0 on, which makes changes appear sooner. Photos and videos can't be packed much, so they stay as slow as the VM's card on the private network.
- If you start another VM from there that needs the same graphics card, the VM that shows the window has to shut down, and the window goes away with it. The Virt Menu on the computer itself then starts the other VM.
- **Whoever uses that VM can then do in Virt Menu whatever you can**, and so can a harmful program in it. What needs your password still asks on this computer's own screen.
- Only a VM with this turned on gets in, over the private network that ends inside this computer, and with a code. Turning it off ends it at once.
- Virt Menu has to be open on this computer. VMs show there over VNC, without sound. Direct Access stays with the first window, and SPICE goes to whoever opened it last.
- It needs `tigervnc-standalone-server`, which comes with Virt Menu's package. The page in the browser uses [noVNC](https://novnc.com).

## MeshCentral

The computers of a [MeshCentral](https://meshcentral.com) server have a list of their own. The button **MeshCentral**, at the bottom right, puts it in the place of the list of VMs, and **All VMs** or **This VM** brings the VMs back. It works like
that list: those that are on are green, a click chooses one, and **Launch**, or Enter, opens its screen in the window, with mouse, keyboard and full screen like a VM's.

- **Servers, groups, computers:** the list starts with your servers. A double-click on one, or Enter, shows its groups, and on a group its computers. The first line leads back, and so does Backspace. The heading says where you are.
  Looking around connects to no computer, so nobody is told. The **Search** field above looks for names, groups, systems and servers everywhere. Enter goes to the first one found.
- **Several servers:** as many as you like, each with its own address and sign-in. Virt Menu is connected to all of them at the same time and connects by itself at every start. The settings of each have a tick for that, and the
  buttons **Connect** and **Disconnect**. A server that you set up on this computer is connected at once, unless its account still needs a second step.
- **The column beside the list** has everything else: connecting to a server, the settings of each, and setting up a server.

- **MeshCentral > Connect to a server**: the address, your user name and your password. A code is asked for when your account has two steps. Your password is used once. The server then gives Virt Menu a sign-in
  of its own, which is kept in your desktop's keyring and can be deleted on the server under **My Account**.
- The list follows the server by itself: new computers, new names, and which ones are on. A lost connection to the server, or to a computer whose screen is open, is noticed after about 20 seconds, and Virt Menu connects
  again by itself. Until then the page says so.
- **The computer you are at**, if it has two or more monitors, opens with one that Virt Menu is not on, also when you move the window or go to full screen. Otherwise the picture would contain itself again and again. The arrow
  beside **Full screen**, or the numbers in the bar of full screen, choose another one or all.
- A computer that is off can be woken, and its screen opens by itself when it comes on. **More** has restart, sleep and shut down, and copies text in both directions. **Type the copied text** also works at a
  sign-in screen.
- Pause, a click with the wheel, Ctrl+F11 and **Next** go round among the computers of **one group** that are on: the group whose computer shows, or whose list is open. They never lead to another group or to a VM.
  **Next in** the group, in the column beside the list, has a tick for each computer that they stop at. The VMs have their own round, without MeshCentral.
- **Settings of** the server: picture quality, speed, whether letters go as keys (some games need it), and, for all of its groups at once, which computers the key stops at.
- **MeshCentral > Set up a server on this computer** installs one behind the nginx that runs here already, under a web address of its own. It adds one site and leaves the others alone. It goes into `/var/www/meshcentral`, which only its own user can look into; an install in `/opt/meshcentral` moves there. A certificate that certbot has for the address is used as it is. If nginx has a site for the address already, a tick lets MeshCentral's take its place, and taking the server off brings yours back. Two-step sign-in is required unless you choose otherwise, also later (in a terminal: `--two-step off`). nginx has to approve the
  new site before it is used, or the old state comes back. The same page takes it off again. In a terminal: `sudo virtmenu-gpu mesh-setup install mesh.example.com`.
- **A server that is here already**: fill in the page again with the same address. What says **As it is now** stays, so only what you choose changes.
- **Its database**: MeshCentral's built-in one, or MySQL or MariaDB. On the setup page, or with `--database existing|new|builtin`. **A database that exists** takes its address, name, user and password. **A new one** is made
  in the MySQL of this computer, which is installed if it is missing, with a user and a made-up password of its own. An empty database gets everything that the server has. Before that, a copy of the server's data goes to
  `/var/www/meshcentral/before-database-change-…`, and if anything is missing afterwards, the server goes on with the old database. A database that has a MeshCentral already is used as it is and never written over; if the
  server has accounts as well, that needs the tick **Use what is in the database** (`--take`). Its computers only come back if the server also has the keys that it had then, in the old `meshcentral-data` folder.
- **Wayland**, which Ubuntu 26.04 has: the agent for Linux that server 1.3.3 hands out by itself can't show it, so the setup makes the server hand out the MeshCentral project's newer test version. Computers with the
  older agent get it by themselves when they connect. The choice **Wayland desktops of Linux computers**, or `--wayland on|off` in the command, changes it later. A server that somebody else runs needs the same change there.

## Text and screens

Text is two sizes larger than Ubuntu's. All colours are those of your desktop, light or dark, and follow the accent colour that you choose in Ubuntu's settings. Text on a
page is made lighter or darker where it needs that to stand out, to a contrast of at least 7 to 1. What is highlighted and the main buttons stay as the desktop has them.
The window opens on this computer's main monitor, in the place and size that it had. Only you move it to another one, by dragging it. After full screen, or when a monitor was off, it comes back to
where you had it. The next start is on the main monitor again. On a monitor with very small dots the text grows by itself.

## XML

A whole VM, each part of it (under **Details**), networks and storage pools have an XML
editor. The text gets all the space, with buttons, problems and notes below it. It has colours, undo, find and replace (Ctrl+F, also with regular expressions),
go to line (Ctrl+G) and a choice of font, and it can open in a window of its own. libvirt
checks the text before it is saved. A volume's XML can only be viewed.

## If something goes wrong

**Debug report** is at the top of the page **Warnings**, on every error message and in the menu. For a VM it also says
why its card's picture does or doesn't show. It saves one text file with the cards, the setup, the VMs' settings
and all logs, including the helper's. It goes to your Downloads folder, and the window keeps working meanwhile. Passwords and keys are left out, and your user name,
computer name and network addresses are replaced.

- Black screen after a restart: in the GRUB menu press `e`, add `virtmenu_off` to the line
  that starts with `linux`, and press Ctrl+X. Ubuntu keeps all hardware for that start.
- Remove all passthrough, also from a text console or SSH: `sudo virtmenu-gpu undo all`
- Give hardware back after a VM stopped: `sudo virtmenu-gpu restore`
- What happened: `/var/log/virtmenu-gpu.log`. The VM's original definition is in
  `/etc/virtmenu/backup/`.

## Develop

`./build.sh` builds the package. `python3 -m pytest tests` runs the tests; set
`VIRTMENU_TEST_URI` and `VIRTMENU_TEST_ISO` to include the ones that need libvirt. The helpers for the
VMs are in `helper/`: `build.sh` makes the Windows one with MinGW, `build-linux.sh` the Linux one with Zig.
The helper disc has the source, too, with steps for compiling it in a VM: `source/BUILD.md`.
