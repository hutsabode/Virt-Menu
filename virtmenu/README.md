# virtual-virtman

A shell like virt-manager that runs over top of kvm virtual machines that displays the screen directly from the passthru GPU so that there is very little lag. This shell can be closed and opened without affecting running virtual machines. It allows you assign a virtual machines to any one of your monitors and even works with meshcentral, so you may organize for best effect. It allows usb devices to be installed on the fly and in the creation process. It attempt to streamline the creation of Virtual machine, especially those with GPU passthru. It contains a small AI model that will attempt to point out anything you are doing wrong and displays warnings and notes about your hardware. An attempt to automate a program like barrier and deskflow is configured when you use the program to install deskflow. It works with deskflow machines on your network so you may easily share mouse and keyboard between any computer with deskflow or barrier installed. All modification to system files are presented to the user for approval before being written. It should be noted that a vague familiarity with qemu/kvm is required to use it.

Intel computers: virtual-virtman is written for both AMD and Intel processors, but it has not been tested on an Intel computer yet. Reports are welcome.

The rest of the text below is a discription in detail of exactly what the program does written by Claude.


A virtual machine manager for Ubuntu 26.04. The display area is below the back arrow and resizes
with the window. Beside it is the hardware of the chosen VM, and at the far edge the list of your VMs (**Settings > virtual-virtman itself > Layout** mirrors the window, for example for left-handed use).
It opens with the list of your virtual machines.

The buttons above the display switch one VM between **Direct Access**, **QEMU Screen**, **RDP**, **SPICE**, **VNC**,
and **Terminal**. In the same row, **Full screen** enlarges the display. Its arrow chooses which of the VM's screens you see. **Send Key**, below the picture, sends the VM a key that Ubuntu would keep for itself.
Below the display are the button for the helper, **More** (scaling, a screenshot, the XML, and turning displays on or off), and what there is to know. The display comes first:
it always has the area of a 1920 x 1080 screen, whatever resolution the VM uses, and text only gets the room that is left. In a low window, **More and notes** at the bottom brings it up.

A click on a VM that runs opens the fastest display that works, in this order: Direct Access (the picture of the graphics card that the
VM owns), or QEMU Screen for a VM without a card of its own, then RDP, SPICE, VNC. A display that isn't set up or doesn't answer yet is skipped, so you also see the VM while it starts.
Each VM's VNC has a port of its own, which only this computer can reach. For new VMs, a free one from 5900 up is chosen at each start. A fixed port can be set under the VM's hardware. When a running VM has it already, virtual-virtman names that VM and offers an automatic port, once or from now on. That port has the virtual screen.

**QEMU Screen** takes the picture straight from QEMU, the program that runs the VM and draws its virtual screen. So you see the VM from the moment it gets power: its BIOS, the boot
menu, an installer, and every error. Mouse and keyboard work there, too. It needs nothing inside the VM: no helper, no RDP, and SPICE and VNC can both be off. Every VM with a virtual screen has it.

- When you start a VM in virtual-virtman, its definition gets one line for this, `<graphics type="dbus" p2p="yes"/>`, also when it has a graphics card of its own. It opens no port. To do
  without it for one VM, press **Single pictures only…** under **Turn on or off, set up**, and virtual-virtman does not add it again.
- A VM's screen that you don't look at rests after 10 seconds: QEMU then sends no pictures, which saves memory and processor time. Its sound goes on. When you come back, the last picture is there at once
  and the present one a moment later. **Settings > virtual-virtman itself > Pictures of VMs** has the time.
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
RDP comes from the system in the VM. virtual-virtman can turn it on in Windows Pro and in Ubuntu with GNOME, if the VM has the guest agent. Windows Home has no RDP.
The virtual screen can be turned off, so that the VM uses only its card, and comes back as it was.
While it is on, it shows the start of the VM. As soon as the card shows a picture, the VM's desktop uses only the card's screens, so that no window opens where nobody looks. To use the virtual screen as one more
screen, open the arrow beside *Full screen* and pick *The VM's desktop uses the virtual screen, too*. This needs helper 2.6.7 in the VM. It was tried in Linux VMs with GNOME, KDE and X11, but not yet in a real Windows.
The VM's screen keeps its size in every display. While you look at SPICE, which can only show the virtual screen, that one repeats the picture of the card in the same size. QEMU Screen does the same.
Windows can refuse to duplicate a picture from one card to another. Then helper 2.13.0 in the VM turns the virtual screen on beside the card's monitor and draws the picture there itself. With several monitors on the card that takes helper 2.23.0, because Windows left the virtual screen off there. That goes on, and costs the VM a little
work, until you open Direct Access again. RDP asks the VM for the size that Direct Access showed last.
If the VM's system shows the same picture on several monitors, the arrow beside *Full screen* says so at that screen.

- Five buttons stay at the bottom of the menu: **All VMs**, **VM Info**, **Networking**, **Settings** and **MeshCentral**, which has a list of its own, see [MeshCentral](#meshcentral). virtual-virtman starts with **All VMs** and the first VM chosen: the left window shows the screen of the VM that has the cursor in the list, without starting it, and the keyboard stays in the list until you click the picture. **VM Info** is a switch. While it is pressed, the left window has the information about that VM in place of its screen. Another click on it, **All VMs** or **Launch** brings the screen back. A click on a VM that runs always brings up its screen, whatever the left window has. With the arrow keys, or a click on a VM that is off, the AI, Networking, Computer and a new VM stay open. **Settings** has a menu of its own inside the left window, and its button is a switch, too: pressed, it opens the page of Computer that was open last, and another click brings back what was there before, such as a VM's screen with the display that it had. The sound graph, which hides the lists, has the same button above the drawing.
- **Everything opens in the left window**, the one with the border: pages, screens of VMs, questions, warnings, forms and the choice of files. It has the same size and place whatever it shows, and longer pages scroll. The list of VMs and the column beside it stay as they are. Under the pages of Networking and Computer is the information about the VM that has the cursor.
- **Messages** is a button in the row below a VM's screen, next to **Insert Deskflow CD**, and in the same place below every other page. Everything that virtual-virtman has to say about the VM is behind it: about its screen, from the checks and from the AI, see [Messages](#messages). It shows how many there are, and it is filled with your desktop's colour while one of them is new. Otherwise its word is red when there is a problem, and orange when there is a warning or something to do.
- **USB devices** are right below those buttons and stay there. No message moves them. In a low window the picture gets smaller so that some lines of the list always show. A click on the heading folds the list, and the picture gets the room.
- **Ways out:** the arrow at the top left goes back one step and names where it leads, and **Close** beside it goes straight back to the chosen VM. Esc is the arrow, except while a VM's screen has the keyboard. In a field, the first Esc only leaves the field. On a question, Esc is **Cancel**. When something that you typed or edited would be lost, virtual-virtman asks first.
- **Between the list and those** are four more buttons, on every screen. **Create** makes a virtual machine, and asks on which computer when you have several connections. **Share Mouse** is the mouse and keyboard for all VMs.
  **Saved Remotes** lists the connections you saved, and **New Remote** makes a new one.
- **Connect** shows the VMs of other computers in this list, see [Other computers](#other-computers).
- **AI** gives the AI the whole left side. The two columns on the right stay.
- **The list of VMs** has the oldest on top and the newest at the bottom. For VMs that were there before virtual-virtman 1.23, that order is an
  estimate from their files. Right-click a VM and pick **Higher in the list** or **Lower in the list** to correct it.
- **Every list looks and works the same**: it lies in an opening of the panel, a click highlights the whole line, and the buttons for the chosen line are at its right.
- **The list of VMs** has columns for the name and the state. In a narrower list the text gets smaller, and in a very narrow one the state stands behind the name.
- **In the lists of VMs** the names are blue. A VM that runs is green on a green bar for as long as it runs. Where the highlighted line is on a running VM, it is red instead of your desktop's colour.
- **Click a VM** in the list to choose it. **Shut down**, beside Launch, asks the chosen VM's system to shut down. For this computer it asks first and names the VMs that would stop with it, and it asks for computers of MeshCentral, too. **Force off** is in the right-click menu. **Add hardware**, below the column beside the list, is for the VM that has the cursor. **Launch**, below the list or in the right-click menu, starts it if it is off and opens its screen. The column beside the list has everything about the VM that has the cursor: every way to see it, its hardware, passthrough, snapshots and tools. It follows the cursor, also with the arrow keys, which also only choose. It names the real hardware, with the cards and USB devices of this computer that the VM gets at the top. Both columns stay while you open pages from them. **Double-click** it to give it another title, which every list and page then shows instead of its name. Enter saves it, Esc leaves it as it was, and an empty title brings the name back. The name itself does not change, so this also works while the VM runs. Press Enter on a VM, or choose **VM Info**, to see its screen without starting it. A VM that is off has a dark screen with **Start** in the same place and of the same size. The menu is the same for every VM.
- **Hardware**, at the top of a VM's column, works like the hardware screen of virt-manager: the parts of the VM at the left with **Add Hardware** below them, the fields of the chosen part at the
  right, and **Remove**, **Cancel** and **Apply** at the bottom. Nothing changes before Apply. **Show changes…** has the change side by side first. A VM that runs takes over at once what it can, and the rest counts after it was shut down and started again.
- **Details** and **XML**, above the parts, are two views of the same part. The overview's XML is the whole definition. XML opens in virtual-virtman's own editor, and the view stays while you go from part to part.
- **The groups below it** (**Disks**, **Network**, **Cards and USB**, **Display and sound**, **Other devices**) are shortcuts: a click opens the first part of that kind, or Add Hardware when the VM has none.
  What is in a CD drive is changed or ejected at the drive itself, also while the VM runs.
- **Firmware and TPM** leads to **Overview**, which changes a VM that exists between UEFI, UEFI with Secure Boot and BIOS. A TPM 2.0 is added with Add Hardware. Windows 11 needs
  Secure Boot and a TPM. virtual-virtman looks at the VM's disks first, only reading, and warns when the installed system would not start any more or an encrypted disk could ask for
  its recovery key. The earlier firmware keeps its settings, so you can go back to it. Secure Boot needs the Q35 chipset.
- **Right-click a VM** (or press the Menu key) to run, suspend, resume, shut down, restart, force off, clone, move, delete or edit it.
- **Delete** asks what to delete: only the definition, or the virtual disks as well. It lists each disk with its folder, type, size
  and last change, and you tick the ones to erase. Installation discs, shared disks and disks that another VM uses always stay.
  A copy of the definition is kept in `~/.local/state/virtmenu/deleted`.
- A passed-through card is listed by its real name in the VM's column, and by its place, such as **PCI 0000:01:00.0**, in Hardware, where its page has the name.
- **Arrange** and **Set Screens** are the last two buttons there. *Arrange* opens the page *Arrange* from any other one, also while your monitors show the arrangement. *Set Screens* puts everything on the
  monitors as you arranged it, like *Show* on that page, and says there what is missing. It is lit while they show it, and a second click ends that.
  Each of this computer's monitors that shows a screen then has a bar at its upper edge. It shows for a few seconds at first, and drops down when the mouse goes to the middle of that edge. *Take it off this
  monitor* there brings back the desktop on that one monitor, while the others go on. *End all*, or F11, ends everything. The arrangement stays as it is.
  When you come from a VM's screen, *Arrange* begins with that VM: it goes on this computer's main monitor by itself, unless it is on a monitor already, which is chosen then. If something else was there, *Put … back* undoes it.
  Until you press *Show*, that is only an offer: as soon as you put another screen on a monitor, the VM leaves the main monitor again, and the page says so. Drag it there if you want both.
  A VM that you clear from the main monitor isn't put there by itself again, until you put it on a monitor yourself.
  A monitor with *Nothing chosen* shows what it shows by itself. At the graphics card of a VM that is the VM's own desktop, which only another screen covers, so it can't be cleared.
- **Kill All** and **Clear Screens** are below them. *Kill All* asks once, and then asks every running VM to shut down. What still runs after 5 minutes is forced off, which loses unsaved work in it. The
  button shows the time that is left, on every page. Click it again to stop the countdown or to force them off at once. A VM that somebody started again meanwhile is left alone, and so are paused ones.
  virtual-virtman has to stay open for it, and says so when you close it. *Clear Screens* takes everything off the monitors that virtual-virtman put there, also at VMs' cards, and empties the arrangement. The VMs go on
  running. *Saved arrangements* under *Arrange* has the old one as *Before Clear Screens*.
- **Move Programs** puts programs that are open on this computer on any screen, also on a monitor at a VM's card. The drawing fills the window. Blue is where each monitor stands under *Arrange*. Click a program, by
  its icon or its window, and then the monitor where it shall go. A yellow frame shows what is chosen. A click on it again, or Esc, takes the choice back, and so does a minute without a click. Dragging it there works,
  too. What shall move is yellow. *Reset* forgets it.
  Each program also has its icon at the top of its monitor, which nothing covers. Rest the mouse on it, or click it: its name shows in large letters, and its window comes to the top of the drawing.
  The icon can be dragged like the window. A terminal with the administrator's rights has *root* on its icon. Press *Move*, and it goes there. While *Move* is on, each program goes at once. *List* does the same with menus.
  How it all behaves is set with the buttons below the drawing, and also under **Settings > MoveIt**. Each of them counts at once.
  The buttons stand in rows below the drawing. One that is on is dark in a light desktop theme, and light in a dark one. All of virtual-virtman's yes/no options look like this. Only lists in which
  you choose some of many things, such as USB devices or cores, have tick boxes.
  The VM's monitor becomes one more monitor of this computer's desktop, so the program goes on running here, with its sound, its MIDI connections and its open files, and you can also drag windows there by hand.
  Only the programs' own windows show there. The VM's own desktop stays in sight around them and can be used: click beside the programs, and this computer's mouse and keyboard work in the VM. Turn off *VM desktop*
  under **Settings > MoveIt** to give the programs the whole monitor instead. On this page, a click that brings the window to the front presses nothing. The VM's helper has to be 2.17.0 or newer for this, and GNOME needs one sign-out after the update. Until then the whole monitor is taken, and the page says why.
  From helper 2.18.0 on, a window that you drag there isn't sent again: the VM moves the picture that it already has. That keeps photos and films smooth while you drag them.
  *Move* turns all of this on and off. Off brings each program back to the monitor, place and size that it had before, gives the VMs their monitors back, and stays off,
  also at the next start, until you turn it on. Closing virtual-virtman or turning the VM off brings the programs back, too.
  *Save places* writes down under a name which program is where, and one press on that name puts them there again, at the VMs, too. Programs that aren't open are left out and named.
  It needs GNOME on this computer, and helper 2.7.0 or newer in the VM. GNOME lets no program see the windows of others, so a small extension comes with virtual-virtman. *Turn it on* does that, and
  the first time you have to sign out and in again once. While the extension is on, every program of yours that isn't shut in, as Flatpak and Snap programs are, can list and move windows through it.
  The VM can see what is on its monitor then. With *VM mouse and keys* on, it can also click and type there.
- **All VMs** says how much memory the running VMs hold. They give it back when they are shut down.
- When a VM needs more memory than is free, virtual-virtman asks before it starts. It can start with less, for this time only. The VM's setting stays as it is.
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
- **Display driver:** new VMs get virtio, also those that virtual-virtman builds itself or with the AI. Systems without a driver for it keep the display that suits them, such as
  Windows 7 and older, DOS, macOS and Linux from before about 2016. Until Windows has Red Hat's driver, virtio shows a plain picture. *Add Drivers* puts the driver in.
  VMs that exist already keep their display. To change it, open the VM's **Details**, **Display and sound**, and choose another model for the video card.
- **Driver disc:** a new VM with a VirtIO disk gets a second CD drive with one disc in it: Fedora's Windows drivers 0.1.302 and the helper, both for Windows
  and Linux. Windows Setup looks for drivers there by itself. Nothing is downloaded for this. Untick it if you don't want it.
- **Text size:** Ctrl and + or - on every page, Ctrl and 0 to go back, or **Settings > virtual-virtman itself > General**. The text also grows with a large window. A tick box there
  turns that off, and **Settings > Colours and sizes** has its limits.
- **A small window:** the text stays as large as you set it, and other things give up their room. In a narrow window there is one column beside the page instead of two. The buttons in the title bar, such as **Hardware** and
  **VMs**, or **Categories** and **Computers**, bring each one and hide it again, and F9 does the same. In a low window, **All buttons** below the list brings back the other buttons. Below a Mesh computer's screen, **Files, power
  and more** has the rest of its buttons, and **Programs** shows the drawing of its programs. Smaller windows or smaller text? **Settings > Colours and sizes** sets when each of them folds, and 0 means never.

## A real window in the VM for each program

On a VM's monitor, Move Programs gives each moved program a window of its own in the VM. So the VM itself keeps their order among its own windows, they are in its taskbar or panel and in its Alt+Tab, and a drag with the
VM's mouse is all the VM's work. The button *Separate windows* under **Settings > MoveIt** turns this off: then all moved programs are one picture above the VM's desktop.

- **Linux VMs**: this works with GNOME and KDE. Each program is called *(host)* there, to tell it from the same program of the VM. A click with Ubuntu's own mouse always goes to the program, also where a window of the VM
  lies over it, because Linux desktops don't tell where their windows are. Snap layouts with Ubuntu's own mouse are only for Windows. The names and icons are small files below `~/.local/share` in the VM
  (`applications/virtmenu-host-*.desktop` and `virtmenu-host/`), which can be deleted.
- **Snap layouts**: a drag with Ubuntu's own mouse over a Windows VM's monitor is Windows' work as well. So the layouts at the upper edge and those of the maximize button work with both mice, and a window that Windows snaps
  gets that place and size in Ubuntu, too.
- **The first time**: press *Add Deskflow* or *Insert Deskflow CD* for each VM, because this needs the helper 2.26.0 or newer. Sign out of Ubuntu and in again once.
- **The VM's screen stays on** while it shows programs of this computer, so that a film doesn't go dark there and the VM doesn't lock itself. In Linux VMs, this needs the helper 2.29.0.
  When a VM's screen is locked or dark already, or nobody is signed in there, *Move Programs* says so after a move, because the programs can't be seen until then.
  It works beside the GNOME extension *Smart Auto Move NG*, which opens programs again where they were, also on a VM's monitor. The places that it remembers move along when a VM's monitor comes or goes. virtual-virtman
  remembers its own windows itself, so it puts itself on that extension's list of exceptions, once. You can take it off that list there.

**AmigaGadget**, under **Settings > MoveIt**, puts a small button into the upper right corner of each of this computer's monitors, as the Amiga had one. Each click brings the next window there to the front.
It works in GNOME, and the first time it needs one sign-out. *Its settings* changes its place and size. It is [AmigaGadget](https://github.com/hutsabode/AmigaGadget), a program of its own under the GPL 2 or
later, whose licence is in `/usr/share/virtmenu/depth-gadget`. Its own package can be installed as well: then that one is used, and there is never more than one button.

**Mesh**, on Move Programs, opens a second Move screen. It does the same for real computers that have an agent of your MeshCentral server, wherever they are. The program goes on running here, and there it is a real window: it A computer there that is one of your own VMs keeps its normal line: its monitors, the programs on them and the mouse never depend on MeshCentral. *Connect for drives* only adds its drives.
overlaps with that computer's own windows, and a click decides what is in front. This is new.

The drawing there has this computer's monitors in blue, and to the right of them those of the connected computers in grey. Programs go there and come back as on the first screen, with two clicks or by dragging. *Move* on
this screen is a switch of its own: off brings everything home from these computers, and leaves the VMs as they are. Below the drawing is the list of the computers, and **Session** opens the screen of one.

- **Connect** asks first, and then the agent there installs virtual-virtman's helper, as a service with the system's rights. **Remove** takes it away again, without a trace. Nothing is added to the
  MeshCentral server, and neither the server nor the agent is changed: this uses what they offer to everybody who may manage that computer (running commands, files, and a connection to a port). Your account
  on the server needs these rights.
- **The person there** sees a bar with your name above your windows and a button that closes them all. The programs then come back to this computer and go on running.
- **Allow use**: a button for each window there, below the drawing. At first, a window only shows. Whoever may use it can do everything in it that you can, with your files and your rights, also in the
  windows that the program opens there. GNOME's own shortcuts from there never count here, except those that you have made yourself without Super, and without Alt and Ctrl together.
- **Nothing goes there by itself.** A monitor there is used only while a program of yours is on it.
- **The line** is encrypted with TLS 1.3, and both sides know each other's certificate from the moment of Connect. The helper calls this computer straight, at port 47790, which is open only while a computer is connected
  here. Where that doesn't work, the line goes through the MeshCentral server, which sees only encrypted data.
- It needs Windows 10 or 11, or Linux with a desktop, on an Intel or AMD processor, and somebody has to be signed in there.

**Drives**, beside each connected computer on that page and in the list beside a MeshCentral computer's screen, lets the programs of this computer use the drives of that one. They are ordinary folders here, in
*Mesh Drives* in your home folder: *Mesh Drives/office/Home*, *Mesh Drives/windows11/C:* and so on. Double Commander, for example, then copies between the two computers, also when its window is over there.

- **Off**, **Look only** or **Change and delete, too**, for each computer by itself. At first it is off. Before it goes on, virtual-virtman says what every program here can do there then. *Look only* is kept by the
  helper on the other computer as well, and not only by the folder here.
- **With whose rights:** those of the person who is signed in there. What that person may not open can't be opened from here either. What is deleted this way doesn't go to the trash or recycle bin.
- **The person there** sees a bar for as long as the drives can be used. Its button **Stop** ends it, and then it stays off until you turn it on again.
- **Ask first** puts a question on the screen there before anything can be used, with *Allow* and *Don't allow*. Without an answer for a minute, it is not allowed. This is off at first, and it counts for all computers.
- **The line** is a second one, encrypted in the same way, so that copying a large file doesn't hold up the windows. Through the MeshCentral server it is only as fast as the internet connections between the computers.
- It needs helper 2.33.0 there: **Update**, beside the computer, puts it in. Here it needs the package `sshfs`, which the installation brings along. sshfs only does the work of the folder; SSH itself isn't used.

## Install

    sudo apt install ./virtmenu-drivers_0.1.302_all.deb ./virtual-virtman_1.125.2_amd64.deb

The first file holds Fedora's drivers and agents for Windows VMs. You need it only once, later updates are just the last file.

This also updates older versions. Looking Glass is no longer used, and its package is removed.

On Fedora:

    sudo dnf install ./virtmenu-drivers-0.1.302-1.noarch.rpm ./virtual-virtman-1.125.2-1.x86_64.rpm

Use `dnf`, not `rpm -i`: it fetches what virtual-virtman needs from Fedora.

SELinux stays on. Fedora 45 lets the script run that hands a graphics card to a VM and takes it back. Should a system block it, the installer adds a small rule of its
own, `virtmenu`, and says so. Removing virtual-virtman takes the rule out again. The first RPMs, from 1.58.0 on, turned on SELinux's switch `virt_hooks_unconfined`. That was
not needed, and updating turns it off again.

On openSUSE Tumbleweed and Leap 16:

    sudo zypper install --allow-unsigned-rpm ./virtmenu-drivers-0.1.302-1.noarch.rpm ./virtual-virtman-1.125.2-1.x86_64.rpm

These are the same files as for Fedora. They carry no signature, which is why zypper needs that option.

On all of them:

Log out and back in once, then open **virtual-virtman** from the app list.

Before you uninstall virtual-virtman, back up its settings, see [Your settings](#your-settings-where-they-are-backup-and-restore).

## Other computers

**Connect**, the last button below the list of VMs, shows the VMs of other Linux computers in the same list as your own. A dashed red line stands between the computers.

- **The first time**, it lists the computers on your network. Tick the ones you want, type a user name and password once, and choose **Connect**. The account has to be root or may use sudo. Where another
  login is needed, virtual-virtman asks again for that computer only. The password is not saved.
- **When every computer found is connected already**, Connect opens no page. The line at the bottom says so.
- **Right-click Connect** to choose computers again, to add computers **outside this network** by name or address, and for the settings.
- **You see every step.** The computers are set up one after the other, each in a terminal of its own that shows the commands and what they say. It never shows a password. After a success it closes by itself
  and the next computer follows.
- **When a step fails**, the terminal becomes a prompt on that computer, where you are logged in and can put it right. Then press **Connect** again, and virtual-virtman goes on with the setup. Or type `exit`: Virt
  Menu checks whether everything is configured. If so, the computer is done. If not, it counts as failed, and the next click on Connect tries it again. When nobody can log in there, the prompt is on this computer.
- **A computer that virtual-virtman's complete installer has prepared needs no login.** Leave the password empty. That computer then shows a code of 8 digits in a window on its desktop, which also shows over
  VNC, RDP or MeshCentral, and you type it here. When nobody is logged in to its desktop, run `virtmenu-pair` there in a terminal first. The code is good for 5 minutes and one attempt, and it never crosses the
  network itself. Type it only when you have just pressed Connect yourself, and press **Refuse** for a computer that you don't expect. For this, a prepared computer listens on port 24811 while somebody is logged in, and answers local networks only. If it shared its VMs before virtual-virtman 1.81.0 and has a firewall that is on, virtual-virtman asks there once whether to open that port.
- **When a computer takes no passwords at all**, only keys, virtual-virtman first tries the keys that you have. If none gets in, it shows one command to run once on that computer. **Copy the command** and **Save it as
  a file…** help to bring it there. It installs libvirt if that is missing, makes the account `virtmenu` and lets this computer's key in. There is no secret in it.
- **What it does there:** it makes an SSH key on this computer, creates the account `virtmenu` on the other one, lets that key in, and starts libvirt. When programs are missing, or the SSH server would
  have to be changed so that root may log in, it says what it wants to do and asks first.
- **The account `virtmenu`** has no password, so only the keys can log in. It may manage VMs, and use sudo only to start libvirt. That is still a lot: whoever has the key can give a VM that computer's
  disks. **Manage their VMs as** has root and your own account as other choices.
- **Every computer sees every other one** when *Let all connected computers see each other's VMs* is ticked. A virtual-virtman there shows the same list by itself. Somebody who breaks into one of them then
  gets into all.
- **Find what's wrong**, in the right-click menu of a computer in the list, tries each step of the connection: the name, the SSH server, the key and libvirt. It names the one that fails, and
  **Repair** mends what can be mended. When a computer proves itself with another key than before, it warns first, because that is also what an attack looks like.
- **New SSH key…** and **Stop sharing…** are under Settings, Other computers, Connections. The first replaces this computer's key on all others. The second removes the account `virtmenu` here.
- **A VM there has the same buttons below its screen.** *Put in a CD* shows the files of the computer that the VM runs on, and *Choose from this computer…* copies an image there first. *Insert Deskflow CD* and
  *Insert Driver CD* take the disc of the virtual-virtman there, or copy this one's. *Add Deskflow* and *Add Drivers* write into the VM's disk, which only works on its own computer, so they say that and offer the CD.
- **The screen of a connected computer itself** is one click away: its line, such as *box26 (real computer)*, stands below its VMs. The picture comes through the same encrypted SSH connection, so it needs no
  password. Connect sets that up. Where it is missing, the page says why and offers to turn it on. Pictures are compressed without loss whenever that is quicker than sending them as they are.
- **VNC or RDP** stand below that screen, and virtual-virtman remembers the choice for each computer. Both show the same: the desktop, the lock screen and the sign-in, without a second login, and nobody there is
  signed out. VNC sends the exact picture and answers fastest in the same house. RDP is for a long or slow line: it sends several pictures ahead and packs them smaller, so a moving picture is a little coarse and
  gets sharp when it rests. If RDP ends by itself, VNC takes over, and the line at the bottom says why.
- **RDP needs no setup.** It comes together with VNC, and a computer that already had VNC gets it the first time you press RDP: 3 MB, into the home folder of the account `virtmenu` there. No port is opened. There
  is no sound and no copy and paste over it, as with VNC. It needs an Intel or AMD processor and a Linux from 2021 or later there.
- **For a very slow computer**, right-click its line and choose **Send its picture without encryption…**. The login and what you type stay encrypted, but others on the network could see that screen. Encryption is
  seldom what makes a screen slow: a network of 100 Mbit/s needs far longer for a picture than SSH does.
- **virtual-virtman need not be installed on the other computers.** They only need an SSH server, which `sudo apt install openssh-server` puts there. Connect brings the rest with the one login, also what shows
  their own screens. It lies in `/usr/lib/virtmenu-screen` there. With *Show their own screens, too* off, Connect leaves that out.
- **To add the screens to all computers that are connected already**, right-click **Connect** and choose **Add screens (VNC), USB devices and calling home to all connected computers…**. One login of an administrator is enough for all.
  No port is opened. With *Also open a port for access from outside virtual-virtman*, you choose a port, a name and a password for other VNC viewers, the same on all of them. Adding it again without that tick closes the port.
  **Take off…** removes it all.
- **A computer that is reached only over VNC** stands in the list, too, below another dashed red line. To add one, right-click **Connect** and choose **Add a computer that has only VNC…**, or use *New connection* under
  **Saved Remotes**, where all of them are saved. With **Sign in by itself**, the password goes into the desktop's keyring. Some servers want a name and a
  password over an encrypted connection. virtual-virtman remembers its certificate, and sends no password when that has changed. Many other VNC servers encrypt nothing, so use those only in a network that you trust.
- **To undo it on another computer**, run `sudo pkill -u virtmenu`, then `sudo userdel -r virtmenu` and `sudo rm /etc/sudoers.d/virtmenu` there. If you let root log in, also delete `/etc/ssh/sshd_config.d/00-virtmenu.conf` and restart its SSH server.
- **GPU passthrough** and the other settings of a computer itself are still made at that computer.

## Windows computers that call home

Right-click **Connect** and choose *Let a Windows computer call home, from anywhere…*, or open **Settings > Other computers > Windows computers that call home**. The Windows computer calls this one through WireGuard, so no port has to be
opened at its end. Its desktop then shows here over RDP, Windows' own Remote Desktop. Nothing of virtual-virtman runs there.

- **Here:** type its name and the address that leads to your router, and save the file. virtual-virtman sets up WireGuard on this computer and opens one UDP port, 51820 unless you choose another one. Your router has to pass that port on to this
  computer.
- **On Windows:** install WireGuard from wireguard.com, import the file and press **Activate**. Turn on Remote Desktop. The page lists each step. Windows Home has no Remote Desktop to connect to, so it needs Windows Pro.
- **Has it called?** says whether the call arrives here, and whether Remote Desktop answers.
- **What may happen:** whoever has the file can take that computer's place in the tunnel, so delete it after the import. The tunnel works in one direction only: from here to Remote Desktop there. Nothing gets from Windows through it to
  this computer or to your VMs. **Remove…** makes a file useless at once, and the port closes with the last computer.
- MeshCentral's agent is not used on Windows, because Microsoft Defender removes it at the moment.

## Reach this computer
Right-click this computer, **Reach this computer**, shows its own screen to other computers over VNC, with its mouse and keyboard. You choose the name and the password. It works while the
screen is locked and at the sign-in, because virtual-virtman's helper reads the finished picture from the graphics driver.

- **Which viewers:** TigerVNC and others with an encrypted login by name and password ("VeNCrypt", "X509Plain"). Type the address with the port, such as `192.168.1.20::5950`. The first time,
  the viewer asks whether to trust the certificate, because this computer made it itself.
- **The old VNC password** is for viewers without that, such as RealVNC. It is off unless you type one. It has 8 letters at most, and nothing is encrypted then.
- **Computers joined under Connect** come through SSH and need no second login.
- **What it leaves out:** sound and copied text.
- **When a VM takes a graphics card**, the picture goes away for some seconds, because the card has to be free. If it is the only card, the picture comes back when the VM is off.
- **How it is built:** the service `virtmenu-reach` has two programs. The one that talks to the network runs as an account of its own without any rights. Only the helper is root. Nothing is
  copied while nobody looks.
- In a terminal: `virtmenu-gpu reach show`, and as root `virtmenu-gpu reach off`.

## Build a whole VM

**All VMs > Create** goes from a system and a name to a finished VM.

1. After the system and the name, the build screen opens with everything filled in for that system. For one that installs itself, only
   your account is left to choose. Click a part to change it, or go through them with *Next*. Each part has its XML one tab away. A warning
   sign marks what still needs you. For memory, processor and disk a star marks what fits best. **Messages** checks
   every part of your computer against a list for the chosen system. Most entries link to their source.
2. *Create this VM* is on every step. What it still needs stands next to it, and a click goes there. It first goes through every change, one at a time and side by side: how it is now on
   the left, how it will be on the right, with the differences in colour. Approve it, edit the right side and
   approve that, or skip a system file. At the end your answers are listed. Before you agree there, nothing changes.
3. virtual-virtman gets the system, installs it without questions, passes the graphics card through,
   adds the picture helper and checks that the VM answers.
4. The last page reads the finished VM back and lists every choice as the VM really has it. What differs is marked, with a button
   that leads to the place where it is set.

Ubuntu and Windows 11 install themselves. Choose *I click through the installer* under *System* to do that yourself. Other systems
always work that way: *Create this VM* starts their installer on the VM's screen.

A graphics card, other hardware and USB devices that you choose go into such a VM, too, as part of *Create this VM*. You see first what changes, and the password is asked once. The installer
still runs on the virtual screen. When it restarts the VM, the VM turns off. Press *Launch*, and the VM has its hardware. If something prevents that, the page of the new VM says what.

The system you choose only sets the hardware. Any disc may go with it, for example AROS with the hardware of Windows 11. A disc that virtual-virtman
cannot install by itself starts its own installer.

- What a disc holds is read from the disc, not from its name. The newest disc on this computer that holds
  the chosen system is filled in, and its name is shown. The others are listed next to it.
- What the motherboard wires together with a card is found and added by itself. When Ubuntu needs a part of it, virtual-virtman says so
  and does not go on.
- **Ubuntu** is downloaded from Ubuntu, and its signature is checked. **Windows 11** needs the ISO
  file from microsoft.com. Microsoft only lets a browser download it, so virtual-virtman opens the page.
- If Ubuntu's desktop is using the card, one restart frees it, and the plan says so. Open virtual-virtman again
  afterwards and it carries on by itself.
- If a step fails, *Go on* repeats it and *Give up and delete it* removes the unfinished VM.
- With only one graphics card, start the VM yourself at the end, because Ubuntu's desktop closes.
- **macOS** (Intel versions) starts from what you have: a macOS VM that is here already, its XML
  file, or your own disk images. virtual-virtman checks the hardware, proposes settings and passes the
  card through. It keeps everything that is in an existing VM's XML. Apple's licence allows macOS in a
  VM only on Apple computers. virtual-virtman does not include or download macOS, a boot image or
  Apple's key, so those are up to you.
- The compatibility list is `/usr/lib/virtmenu/virtmenu/guests.json`. A copy in
  `~/.config/virtmenu/compat.json` is used instead of it for the check before a build.

### Hardware for the new VM

*Graphics card and hardware* lists the graphics cards and, under *Other hardware*, the drives, network cards, USB controllers and sound of this computer. It is the same for every VM.

- **Whole groups:** the motherboard wires some devices together. Such an IOMMU group can only go to a VM as a whole, so one tick takes all of it, and unticking one takes all of it back. Each line names its
  group, and below the list stands what goes along. The parts of a graphics card, such as its sound, always go with it.
- **Vital hardware:** the AI warns at once when the VM would take something that Ubuntu needs: a disk in use, the only network connection, every keyboard or mouse, a part of the chipset, or the graphics card
  of its screen. The warning comes from checks of this computer and not from the model, so it is there without a model, too. It is on the new VM's own page, under **Messages** and on the AI's page.
- **You decide:** nothing is grey. Before something grave, virtual-virtman asks *Do it anyway?*, and then does it.
- A disk that Ubuntu uses for other files is unmounted when the VM starts, and mounted again afterwards. While files on it are open, the VM does not start, and the message names the folder. With the disk
  that Ubuntu itself runs from, the computer freezes when the VM starts.
- **A VM that exists already:** *Add Hardware*, *PCI Host Device* has the same list, with the same groups, warnings and question. It also lists parts that few people give away, such as those of the chipset, and
  marks what the VM has. The change is shown before it is made, and a VM that runs gets the hardware at its next start. Only a single device that Ubuntu does not need is plugged in at once.
- **A VM on another computer:** *Add Hardware* adds the whole group there, too, unless you take the tick away. virtual-virtman cannot see what that computer needs itself, so it always asks first.

### Old and unusual systems

- Choose **DOS or early Windows** or **An older system** in the list, or any other system. The entry only sets the hardware, so any disc goes with it.
- virtual-virtman reads from the image how it starts (UEFI, BIOS or both) and whether it is a disc, a floppy or a USB stick. It then picks the
  firmware, the chipset and the age of the hardware. What you pick yourself stays.
- **DOS or early Windows** has BIOS, one processor, 64 MB, a 2 GiB IDE disk, a floppy drive, Cirrus graphics, a Sound Blaster 16 and an
  AMD PCnet network card, for which AMD made DOS and Windows 3.1 drivers. virtual-virtman includes no DOS and no Windows. Use your own disks.
- For a set of floppies, put the images in one folder. Under **Details > Disks** a button then puts in the next one.
- **Copy files onto it** copies files from Ubuntu onto a floppy or stick. While the VM runs, virtual-virtman takes it out for that and puts it back.
  New floppies and sticks are files in `~/virtmenu-media`.

### A real hard drive as the VM's disk

Under **Disk**, choose **Use a hard drive of this computer**. The list has every drive with its partitions below it. The buttons above it choose the kind of name: **sda**, **UUID**, **by-label** or **by-id**.
What the list shows is what is written into the VM. The same list is under **Add Hardware**, *Storage*, and behind **Hard drives of this computer…** when the VM starts from a system that is on a drive already.

- **by-id** is maker, model and serial number. It always means the same drive, so the list starts with it.
- **sda** is the order in which the drives were found. After a restart it can be another drive.
- **UUID** and **by-label** belong to a file system, so mostly partitions have them. They change when the partition is formatted. A drive without one goes in by its by-id name, and the page says so.
- **The VM can erase the drive**, so virtual-virtman names what is on it and asks before the VM is created. If virtual-virtman installs Ubuntu by itself, it writes the system to the drive, which needs your password.
- **A drive that this computer uses** can be chosen, too, but no VM starts with it while that is so, see [One disk or card in two VMs](#one-disk-or-card-in-two-vms).

### Machines from VirtualBox
Create, "Import from VirtualBox…" (also under Settings, Storage and files, and in the list of systems as "A VirtualBox machine") takes a machine over: its `.vbox` file, an export (`.ova`, `.ovf` or a Vagrant `.box`), or a single disk (`.vdi`, `.vmdk`, `.vhd`, `.vhdx`).
VirtualBox isn't needed, and machines that it has on this computer are listed by name. virtual-virtman reads memory, processors, BIOS or UEFI, TPM, disk controllers, network card and sound from
the file, and you see and change all of it on the same pages as for every new VM. The disks are copied into virtual-virtman's storage and the original is only read. For a machine with snapshots,
the VM gets the present state in one piece. You can also let the VM use the original file itself, when each disk is a single file. Then never start it in VirtualBox at the same time.

- **A disk without settings** (such as a lone `.vdi`): virtual-virtman looks at what is on it. DOS, OS/2, Windows XP and older get hardware from their time. If another old system doesn't find its disk, choose "An older one" as the kind of computer.
- **OS/2** gets an IDE disk, a Pentium III and no ACPI, as reports of working setups say. If it stops while it starts, change `type='kvm'` to `type='qemu'` in the first line of the XML.
- **Not taken along:** the snapshots themselves, a saved state, what the TPM remembers, a second network card, and disks that VirtualBox encrypted.
- **LsiLogic and BusLogic controllers** have no equal in QEMU for the drivers in the system, so such disks are connected by SATA. Linux doesn't mind. Windows has to be moved to SATA in VirtualBox first.

### Convert disk images
The button **Convert Disk** below the list of VMs (also on the Create and Storage pages) shows two folders side by side, like Double Commander. The bar above one side is highlighted: that side is on, until you click a file or open a folder on the other side. Mark an image on one side, and "Convert to…" puts a copy in another format on the other side: qcow2, raw,
VDI, VMDK, VHDX or VHD, growing, at full size or compressed. A side can be a folder, a storage pool, the disks of all VMs or this computer's hard drives. No password is needed, and the
disk of a VM that is on is copied as it is at that moment. Each copy is compared with its original afterwards, unless you turn that off. Copy, move, rename, delete and new folder are there, too, with the usual keys (F2 to F9).
A name that has no room is shortened, here and in the other lists. Rest the mouse on it to see all of it.

A **VirtualBox machine** can be converted without making a VM. Mark its `.vbox` file, or an `.ova`, `.ovf` or `.box` export, and choose a format: each of its disks becomes a file on the other side, in its present state when there are snapshots.
"Convert to…" has two more lines for it. **Virt XML** writes the machine's settings as a libvirt definition, with copies of its disks beside it, or with VirtualBox's own disk files. `virsh define file.xml` makes a VM of it. **New VM…** opens the page for a VirtualBox machine with this file filled in.

Before something happens to a disk that a VM uses, virtual-virtman says which VM that is. A copy in another format has the present state only, not the snapshots inside of a qcow2 file.

### File Manager
The button **File Manager** below the list of VMs opens the same two folders for any files. The first line, **..**, leads to the folder above, like the button Up. The lists show everything that is in a folder, also hidden files. A **.zip** file looks like a folder and opens with a double click. Copy brings what is in it to the other side. The .zip itself is never changed. **Select All**, or a click with Ctrl or Shift, marks several files, and Copy, Move, Delete and Convert then work on all of them. A file that fails doesn't stop the others, and the message at the end names it. Copy, Move, Rename and Delete also take whole folders. Before a folder is deleted, virtual-virtman counts what is in it, and says which VMs have a disk there.

**Disk images open like folders, too:** a double click on a qcow2, raw, VDI, VMDK, VHD or VHDX image shows its partitions, or its files if there is only one. An .iso, .ova, .ovf, .box or .vbox opens the same way. Files can be copied out of all of them. In disk images you can also copy files in, rename, delete and make folders. Discs and exports are only read.

- **The password** is asked for a disk image, because only the system may read its file systems. Opening takes some seconds.
- **While a VM runs with the disk,** or another program has it open, you can look and copy out, but nothing is changed on it: two that write to one disk destroy it.
- **What can't be shown:** encrypted disks (BitLocker, LUKS), and file systems that Linux doesn't know. A Windows disk that is asleep (Fast Startup, hibernation) can only be read. A snapshot file of VirtualBox isn't a whole disk, so convert its .vbox file first.
- **An image inside of another file** has to be copied out before it opens.

It refuses to delete a folder in which another drive is mounted, because that would empty the drive.

### The disk of a new VM
The step **Disk** of a new VM has the same two folders side by side. **New disk in this folder** puts the VM's new disk into the folder of the highlighted side, which can be any folder or storage pool.
A folder becomes a storage pool for that, and then stands under Settings, Storage and files. **Use the marked file** gives the VM what is marked: a disk image, an installation disc, a hard drive or a VirtualBox machine.
When a system is on the image, virtual-virtman asks whether to start it or to install a new one over it, and picks BIOS for a system that was installed for that.
An image in another format can be converted right there. When you use an image or your own disc with a VM that virtual-virtman would install by itself, it goes on as one whose installer you click through.

### Not finished yet?

**Save for later** keeps your choices. The VM stands in the menu as "not built yet", also after a restart. When you change something and leave,
it is kept by itself. Passwords and product keys are never written down, so you type them again. The files are in `~/.local/share/virtmenu/drafts`.

### What is free now

Recommendations look at what the running VMs leave free: memory, processor threads and room on the disk. Cards and USB devices that another
VM has now are marked.

## DOSBox

DOSBox runs old DOS programs and games. It is optional, and virtual-virtman does not install it. Until you say where it is, its category under **Settings** is all that shows of it.

- **Settings > DOSBox** asks where DOSBox is, such as `/usr/bin/dosbox`. A DOSBox that is installed already is offered there, and you confirm it. DOSBox, DOSBox-X and DOSBox Staging all work.
  After that, DOSBox stands among the systems of **Create**, and the button **DOSBox** below the list of VMs leads to its machines. **Stop using DOSBox** takes all of it out of the menus again and deletes nothing.
- **Import** takes a disk image (a floppy, a hard disk or a CD), a folder or a .zip file with DOS programs, or the `.conf` file of a DOSBox setup. You say what it is. virtual-virtman only suggests it from the name and size.
  Images and folders are copied, unless you switch that off, so your original stays as it is. DOSBox reads plain (raw) disk images. virtual-virtman tells you when one is of another kind.
- **The list on the page shows everything that is in the folder.** Each folder and each .zip in it is one line with the icon of a folder, and opens with a double click. virtual-virtman doesn't look into it before that.
- **A .zip counts as a folder.** The file selection shows what is in it, and so does the page. Mark a program, a folder, a disk image or a DOSBox setup in there to use just that. virtual-virtman unpacks a copy, and the
  .zip stays as it is. A .zip that was packed in DOS times works, too, but one with a password doesn't.
- **Program to start** is filled in with the .exe or .com whose name fits that of the .zip or folder best, such as KEEN4E for "Commander Keen". Programs like SETUP come last. In a folder with many games, choose the game yourself: virtual-virtman only fills in a program that is directly in the folder or fits its name. The field's list has others, and you can type one.
- **Mass Import…** makes a machine from every .zip in a folder at once. It is below the list of what is in a folder, and under **Settings**, **DOSBox**. First you see all of them with their name, program and size, and can tick
  which ones to import. **Select All** and **Select None** tick or untick the whole list. If a .zip has a folder with its own name, that becomes drive C:. The program to start is the .exe or .com in that folder, or else in the root directory of the .zip. What was imported before isn't ticked. At the end, those that failed or whose program is a guess are at the top. Nothing is started.
- A machine starts with DOSBox's own DOS, or from the floppy or hard disk image when that has a system on it.
- **The machines are in the second column,** not among the VMs. The **DOSBox** button, the last one below the list of VMs, brings them there and opens the screen of the first one without starting it. **All VMs**, or a click on a VM, leads back. The button is only there once DOSBox is set up.
- **To run a machine,** double-click it in that column, or mark it and press Enter or **Launch**. A single click only shows its screen.
- **Edit**, below that column, opens the settings of the marked machine, and **Edit File** its whole settings file. A right click has both, too, and **Delete**.
- **One at a time:** when another DOSBox machine runs, starting one closes it and takes its place at once, without a question. Files that its programs have written are kept, but unsaved progress in a game is lost. Your VMs are not touched. To run two at once, right-click the second one and choose **Start beside the running one**.
- The screen shows where a VM's screen shows, with full screen, Send Key and Next VM. A machine goes on when virtual-virtman closes.
- **Mouse:** normally it goes in and out of the picture freely. For games that turn the view with it, choose *A click holds it* in the settings. Ctrl+Alt lets it go.
- **Settings** has the drives, the program to start, the graphics card, memory, speed, sound card and keyboard. **Whole settings file** has everything else that DOSBox knows.
- DOS has no shutting down, so **Shut down** closes DOSBox at once. Save your work in the DOS program first.
- The picture comes through Xvfb, a small program that the package recommends. Without it virtual-virtman says how to install it.

## Messages

The messages open over the VM's screen and the USB devices, and the columns beside them stay. **Return to normal**, or Esc, brings back what was there. First comes what there is to say about the VM's screen, with the buttons for it, then what the checks say, then the AI's answers, the newest first.

The page behind the button **Messages** is about the VM that has the cursor in the list, about this computer, or about the new VM that you are putting together. It lists what still needs you,
warnings, suggestions, known issues and passed checks, with a button to act on them where that is possible. It comes from fixed checks and the compendium, so it is there at once and works
without the AI. **Back** or **Close** leads back to the VM's screen.

System files that passthrough needs are worked out for your computer and shown before they are written:

- Kernel options go into `/etc/default/grub.d/90-virtmenu.cfg`. GRUB reads it together with `/etc/default/grub`, which stays as it is.
  Options that you have already are not added again, and the ones that concern passthrough are explained.
- Ubuntu leaves the VMs' graphics cards alone, by their place in the computer: `/etc/udev/rules.d/10-virtmenu-vfio.rules`, and the same goes
  into the startup image. That does the job of lines in `/etc/modules` and `/etc/initramfs-tools/modules`.
- *Undo passthrough* removes all of them together.

virtual-virtman also compares what your settings intend with what is really in effect. When a card is meant for VMs (by `vfio_pci.ids`, a file in
`/etc/modprobe.d` or driverctl) and Ubuntu's driver has it anyway, Messages says so, *Explain* tells why, and *Fix it* leads to giving the card to a VM, which fixes it for all of them.
On Ubuntu 26.04 the usual reasons are lines in `/etc/initramfs-tools/modules`, which dracut does not read, and driverctl, whose package puts
its startup rule into the wrong folder. After a restart, Messages shows which driver each part really has.

*GPU passthrough > Driver settings* lists every file that controls drivers: what it is for, whether this computer reads it, and what each line
in it does. *Explain* behind a warning, or in the comparison, tells the full story.

Each installed kernel has its own startup image. When one is older than your settings, Messages says so and offers to make it again. The
low-latency kernel of Ubuntu 26.04 is the normal kernel with other options, so it uses the same image.

### When the VM gets the card

- *From the start*: Ubuntu never uses the card, and the desktop never has to close. This needs one restart, and another card for Ubuntu.
- *Only while it runs*: virtual-virtman takes only that card, by its place, when the VM starts, and gives it back afterwards. The desktop closes only
  when it uses the card. With a single card it stays closed while the VM runs, and it comes back even when the VM fails to start.

If you have your own libvirt hook for the VM, the comparison asks. Approve, and it is set aside until you undo the passthrough. Skip, and it stays
and does the hand-over alone. One script for all VMs is never touched.

## The AI

The button **AI** below the list of VMs opens its page. It takes questions and changes, such as "give it more memory" or "which BIOS settings
does passthrough need?". They are about the VM that has the cursor in the list. Each VM has a conversation of its own. The arrow keys in the list go from one to the next. A click on a VM that runs shows its screen, and **AI** then its conversation.
The conversations are kept until you close virtual-virtman. Everything else works without the AI.

- On a VM's pages it does what you ask: it opens the right page ("the monitor stays dark", "how do I turn on RDP?"), or shows a change of memory or processors side by
  side. Nothing is saved before you approve it. In the list of all VMs, name the VM: "give win11 more memory". The AI only decides which page or change you mean.
  Every number and explanation comes from the program. It never starts, stops or deletes a VM.

- The AI runs on your computer, on the processor only, and sends nothing to the internet. It uses about 5 GiB of memory while it
  works, and gives it back after five minutes without use.
- The model comes in the package `virtmenu-ai`, together with everything that runs it. Keep that file and it is yours for good.
  Without it, virtual-virtman can download the same model once, under **General > AI model**. It is Qwen3.5 4B, under the Apache 2.0 licence.
- Questions about the motherboard, its BIOS or a graphics card are answered only from the compendium that comes with the program
  (**Sources** in the menu lists where it comes from). When nothing is on record, it says so.
- The program checks every answer: a VM never gets more memory or processors than you have. What you chose yourself stays.
- **Problems found** reads the messages of the kernel and of libvirt while a VM runs or is built, and lists likely fixes for known
  problems. virtual-virtman has to be open for that. The AI can look at other messages too, and its answer is marked as a guess.

## Find what's wrong
Every VM has **Find what's wrong** under Tools. It is for problems that virtual-virtman has no fixed answer for. Say what is wrong: the sound, the speed, the start, the picture or the network. Or type
"the sound is crackly" on the Ask line, which opens the same page.

- **Test the sound** plays a short sample by itself, first on this computer and then inside the VM: left, right, then both. You don't have to start anything in the VM. virtual-virtman says whether the
  VM's sound arrives here, whether it breaks off, and whether something is muted on the way. **Only this computer** and **Only the VM** play it on one side. The VM has to be running with the
  guest agent in it, and in Windows somebody has to be signed in. virtual-virtman can hear the VM when its sound goes to PipeWire. With SPICE, JACK or a sound output of the VM's own, listen yourself.
- **Listen** hears what the VM plays for 5 seconds and counts how often the sound breaks off. It hears only this VM, starts only when you press it, and deletes the recording at once.
- **Compare** lists the settings that differ from a VM that works well. The AI ticks the ones that may cause the problem. That is a guess, and it is marked as one. Without the AI you get the plain list.
- **Show the change…** copies what you ticked. You see the change before it is saved. If it did not help, **No, put them back…** on the same page undoes it.

The AI can only point at real differences, and only values that the working VM has are copied. Disks, processors and memory are shown but not copied, because they have to fit the VM.

## Sound

A VM's **Sound** page chooses how its sound reaches you: PipeWire, JACK (through PipeWire), SPICE, or not at all. virtual-virtman finds out which of them
work on this computer by starting a tiny test VM for a second, and stars the one with the least lag. New VMs start with that one.
If one doesn't work, the page says why and offers the fix: starting PipeWire, or one line in a system file for JACK, which you see before it is written.
**Check this computer** also looks at this computer's own sound. Where real PulseAudio runs, it offers to put PipeWire in its place; programs made for PulseAudio
keep working, you see everything that is installed and removed first, and the same page brings PulseAudio back. Sound that already works through PipeWire is left alone.
Inside a VM, the page also offers a shorter delay: PipeWire waits about 64 thousandths of a second in a VM, and the two files virtual-virtman writes make that about 16.

virtual-virtman looks at the sound settings of every VM on this computer, also of those that you import or that another program made. When they may crackle, or are meant
for an account of another computer, it shows the change that corrects them and asks. If you choose **Leave it as it is**, the VM stays as it is and the question doesn't
come again. You can still correct it later: open its **Sound** page, choose PipeWire and press **Use this way**. virtual-virtman never changes a VM's sound by itself.

New VMs on this computer start with PipeWire. When the sound of a VM that exists already goes another way, or nowhere, virtual-virtman offers PipeWire for it, once a test VM was heard
that way. All such VMs are in one window with a tick box for each, and you see the change of each. What you untick or leave stays as it is, and the question doesn't come again unless
the VM's sound goes yet another way later. JACK is left alone, and so is a VM without a sound card: Messages tells you when a VM has none.

PipeWire and JACK play without an open window. The VM reaches only the sound of the account that chose it, and only while that account is signed in.

### The sound graph

**The volume below every screen.** A slider and **Mute** are below the screen of every VM and every other computer, and in the bar of full screen. The button beside them says which volume they change, and lets you choose: **Volume here** is what comes out of this computer, the same number as in the mixer of the sound graph. **Volume on** *name* is the volume of that VM or computer itself, which its own speakers go by. virtual-virtman takes the first where something plays here. MeshCentral carries no sound, so for a computer that is only connected through it the second is used. Before the volume of another computer itself changes for the first time, you are asked. For a VM, the second needs the guest agent.

**Sound**, in the title bar, opens the sound graph and mixer from any page, and pressed once more brings back what was there before. It is also under **Settings**, **Sound**, **Sound graph and mixer**. It shows everything with sound or MIDI on this computer as a box: VMs, programs, speakers, headsets, microphones, effects,
loops, virtual devices, studio programs (JACK) and MIDI keyboards, with other computers in a box of their own. Any of them can be joined. A program appears when it opens the sound. It is drawn in virtual-virtman's
own window. The language between computers comes from Spaghetti Patch, which was called Patchwire before.

- **The graph is the one of Spaghetti Patch**, with the same boxes, colours, level meters and mouse actions. Only the names of VMs and computers are virtual-virtman's own. Boxes come and go by themselves, and the only
  cables that are there without you are the usual ones of the sound system.
- **Drag** from a port to another port to join one channel, or onto a box to join all that fit. Do it again to a further device, and it plays on both at the same time: on the monitor and on USB speakers, for
  example. A **double click** on a cable disconnects it, and so does **Delete** for the chosen ones.
- **M**, **S** and **★** in a box mute it, let it be heard alone, and make a device the usual one. The bar below shows how loud it is: green, yellow, and red when it is too loud. **Meters** below the graph turns
  that off. The microphone of a Bluetooth headset has no level, because listening to it would switch the headset to telephone sound.
- **The drawing has the whole window.** The lists beside it are hidden meanwhile, and F9 brings them back. **Full screen** or F11 gives it the whole monitor, and Esc leads out. The wheel zooms, dragging the
  background moves the view, and dragging with Shift selects several boxes.
- **Devices have the names that people know**: a Bluetooth device its own name, a monitor or receiver behind HDMI the name that it tells, and others their maker and product. Equal names get their
  connection or a number behind them. VMs and computers keep their own names.
- **Auto-arrange** puts the boxes in order as Spaghetti Patch does: sound runs from left to right, few cables cross, and the whole drawing has the shape of its place in the window, wide or tall. A box that is dropped
  on another goes to the nearest free place.
- **Volume and delay…** in the menu of a cable changes only what flows through that cable: the game at 60 % in the headset, the music at 100 % on the speakers. The panel at the right has them, too, for the
  chosen box or cable. A delay goes from 0 to 5,000 thousandths of a second, and it is exact. When a program plays several things at once, each has a box, but they share their cables.
- **Point everything to…** lets everything play on one device, for example on a headset at night. Choose another one there, and everything plays on both. Cables can still be added and removed
  meanwhile. **Put it back** returns to the cables from before.
- **Saved sets…** keeps all cables with their volumes and delays under a name.
- **Monitor ports** below the graph shows the ports that give a copy of what a device plays.
- When a chosen device is gone, its sound stays silent and comes back with the device. A right click on the background changes that to the usual device, and shows what isn't here now. A right click on a box lets the system decide about it again.
- MIDI cables are pink. They go only from MIDI to MIDI, and have no volume and no delay. An effect or a loop is one box, with what goes in on the left and what comes out on the right.
- A right click on a box also renames it, makes a device the usual one, and hides the box. **H** hides the selected box, and **Shift+H** brings all back. Cables of hidden boxes go on working.
- **Add…** makes virtual speakers and microphones, loops, equalizers and microphones without background noise. They are there after every sign-in until you remove them with a right click.
- **Effects:** a right click on a cable and **Insert plugin…** lists the effects of PipeWire and every LADSPA plugin on this computer, and LV2 plugins where PipeWire can run them. Ubuntu's PipeWire can't.
  The sound runs through the effect from then on. Click its box for its controls, which work at once. Removing it joins the cable again.
- **Record to file…** in the menu of a box writes what comes out of it into a FLAC, WAV or Ogg file, or its notes into a MIDI file. Several recordings at once work, silence is kept, and they go on without the
  window until you stop them under **Recordings**. They go to the folder `virtual-virtman` in your music folder unless you choose another one.
- To reach the programs inside a VM, such as an audio studio, run Spaghetti Patch or virtual-virtman in it and share its devices. Without that, a VM is one box.

The cables hold without the window: the small service `virtmenu-sound` runs in your session once there is something to keep. When it ends, everything plays the usual way again. The rules are in
`~/.config/virtmenu/sound-graph.json`. `systemctl --user status virtmenu-sound` and `journalctl --user -u virtmenu-sound` tell what it does.

**Other computers:** those that run Spaghetti Patch, on Windows or Linux, or virtual-virtman find each other in the home network. Choose under **Sound of other computers** what this one shares. At first it shares
nothing. **Without a password, everybody in the network who runs Spaghetti Patch can use shared devices and listen to shared microphones, and the sound isn't encrypted.** Sound from another computer is
about a tenth of a second late with the usual settings. Bluetooth adds a delay of its own that depends on the headset. A delay on the other cables lines them up. On Windows, a single program can only use a
device of another computer with the separate driver VB-CABLE; sending all of the PC's sound to another computer works without it. When you take a copy of what another computer plays, it keeps
playing there, too.

## VMs that start with the computer

**All VMs** has a tick box for each VM that says whether it starts with the computer: under **Boot**, before the name. A right click on the VM has the same for one. virtual-virtman says when two of them need the same disk or graphics card, because those can't run together.

**This computer** stands below the VMs in the same list. A click on it shows its own screen in the left window, like that of a VM, and **VM Info** shows the information about it instead. With several monitors it is one that virtual-virtman is not on. The desktop asks once which monitors virtual-virtman may show. **USB devices** below it lists every device and who has it: **Add** brings one back from a VM, and **Remove** gives one to a VM that you choose. Its page, the first line in the column beside the list, leads to its hardware, storage and settings. It can also be suspended, restarted or shut down there. virtual-virtman asks first and names the VMs that would stop with it.

## Backups

A backup is a copy of a whole VM in another place, best on another drive: its disks, its settings, the memory of its firmware, and its TPM. A snapshot is inside the VM's own disk and is lost together with it.
**Backups** is under **More** below every VM's screen, in the menu of a right click, and under **Details**, **Tools**. **Settings**, **VMs that run**, **Backups** has those of all VMs, also of VMs that were deleted.

- **Back up now** works while the VM runs, also with a graphics card passed through, and you can go on working in it. The copy is of the moment when it began. With a guest agent, the VM's system writes everything down first.
  Without one, the copy is like after a power cut, which today's systems get over. Closing the window does not end a backup.
- **A VM that is off can't start while its backup runs.** Launch offers to stop the backup. A backup that begins while the VM runs is never in the way.
- **Every backup is compared** with the VM's disk when it is done, unless you turn that off under **Settings**, **VMs that run**, **Backups**. It is compressed, and empty parts of a disk take no room. Each one is complete, so none needs another one.
- **Get files out…** opens a backup like a folder. Copy out single files or whole folders. Disks that are encrypted inside the VM (BitLocker, LUKS) can't be opened like that. Bring the VM back as a new one for those.
- **Bring back…** makes a new VM beside the present one, or puts the VM back as it was, also when it was deleted. The disks that it had until then stay as files unless you tick that they go. Its settings from before are kept in `~/.local/state/virtmenu`.
- **Automatic backups:** every day, every week or every 30 days for each VM, from an hour that you choose, and how many to keep. They need no open window, but you have to be signed in. What was missed, because the computer was off or the drive was not there, is made up for within an hour.
  Only automatic backups are ever deleted by themselves, and only after a newer one has worked. **Messages** says when a VM has no backup, an old one, or one that failed.
- **Not in a backup:** snapshots, discs in CD drives, shared folders, drives behind a controller that is passed through, and memory. Each of these VMs starts from off. If a disk is encrypted by libvirt outside of the VM, its copy is not encrypted.
- **While a backup runs**, its disks can be read, but not changed, through a port that only this computer reaches. As with the VMs' VNC, there is no password, so another person who is signed in on this computer could read them in that time.
- **Without virtual-virtman:** each disk is an ordinary qcow2 image, and `vm.xml` is libvirt's definition. In a terminal: `virtmenu-backup help`.

## Your settings: where they are, backup and restore

**Settings**, **virtual-virtman itself**, **Back up settings** shows where every setting is stored. A click on a line opens its folder.

- **Back up all settings…** writes one file with all of them: virtual-virtman's and All Shot's settings, passthrough, the definitions of your VMs, networks and storage with the list of their snapshots, what the firmware and the TPM of each VM remember, the SSH key of Connect, the login for this computer's
  screen, the account for other computers, and the passwords in your keyring. It asks for your password, because only the administrator can read some of it.
- **It holds keys and passwords.** Only your account can read the file. With a password of its own it is encrypted (AES-256), and nobody can open it without that one, you included.
- **Restore settings…** compares the backup with this computer, line by line. What is ticked becomes as it is in the backup, the rest stays. **Show both…** shows the two versions where they differ. Nothing that is only on this computer is removed.
  Files and definitions that are replaced are kept in `~/.local/state/virtmenu/before-restore`, those of VMs in `~/.local/state/virtmenu/deleted`, and those of the firmware and the TPM beside the new ones, with `.before-restore` at the end.
- **Before you uninstall,** make a backup. An uninstall undoes passthrough, so that no hardware stays reserved for a program that is gone, and the restore sets it up again. VMs that run can't be restored. Shut them down first.
- **On another computer** everything comes back, too, but passthrough only works where the same hardware is, and the certificate of this computer's screen is made anew. If both computers stay in use, they have the same SSH key: a new key on one of them then locks the other one out.
- **Not in it:** the disks of the VMs, which have [their own backups](#backups), DOSBox machines with their discs unless you tick them or add `--with-dosbox`, the bridge br0, which depends on the network and is made again under **Networking**, and a MeshCentral server.
- **In a terminal:** `virtmenu-settings where`, `virtmenu-settings backup FILE --password` and `virtmenu-settings restore FILE`. In a terminal, a restore only brings back what is missing and lists what differs. With `--replace`, the backup counts. In a root terminal, both are about the settings of the person who opened it, and the first line says whose. `--user=NAME` chooses another account.

| What | Where | In the backup | After an uninstall |
| --- | --- | --- | --- |
| Settings, connected computers, layout, mouse and keyboard, notes | ~/.config/virtmenu/ | yes | stays |
| DOSBox machines | ~/.local/share/virtmenu/dosbox/ | only if you choose it | stays |
| New VMs that are not finished | ~/.local/share/virtmenu/drafts/ and builds/ | yes | stays |
| Keys for Windows' terminal | ~/.local/share/virtmenu/ssh/ | yes | stays |
| Definitions of deleted VMs | ~/.local/state/virtmenu/deleted/ | yes | stays |
| The key that Connect uses | ~/.ssh/virtmenu_ed25519, virtmenu_config, virtmenu_known_hosts | yes | stays |
| Saved passwords: Remote Desktop, VNC, MeshCentral | the keyring of your desktop (Passwords and Keys) | yes | stays |
| All Shot's settings | ~/.config/allshot/ | yes | stays |
| GPU passthrough | /etc/virtmenu/plans.json | yes | is undone and deleted |
| Login for this computer's screen (VNC) | /etc/virtmenu/reach.json, reach-secret.json | yes | is deleted |
| Other settings for hardware | /etc/virtmenu/ | yes | stays, but purge deletes it |
| Definitions of VMs, networks and storage | /etc/libvirt/ | yes | stays, also with purge |
| Firmware and TPM memory of the VMs | /var/lib/libvirt/qemu/nvram/, /var/lib/libvirt/swtpm/ | yes | stays, also with purge |
| The account for other computers | /var/lib/virtmenu-share/ | yes | stays, also with purge |
| The VMs' disks | /var/lib/libvirt/images/, or where you put them | no | stays, also with purge |
| Backups of whole VMs | the folder that you chose under Backups | no | stays |
| A MeshCentral server on this computer | /var/www/meshcentral/ | no | stays, also with purge |
| The AI's files, which can be downloaded again | ~/.local/share/virtmenu/ai/ | no | stays |
| Logs | ~/.local/state/virtmenu/ | no | stays |

## Small settings

**Settings** is the mirror image of the main window. Its list stands at the left, from top to bottom, and stays there on every one of its pages. The page opens beside it, with its buttons, such as Save,
at the right below it, where they stay in sight while the page scrolls. Only the sound graph takes the whole width. With the VMs on the left, see **Layout**, the list stands at the right instead. The list holds what has no button of its own, in bold categories: This computer, Storage and files, GPU passthrough, New VMs, VMs that run, Screens, Mouse and
keyboard, Other computers, Sound, AI, DOSBox and virtual-virtman itself. A click on a category opens it, and several can stay open.

Under the categories are pages with small settings that hardly anybody needs, and that virtual-virtman decides by itself until you change them: the disk cache and the network card of new VMs, how long
Kill All waits, how much memory stays for this computer, when the bar in full screen comes and goes, how fast copied text is typed, how long the AI's answers are, the colours, and more.

- **Save** makes them count at once. Where a setting counts only later, such as for new VMs or from the next start of virtual-virtman, its page says so.
- **As at first** puts the values that virtual-virtman came with into the fields, and Save uses them. Each line says what is usual, and the page of the category says how many settings you have changed.
- **Nothing is locked.** Where a value can do harm, a line below it says what may happen, and you decide.
- **They are in the settings backup**, with everything else in `~/.config/virtmenu/config.json`. The file has only what differs from the usual, under `tuned`.

## Cores of its own

A VM can have some of the processor's cores for itself. **CPUs**, on the page *Hardware* of every VM, has **Cores** under *Where it runs*:

- **All cores, shared with everything else** is the usual way. An idle VM takes hardly anything then, but a busy one gets in the way of the others and of Ubuntu.
- **Cores of its own** shows the computer's cores with a tick box each, and which other VMs have them. The two threads of a core always go together. The number of threads above follows the ticks, and you can still change it
  afterwards: with another number than the cores have, the VM's processors move freely within its cores. Cores that share a fast cache (L3) are shown as one group. A VM works best with all its cores in one group.

**Keep Ubuntu off these cores while this VM runs** moves Ubuntu's programs, and VMs without cores of their own, to the other cores as soon as the VM has started. They come back when it stops. That needs no restart of the
computer. **QEMU's own work** is what QEMU does for the VM's disks, network and pictures. It belongs on Ubuntu's cores, unless you want it otherwise.

**Divide the cores among VMs…**, on the same page, does it for several VMs at once. It ticks the VMs that are on, and proposes a division that suits the processor and the number of VMs. You can change how many cores Ubuntu keeps.
**Share all cores again** takes everything back, and each VM has the number of threads from before. The proposal follows these rules:

- Ubuntu keeps about half of the cores, but no more than it needs, because it moves the pictures of all VMs. The VMs get equal parts of the rest. On a Ryzen 9 with 12 cores and two VMs, that is 6 cores for Ubuntu and 3 for each VM.
- Where cores are in several groups with a large cache each, Ubuntu keeps whole groups, and each VM stays within one if it can. The group with the largest cache goes to a VM.
- Some processors have two kinds of core: Intel's P-cores and E-cores, or AMD's compact ones. Each tick box says *fast* or *slower* then. The VMs get fast cores. Ubuntu keeps a quarter of the fast ones and the slower ones. Only where
  there are too few fast cores, a VM gets slower ones as well.
- With few cores, Ubuntu keeps less, so that each VM has at least 2 cores where possible.

**What runs where now**, at the bottom of that page, shows on which cores Ubuntu's programs and each VM really run. The Debug report has the same.

- A VM that is on gets its cores after it is fully shut down and started again.
- Several VMs may have the same cores. While they run together, they slow each other down, and the page says so. Nothing is refused, not even giving a VM all cores.
- A few small threads of the Linux kernel, and interrupts of devices, stay on every core. Only options at the start of the computer (`isolcpus`) would move those, and they would hold back the cores even while no VM runs.
- On another computer, the VM gets its cores as well. That computer needs virtual-virtman to keep its own programs off them.
- `sudo virtmenu-gpu cores-off` gives Ubuntu all cores at once, until the next VM starts or stops. `/var/log/virtmenu-gpu.log` says which processors Ubuntu uses.

## One disk or card in two VMs

Several VMs can have the same disk, drive, graphics card or USB device in their settings, for example one installation that you start with one card or with another. They take turns.
**Two VMs that have something in common never run at the same time.** That would destroy the files on a disk, so there is no way around it, also not for a disk that is marked as shareable.

- **When you start the second one**, virtual-virtman names the first one and what both have. You can shut the first one down and start this one, give this one a copy of the disk, or start it without a USB device or card.
- **The same goes for a drive that this computer itself is using**: mounted, as swap, or in an open RAID, LVM or encrypted volume. If only folders of yours are on it, **Unmount it and start** frees it.
- **It counts for every start**: also with the computer, from virsh and virt-manager, and when a saved VM or a snapshot goes on. libvirt asks virtual-virtman's hook each time. Plugging a disk or device into a VM
  that runs is refused in virtual-virtman, too. The one gap: if you plug a real drive in with **virsh attach-disk** or virt-manager, libvirt asks nobody.
- What nobody writes to can be in several VMs at once, such as a CD, a disk that is read only in all of them, or a common base image.
- virtual-virtman asks, but leaves it to you, when the other VM is saved, or is off and its disk builds on this one. Both could be damaged later.
- **Hardware** of a VM says at each hard disk whether another VM uses it, too. **Give this VM a copy…** makes a full copy, which this VM uses from then on. Both can then be on at once. If their
  network cards had the same address, this VM gets a new one. Snapshots stay with the old file.

## Notes and work done

For whoever looks after several computers. Every VM, every MeshCentral computer and this computer has a page **Notes**: right-click a VM, or use **More** below its screen, or the column beside the list.

- **Client or owner** and **Good to know** are saved while you type. They also show in the information about the computer, and the search field above the MeshCentral computers finds a computer by them.
- **What was done here** is a list with a day and, if you count them, minutes. For the day, `-1` is yesterday.
- **Settings**, **Work done**, in the list's first category, has all of it: for one client or all, for a month or any time. **Copy as text** is for a message to the client, and **Save as a table** makes a CSV file for a spreadsheet.
- Work belongs to the client that the computer had when you wrote it down. If the computer goes to somebody else, the earlier work stays with the earlier client. **Rename the client** changes a name everywhere.
- What you did on a VM stays in the list when the VM is deleted.
- **Where it is:** in `~/.config/virtmenu/notebook.json`, which only your account can read. It is not encrypted. It isn't sent anywhere, the AI doesn't get it, and it isn't in a Debug report. Put this file in your own backups.

## Networks and Wi-Fi

The networks are listed as in virt-manager's Connection Details: details on the right of the list, and buttons to create, start and stop. The same
list is on a VM's **Network card** page. Below the networks for VMs come this computer's own: bridges, wired cards and **Wi-Fi**, which lists the networks in reach and connects or disconnects them. A bridge doesn't work over Wi-Fi,
so VMs use a virtual network then.

Every network has **Edit…**, **Restart** and **Remove** in the same place. Remove asks first, names the VMs that use the network, and says when this computer's own connection runs through it. For Wi-Fi it forgets the network. The changes are shown side by side before they are saved. Before a restart, virtual-virtman names the VMs that run on the network, and it
plugs them in again afterwards, which libvirt itself does not do. For `br0`, other bridges and Wi-Fi it says when this computer's own connection runs through them. If the network does not come back
within 45 seconds after a change, the old settings return by themselves.

- **Wired cards:** a card that is part of a bridge shares the bridge's settings, so its buttons lead there. A card without a cable can be edited, too. The settings count once it has one.
- **Wi-Fi:** every remembered network has **Edit…**, also when it is out of reach. A new password and **Forget this network** are there as well.
- **Bridges made by hand or by a script:** NetworkManager looks after them once you have saved a change here.
- **Networks of Docker, LXD, Podman and Ubuntu's server network service:** nothing is locked. A change is made on the running network, and the page says how long it counts and how to make it last.
- **Remove on a network card** takes away the settings saved for it. The card then connects by itself.

## The network bridge br0

The first time it runs, virtual-virtman makes a bridge called `br0` on the wired network connection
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
  start one while another is running, virtual-virtman offers to shut that one down first.
  Or press *Start without the card this time*: the VM then shows its virtual screen for this one start, and its setup stays.
- **A VM that is running**, for example during an installation, can be set up as well. It gets the card the next time it starts: shut it down and press *Run*.
- **A card that counts as taken although nothing runs:** virtual-virtman says what holds it, such as a process that was left behind, and offers to free it.
- **The check only warns.** What probably goes wrong is red, for example when Ubuntu would have no picture left. *Do it anyway* does it, and the warning says how to get back.
  Only what Linux itself can't do stays impossible, such as giving away the disk that Ubuntu runs from.
- **Choose hardware** lets you pick any device: cards, USB controllers, network, drives, sound.

**Changing hardware:** nothing is tied to a brand or model. Each choice remembers which
device it was, not only its slot. When a card was moved, swapped or removed, the VM does not
start and nothing is handed over. virtual-virtman says what changed and fills in the new choices.
If the only graphics card left is one that a VM has, Ubuntu keeps it for its own screen.

**Cards that no setting mentions:** **Messages** also finds a card that a VM names in its definition while Ubuntu's driver has it, and a card that Ubuntu's
desktop doesn't need, and leads to the page that gives it to a VM.

**Starting from scratch:** `clean-start.py`, in the folder `clean-start`, sets your own settings for passthrough aside and keeps copies. `sudo python3 clean-start.py aside`
takes them away, `sudo python3 /var/lib/clean-start/clean-start.py back` puts everything back. Without a word after its name it only looks.

**Cards that don't wake up:** Linux puts a card that waits for a VM into deep sleep while no VM uses it, and some cards don't come back. Every program that looks
at such a card waits up to a minute. virtual-virtman itself no longer wakes cards when it lists them, and it keeps a VM's cards awake from the first time the VM starts. **Messages** offers **Keep it awake**, one option for the driver
`vfio-pci`, which you see before it is written. It counts from the next restart. A card that is stuck already needs the power supply off for half a minute.

**A monitor that stays dark:** shut the VM down, open **Display**, *Turn on or off, set up*, and press **Reset** below "The card's own monitor stays dark". It resets the
card together with its connection to this computer, and refuses when a VM or Ubuntu uses the card or when the card no longer answers. In a terminal: `sudo virtmenu-gpu card-reset 0000:01:00.0`.

## Nested Virtualization

A VM can run virtual-virtman itself and hand its graphics card on to a VM inside it. On the real computer, select the VM and open **Nested Virtualization**.
Every VM has the same choice there: the virtual IOMMU **On** or **Off**. *Show the changes* shows them before anything is saved. For a VM that runs, they count after it is fully shut down and started again.

- **On** adds a virtual IOMMU of the Intel kind (also on AMD processors, because QEMU 10.2.1 has a fault in the AMD kind) and, if the VM lacks it, the real processor. The card's HDMI sound
  leaves the VM when it shares a group with the picture. The file `/etc/modprobe.d/virtmenu-inside.conf` lets the card's memory be cut into more pieces.
- **Off** takes the virtual IOMMU out and undoes all of that. One that virtual-virtman did not add can be taken out, too. The other settings then stay as they are.
  Versions 1.67 to 1.69 could lose the note about what a Windows VM had before, and left its disks on VirtIO. *Off* finds such a VM and offers to bring the disks back to SATA.
- **Disks and CD drives on SATA** can move to VirtIO or stay. QEMU 10.2.1's simulated SATA controller crashes a VM that has a virtual IOMMU. Windows starts from VirtIO only when it has used the driver before, and it gains nothing from a virtual IOMMU.
- **The old chipset i440FX** changes to Q35, because QEMU has a virtual IOMMU only there. Linux mostly takes that well, but its network card can get another name. Windows may stop with a blue screen. virtual-virtman warns, and *Off* puts the old chipset back.

**The programs that fit:** Hyper-V, and possibly VirtualBox, in a Windows VM, and QEMU/KVM in a Linux VM. VirtualBox in a Windows VM needs only the real processor. It was not tried yet, and it is slower when Hyper-V is on in Windows too.

**Windows VMs:** the page looks which Windows is in the VM, and says when a release has no Hyper-V, such as a Home edition or Windows 7. The edition comes from the guest agent
while the VM runs, or from the last look into its disk under *Windows drivers*. For all others there is the choice **Hyper-V in Windows**:

- **On** gives the VM the real processor, and hides from Windows that it is virtual. Hyper-V then starts as on a real computer. Neither the virtual IOMMU nor the disks have to change for that. **Off** puts it back.
- Turn it on here first, then turn on Hyper-V in Windows. **Make a backup before that.** With some processors, Windows no longer starts once Hyper-V is on. On an AMD EPYC 7302P, Windows hung with a hidden hypervisor even without Hyper-V, since the updates of January 2026. On a Ryzen 7700 it ran. Each is a single report, and in December 2026 several Windows 11 VMs no longer started after choices on this page were turned on. Try it with one VM first.
- If Windows no longer starts, shut the VM down and choose **Off**. If it still fails, open *Troubleshoot*, *Advanced options*, *Command Prompt* on its repair screen, and type `bcdedit /set {default} hypervisorlaunchtype off`. Don't reset Windows.
- **Windows updates:** with *On* selected, the page compares the exact version of Windows with a list of updates that broke Hyper-V. It says for each whether Microsoft has confirmed it, several people report it, or only one person does. *Read the Windows version* asks the guest agent, or reads the disk of a VM that is off. The page also says when an update waits for a restart.
- That list comes with each release and shows its date. *Get the newest list* reads the newest one from virtual-virtman's repository on GitHub, `virtmenu/hyperv_updates.json`. Nothing about your computer is sent.
- Hyper-V in Windows 10 and 11 can't hand a graphics card on to a VM inside. Microsoft offers that only in Windows Server. Use a Linux VM for it.

The virtual IOMMU is a part of the VM's hardware, so it is added from outside. No program in the VM can do that, not even the helper. Ubuntu 26.04 inside the VM uses it by itself. Other Linux systems can need the kernel option `intel_iommu=on`. virtual-virtman inside the VM says so under *Check this computer*, and adds the option when you set up passthrough there.

A VM with a virtual screen and several cards of its own keeps the one with the monitor for its desktop, and virtual-virtman ticks only the others. In a VM, virtual-virtman never sends you to a BIOS; it says what the computer outside has to change. This worked with a real Radeon card (Ryzen 9 7900X, Ubuntu 26.04, QEMU 10.2.1). It was not tried with an NVIDIA card yet.

## Direct Access: the card's picture in the window

Works with VMs you already have, also when the GPU was passed through with virt-manager.
The monitor on the VM's card keeps showing the picture too. Ubuntu needs a second graphics
source, such as built-in graphics. With only one GPU, the VM has it and Ubuntu has nothing
to draw the window with.

1. Shut the VM down. In Windows, hold Shift while you click *Shut down*, so that it shuts down fully.
2. Open the VM's **Direct Access** and press **Add Deskflow**.
3. Plug a monitor or a dummy plug into the VM's card, and have the card's driver in the VM.

A small helper has to run inside the VM, because the finished picture is in the card's own
memory, which the computer around the VM cannot read fast enough. virtual-virtman puts the helper
in by itself, for Windows 11 and Ubuntu 26.04, and can remove it. It never writes to the
disk of a VM that is on, asleep, or encrypted. For those it offers the helper disc instead, see *By hand* below. Windows 11 often encrypts
its disk by itself.

**All Shot uses the same helper.** Install it from either program, once per VM. The other one
finds it there. It also replaces the separate helper that All Shot had before 1.2.0. Removing
it takes it away from both. In Windows it is listed as *virtual-virtman and All Shot Helper*.
To check that a VM has the genuine one, run this in PowerShell in the VM and compare:

    Get-FileHash "C:\Program Files\Virt Menu Helper\virtmenu-helper.exe"
    590C7C7BB4A1404012C231B1F7C9571B4386FD0FBA426EDF602441916CB78EA8

It has no paid signature, so Windows may warn about it.

- **How the picture travels:** Ubuntu VMs use memory that the VM and the window share.
  Windows 11 no longer accepts the driver this needs
  ([Microsoft's policy](https://support.microsoft.com/en-us/windows/hardware/drivers/the-windows-driver-policy)),
  so there it goes over a private network that ends inside your computer. VMs with Secure Boot need it as well.
  virtual-virtman asks before it creates that network, `virtmenu-picture`, and says what you lose without it. There is one for all VMs,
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
  Ctrl+F11, in full screen and in the window. Another key, and a button that gives the wheel's click back to the VMs: **Settings > Mouse and keyboard > Next VM**. After the last VM comes this computer itself: its own screen shows in the window, like that of a VM. The desktop asks once which monitors virtual-virtman may show.
  With several monitors it is one that virtual-virtman is not on, or the picture would contain itself again and again. The arrow beside **Full screen** chooses another one. It is there to look at: clicks and keys in it do nothing.
  In full screen, the monitor's own desktop comes back in its place, and the same key there leads on to the first VM. For that, the key and Ctrl+F11 are shortcuts of GNOME while virtual-virtman runs and isn't in front. A tick box on the same page
  leaves this computer out.
  While VMs fill monitors in windows of their own, such as on a second monitor, the same keys, the wheel and **Next** in the bar there go through the running VMs on a monitor that no VM has under **Arrange**. A VM that
  has a monitor of its own there is left out. If every monitor has a VM, the others show where the key was pressed, one after the other, and then that monitor's own VM comes back.
  A second button there takes the click with the wheel on this computer's desktop, too, while virtual-virtman runs but isn't in front. Other programs then don't get
  that click, but moving, scrolling and the other buttons never pass through virtual-virtman. A small service (`virtmenu-wheel`) does it, so the first time asks for your
  password. `sudo virtmenu-gpu wheel off` removes the service.
  VMs that have no screen to show, for example because their displays are off, are passed over.
  **Screenshot** in the same bar (in the window: **More > Take a screenshot**) saves what you see as a file in your Pictures folder, without the bar,
  and copies it, so that you can paste it. It works with every display.
  The arrangement comes from the display settings in the VM, and follows when you change it there. In a Linux VM whose desktop is neither
  GNOME nor KDE Plasma, the pointer hops around for a moment instead, because the helper finds out where each screen sits.
- **Copy and paste** works for text with Direct Access, QEMU Screen, SPICE and VNC. virtual-virtman's helper in the VM does it, or SPICE's agent if the VM has that. Copy on
  Ubuntu, click into the VM's screen and paste. The other way round, copy in the VM and click outside its screen. A VM can neither see nor change what is
  copied here while you do not work in it. **Other computers** over Remote Desktop, VNC and MeshCentral do it the same way, in both directions: Remote Desktop by itself, VNC if the server there has
  it turned on and only with the letters of western Europe, and MeshCentral through its agent, which needs xclip on a Linux computer, or wl-clipboard with a Wayland desktop. It does not work with a
  connected computer's own screen. There, and at a sign-in, **Type the copied text** under **More** types it as key presses, also over VNC. **Copy and paste…** under **More** says whether it works for the VM, and what is missing if not.
- **Ctrl+V during an installation:** Windows Setup, an Ubuntu installer, a BIOS screen and a sign-in have nothing that takes copied text. As long as that is so,
  Ctrl+V in the VM's screen types the text on the VM's own keyboard, about 16 characters a second. Esc stops it. Once the helper or SPICE's agent answers in the VM,
  normal copy and paste takes over by itself. After Ctrl+C or Ctrl+X in the VM, Ctrl+V belongs to the VM until you copy something on Ubuntu again.
  virtual-virtman asks first when the text has several lines, is long, or has characters that the VM's keyboard does not have. A Windows product key is typed without its dashes,
  which Setup adds. **Type the copied text…** under **More** does the same for screens where Ctrl+V means something else, and has the choice of the VM's keyboard layout.
  The text is never written to a log.
- **Add Drivers** and **Add Deskflow** are below the screen of every VM, always in the same place.
  *Add Drivers* puts Red Hat's newest virtio drivers into a Windows VM. Linux has its own. *Add Deskflow* puts virtual-virtman's own helper in. It does the work of Deskflow,
  so that program itself is not installed. An older helper, or the same one, is written over without a question. virtual-virtman asks only before it shuts the VM down,
  which a running VM with a guest agent does not need once it is set up, and before it creates the private network.
- **Put in a CD** is beside them. It opens the choice of files at once. The same window takes a disc out again, and offers the CD drive of your computer if it has one. It works
  while the VM runs and while it is off. A VM without a free drive gets one more, and a disc that you put in earlier is swapped. A drive that was added that way goes again when you take its disc out. The driver disc and the helper disc stay in.
- Both look at the VM's disk first. When it is empty, they say that a system has to be installed, and change nothing. When it is encrypted, *Add Deskflow* says so while the VM still runs.
- The window of *Add Drivers* also has **Insert Driver CD**, for every VM. BitLocker keeps virtual-virtman from writing to a Windows disk, but the drivers can still be installed inside Windows, from the CD.
- **By hand:** if one of them fails, the window that says so has a button that inserts the disc. **Insert Deskflow CD** is also always
  below the screen, beside **Put in a CD**, and *Insert Driver CD* is under **More** and in the window of *Add Drivers*. Both are on the page **Direct Access**, too.
  Both start the VM if it is off and always lead to its screen, where the next step stands below the picture. In Windows, open the CD drive and run `virtio-win-guest-tools` or `virtmenu-helper`.
- **The Deskflow CD does the whole job of Red Hat's guest tools, too**, in one installation, if `virtmenu-drivers` is installed on your computer. In Windows, `virtmenu-helper` shows a
  tick for each: the drivers, the guest agent, the SPICE tools and virtual-virtman's helper. A fifth is [usbshare](#usbshare-for-windows). Untick what you don't want. What the VM has already, in the same or a newer version, stays. The first three are Red Hat's own packages, unchanged,
  because Windows only loads drivers that Microsoft has signed. Each has its own entry in Installed apps. In Ubuntu, `sudo sh install.sh` installs the helper, the guest agent and SPICE's agent, the last two from
  Ubuntu. To choose: `sudo sh install.sh helper agent spice`. For scripts in Windows: `virtmenu-helper.exe install /quiet /parts:drivers,agent,spice,helper,usbshare`.
- *Add Drivers* puts the guest agent and the SPICE tools in with the drivers. A running VM only gets the SPICE tools, because its guest agent is what does the work.
- The shared folder driver needs [WinFsp](https://winfsp.dev) in Windows. Red Hat's guest tools don't have that either.
- The drivers are taken from the driver disc if `virtmenu-drivers` is installed, otherwise from Fedora, and the program checks who signed them.
- Other systems show on the VM's own monitor, or over SPICE, VNC or RDP.

**If you see SPICE instead of the card:** the VM may have put its desktop on the emulated screen. Turn the virtual screen off under **Display**,
then let virtual-virtman restart the VM. **Messages** tells you when the card has no driver or no monitor in the VM.

**All screens together:** Direct Access, QEMU Screen, RDP, SPICE and VNC can all be set up on one VM, and the buttons above the screen change between them at any time. The one you choose stays chosen,
also when the VM or virtual-virtman starts again. Every VM shows all of these buttons. When SPICE or VNC is off, its button opens a page that turns it on, or both together. RDP comes from the system in the VM (Windows Pro, not Home), so it is not in the VM's definition. QEMU allows one SPICE and one VNC screen per VM.

## Boot messages

What a VM writes from the moment it is switched on: its BIOS first, then its system. **Boot messages** is under **Display** of every VM. virtual-virtman names known problems
there with what to do, and says so at the bottom of the window when a VM meets one. The last start stays readable, also when the VM is off.

- Every VM can have it, Windows and Linux. The first time virtual-virtman starts a VM without it, it asks to add what is needed to the VM's definition: a serial port that libvirt keeps.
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
- **From another computer:** the page also shows the messages of a VM that runs on a connected computer. They come through SSH. The account there has to be in the group libvirt.
- **When the start waits for the network:** a Linux VM can stand still for a minute or two because one of its network cards gets no address. Boot messages then says so. virtual-virtman's
  own private card is not the reason any more from helper 2.15.0 on: the helper tells the VM's network services its address, only in `/run`, before they start. **Add helper** updates it.
- The files are `/var/log/libvirt/virtmenu-boot-….log`. The group libvirt can read them. What you type in the VM's terminal is in them too, until the next start.

## Mouse and keyboard

Use this computer's mouse and keyboard on the VM's own monitor, as if it stood next to Ubuntu's. This replaces Deskflow for VMs on this computer.
To turn all of this off or on at once, open **Settings**, **Mouse sharing**, in the group *Mouse and keyboard*. Off, the program in the background ends and does not start at the next sign-in.
The grid and the setup of every VM are kept.

Open the VM's **Mouse and keyboard**, press **Add Deskflow**, then **Open the grid** and drag it into place. virtual-virtman puts its helper into the VM and gives the VM a card on the private
network, without a restart if it can. A small program (`virtmenu-share`) then runs in the background after every sign-in, also without virtual-virtman's window.

- Ubuntu's desktop asks at every start, so after each sign-in and each update of virtual-virtman. Turn on the switch in its window, then click *Share*. GNOME 50 cannot
  remember the answer. Turn on *Start without Ubuntu's question*, and virtual-virtman takes the mouse from GNOME directly. That changes no setting of Ubuntu. If GNOME does
  not offer it, for example after an upgrade, the question comes back.
- While virtual-virtman shows a VM in full screen, the edges of all monitors stay closed, and the keyboard stays with the VM. Press F11 first to go to another screen of the grid. Only
  the monitors that you put in place under *Arrange* can be reached in full screen, too.
- The corners of your screens stay closed as well, about 90 pixels from each end. The buttons of a large window are there.
- The edge of full screen: the arrow beside *Full screen* lets you choose what the mouse does at the left, right or lower edge when the VM has another screen there. It stays, it goes on
  to a real monitor at the VM's card, or this monitor shows the VM's next screen. From the VM's own monitor the mouse comes back the same way, or with *Scroll Lock*. The upper edge is always the bar's.
- Full screen as if the VM ran on this computer: the same arrow has a choice with that name. virtual-virtman looks at the real monitors of this computer and how they stand, puts the VM's main
  screen on your main monitor, and each other one where it fits best. With Direct Access and helper 2.9.0 in the VM, the VM's desktop is arranged like your monitors, too, until full
  screen ends. A monitor at the VM's own card keeps its place beside them, and the mouse goes on to it. Tried with KDE and GNOME, but not yet in a real Windows.
- Arrange: press *Arrange* below the list of VMs, or choose *Arrange* in the arrow beside *Full screen*. Both open the same page, on every click. Above are all your monitors on a grid, and below is everything that they can
  show: the screens of every VM, and MeshCentral computers. Drag a screen onto a monitor, or click the screen and then the monitor. *Show* puts all of it in full screen at once. The keyboard
  follows the mouse from one to the other. *F11* ends it, and so does the bar at the middle of each upper edge. This computer's own monitors stand as in its display settings, and follow when those
  change. You can drag them in the first step, too: the display settings then change to match, and GNOME asks whether to keep that. Monitors at a card that a VM has wait beside the grid until you drag them to their place once. They appear while that VM runs with the helper, and stay on the page afterwards. With
  helper 2.9.0, virtual-virtman knows them by their serial number, so one with cables to both counts once. Another VM's screen gets to such a monitor through the VM that has the card, which could see
  it. The page says so when you put a screen there. A MeshCentral computer can go there, too. Its keys then go by their place on
  the keyboard. RDP doesn't work on this page yet.
- The mouse on all monitors: a VM's monitor that was put in place there is reached like one of this computer's. Push the mouse over the edge where it stands, and it goes on at the same height,
  with the keyboard, and on to the next VM's monitor or back. This works without full screen, and while a VM or the arranged screens fill
  your monitors. Putting the monitor in place is enough: a VM with the helper then gets its square under *All VMs*, *Share Mouse* by itself. The delay and
  double tap chosen there don't count between these monitors. *Super+Shift+Escape* always brings the mouse back. A button on the page turns it off.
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
  screen is open in virtual-virtman, because a connection just for that could show a message to the person there. This computer's own desktop has none, and neither does a VM that is off.
- One VM on the monitors that you chose: what a VM has under *Arrange* is also where its own full screen goes, on one monitor or on several. *Full screen of …* on the page shows this VM alone.
  It is about the VM on the monitor that you clicked, or the one whose screen was open before. That VM has all its possible screens in the list, also those that it doesn't have now.
  In the arrow beside *Full screen*, choosing one monitor moves the VM's place there. The other choices there leave the arrangement as it is, until you put that VM on a monitor again.
  What you chose earlier under *Choose where each screen goes…* is on this page now. If the arrangement had something else for the same monitors, it is under *Saved arrangements* instead.
  A monitor at the VM's own card shows its own screen by itself, so just put it where it stands. One
  at another VM's card can show a screen of this VM, too. If you choose only such monitors, nothing opens on this computer's own, and virtual-virtman stays as it is; F11 on the VM's page
  ends it. With helper 2.9.0, the VM's desktop is arranged like your monitors until full screen ends, so the mouse goes on over every edge,
  also onto the monitors at VMs' cards and back. Where a monitor stands above, it goes up along the whole edge, and the bar comes when the pointer rests at the middle of the edge for a moment. With RDP, Windows makes a screen for each of
  this computer's monitors that you chose. SPICE and VNC use one monitor. Tried with simulated monitors so far.
- More screens for a VM: a VM offers as many screens as its graphics card has monitors. *Add a screen to a VM* on the page gives it another one without a cable.
  First its virtual screen joins the desktop, at once. After that, each step adds a virtual video card, which is there after the VM was off once. This needs Direct Access. Take such a card out
  again under *Display and sound*. Not tried with Windows yet.
- MeshCentral computers in the arrangement: the page shows the servers first. Double-click one for its groups, and a group for its computers. That connects to none of them.
- **A MeshCentral computer with several monitors** shows its first one. After the first time that virtual-virtman has shown it, each of its monitors is in the rows by itself, such as *office-pc: LG TV*, and
  so is *all in one*. Two of them can be on two monitors at once.
- **Match its size**, beside the drawing when a VM's screen is chosen, asks the VM for the size of the monitor, so that no black bars are left. It works for a VM without a card of its
  own that has a VNC screen. For others, choose the size inside the VM.
- While the mouse is on another screen, this computer's own pointer is hidden. It comes back with the mouse, also when virtual-virtman is stopped or fails.
  With helper 2.14.0, a VM's own pointer is hidden in the same way once the mouse has left it, and also comes back when a mouse of the VM's own moves. Deskflow and Barrier do this by themselves.
- *Scroll Lock* keeps the mouse in the VM for games. *Super+Shift+Escape* always brings it back. A VM that hangs loses it after about three seconds.
- The grid shows this computer in the middle, the VMs, and computers with Deskflow or Barrier. The pointer goes from each screen straight to the next one in its
  row or column. It passes over gaps and over whatever is off. There is always a free row and column around what is there, and more come while you hold a screen at
  the edge. The squares shrink so that all of them stay in the window, as far as the names stay readable. Beyond that, the grid scrolls. Point at a square to see its
  whole name. The grid is under **All VMs**, **Share Mouse**.
- A VM is shown with its title, also when it joins with Deskflow or Barrier, and the grid follows when you change the title. Copies of a VM, which have the same name and certificate, get a square each. A VM that joined with the helper and with Deskflow counts once.
- To remove a VM or computer, click it in the grid, then click **Remove** below the grid. The Delete key does the same, and so does **Remove** in the menu of a right click. It asks first. A VM itself is not deleted.
- A VM with virtual-virtman's helper is in the grid by itself, unless you removed it there. When **Add Deskflow** has put the helper into a new VM, virtual-virtman
  opens the grid with that VM marked, so that you can drag it to where its monitor stands.
- Right click a square and choose **Edit** for its settings, as Deskflow's server has them: name, other modifier keys, dead corners and fixes. A VM's new name is
  its title everywhere. **Settings for all screens** has the switch delay, double tap, copied text, hotkeys and the locks. Hotkeys work while the mouse is on another screen.
- To add a VM or computer, drag the empty computer below the grid into a free square. Its setup opens: choose a VM, or allow a computer with Deskflow or Barrier.
  The square stays in the grid until that is done. Click it to go on with the setup or to remove it.
- Copied text goes along with Windows and KDE, not with GNOME inside the VM.
- The VM's part can only send copied text right after the mouse was in it, and nothing else. It needs the helper 2.1.0 or newer.

### Computers and VMs with Deskflow or Barrier

Off until you turn it on under **Mouse and keyboard** in the menu. Then virtual-virtman is the server for clients with Deskflow, Barrier 2.4 or newer, or
Input Leap, on VMs and on other computers. Type the address that the page shows into the client, and allow the client on the page.

- It listens on port 24800, or on another one that you choose on the page. A computer that you have not allowed gets nothing. Each one is known by its certificate.
- A computer in your home network with TLS turned off in its Deskflow can join, too. The page says that it does not encrypt and asks you for that computer alone.
  Others in your network could then read what you type and copy there, passwords too. It is known only by its name and address, so with a new address it asks
  again. Once you turn TLS on there, allow it again, and it takes the same place in the grid. A VM on a network that ends inside this computer needs no encryption.
- Mouse, keys and copied text work. Files do not.
- Deskflow 1.26 on X11 scrolls two steps for each one. That is a mistake in Deskflow, which newer versions have corrected.

## USB devices

Below a VM's screen is the list of all **USB devices** that are plugged into this computer, in the same place for every VM. Click one to choose it, hold Ctrl for
several, and press **Add** or **Remove** beside the list. A running VM gets them at once. Nothing has to be edited by hand: virtual-virtman also writes them into the VM's
XML, so the VM gets them at every start, and it starts as well when one is not plugged in.

- What is free is at the top. Below it is what is in use: by this VM, by Ubuntu itself, or by another VM. The end of each line says which.
- **Add** alone moves a device: whoever uses it gives it up, this VM gets it, and the line below the list says from whom it was taken. A VM that loses it no longer gets it at its next start either.
  virtual-virtman only asks first when a VM or another computer uses a drive, because files that are open there can be damaged.
- **A device stays in the list** while somebody else has it, with the name of who has it. While an adapter restarts, its line says *away for a moment*. It goes 15 seconds after the device was pulled out.
- The list reaches down as far as the window has room, and scrolls when there are more.
- Below the list you read what matters about the chosen devices and what came of a click, for example that Ubuntu loses its keyboard, mouse or network.
- A stick or drive that is open in Ubuntu is ejected first, also when a VM gets it at its start. If files on it are open, virtual-virtman names the program, and you can take the drive anyway, or start the VM without it.
  Only a drive that Ubuntu itself runs from can't be added.
- Before a VM gets a device, virtual-virtman takes this computer's driver off that one device, and puts it back when you remove the device or the VM shuts down. Other devices with the
  same driver keep it. *Add* and *Remove* can [ask for your password](#the-administrators-password) for this, a VM's start and shutdown do not.
- **Bluetooth** adapters can need more. After *Add*, virtual-virtman asks whether Bluetooth works in the VM. *Unload it and add again* unloads the whole Bluetooth driver of this
  computer, and does so from then on for this adapter. It stays loaded while another adapter here uses it. The file `/etc/virtmenu/usb-whole-driver` lists such adapters.
- When a device does not work, press **Record…** beside the list. It shows each step with its time: what virtual-virtman did, when the device restarted, what this computer's kernel said, and what the system in the VM says about it,
  such as the code of Windows' Device Manager. The part from inside the VM needs the guest agent. *Copy* and *Save…* are for sending it to somebody. Names, network addresses and serial numbers are left out.
- A device that restarts by itself goes back into its VM. So does one that you unplug and plug into the same port within 15 seconds. After a longer time it stays with Ubuntu, and you press **Add** once more.
- **Paired Bluetooth devices stay paired** when the adapter moves between running VMs and this computer. A headset only remembers its last pairing with an adapter, so virtual-virtman notes the newest one when a system gives the
  adapter up, and puts it into the next system before that gets the adapter. The device has to be paired once in each system. virtual-virtman asks before
  the first time, and nothing is read or changed without a yes. The answer can be changed under **General**. It needs the guest agent in the VMs, and works for classic Bluetooth, such as headsets and
  speakers. Bluetooth Low Energy, which many newer mice use, still needs pairing after each move. A VM that starts with the adapter gets no newer pairing. The keys are in `/var/lib/virtmenu-usb/bluetooth-keys.json`,
  which only root can read, and not in any report.
- After *Remove*, a Bluetooth adapter is **kept free for a minute**, so that no driver of Ubuntu starts it up before the next VM gets it. Then Ubuntu has it back by itself. For having it back at once, choose it below
  *This computer* and press **Add**.
- A device stays chosen when it moves, and its line stays where it is. When you open another VM's list within three minutes after *Remove*, the device is already chosen there. The list is sorted when it is opened.
- Of two devices of exactly the same model, a VM's settings can't say which one is meant. Those can only be added while the VM runs, and only until it shuts down.
- A click on **USB devices** folds the list away, for all VMs.

### USB devices of other computers

Devices that are plugged into other computers are in the same list, each with the name of its computer. **Add** brings one to the VM over the network, **Remove** gives it back.
Below **This computer**'s own screen, *Add* brings it to this computer itself. When the connection breaks off, it is built again by itself, and the VM gets its device back.

- **Each device is in the list once**, with who has it now: a VM, a computer, or nobody. To move one, open the screen of the VM that should have it, click it and press **Add**, wherever it is in use.
  **Remove** only takes it away from whoever has it. It also takes it out of the settings of the VMs on that computer, so that none of them has it again by itself.
- When a computer doesn't answer, its devices stay in the list with that remark, until you close virtual-virtman. A VM that is off has none, because its devices are back at its host.
- What usbshare has given to a computer, **Add** can only take from there if virtual-virtman brought it there. Otherwise it says who has it, and you take it back in usbshare. Linux's `usbipd` doesn't list what is in use, so
  virtual-virtman keeps such a device in the list as *in use there, or unplugged*.
- Equal dongles are separate devices, so each has its own line. Two lines become one only when it is certain that they are the same device: when a connected computer is also a VM here, or is connected twice.
  That needs the USB part of this version on the other computers. *Add screens (VNC), USB devices and calling home to all connected computers…* replaces an older one.
- **Computers of the page Connect** share theirs when *Use their USB devices, too* is ticked there. virtual-virtman need not be installed on them: Connect puts one small program there with the same login.
  For computers that are connected already, right-click **Connect** and choose *Add screens (VNC), USB devices and calling home to all connected computers…*. Everything goes through SSH, so it is encrypted and no port is open.
- **Computers with usbshare** in the home network appear by themselves. If one asks for a password, the button **Network…** beside the list takes it. usbshare on this computer already knows some
  passwords, and those are used. usbshare 1.0.27 was tested, and nothing has to be changed in it. **Network…** also adds a computer by its address, forgets one, and turns the search off.
- <a id="usbshare-for-windows"></a>**Windows computers** take part with usbshare for Windows, which the installation of virtual-virtman's helper brings if the package `virtmenu-usbshare` is on your computer. That package is not on the release page yet.
  For a real PC, **Network…**, *Set up a Windows PC for this…* saves the installer as one file. Double-click it on the PC and run `virtmenu-helper`. It sees that this is no VM and only ticks usbshare.
  In a VM, *Insert Deskflow CD* has the same installer with usbshare not ticked, because virtual-virtman plugs devices into a VM without it. You can tick everything everywhere.
  In Windows, usbshare adds the USB driver usbip-win2, opens TCP 3240 and UDP 3241 in the firewall, and runs from every start. Set a password in it before you share a device.
  A device that is plugged into the Windows computer can only be shared after it got the WinUSB driver with Zadig, and Windows itself can't use it until that is undone. Not tested on a real Windows yet.
- **Other USB/IP programs**, such as Linux's `usbipd`, are added by their address in the same place. They have no password and no encryption.
- The other way round, *Share the chosen devices with usbshare and USB/IP…* offers devices of this computer to those programs. With a password, only usbshare can take them. If usbshare runs on this
  computer, choose the devices there, because only one program can have the port 3240.
- While another computer has a device of this one, the list says who, and **Add** below this computer's own screen takes it back. It is then no longer shared with usbshare, which would take it again at once.
- Linux needs its own modules `usbip-host` and `vhci-hcd` for this. Ubuntu 24.04 has them in the package `linux-modules-extra-` with the kernel's version, Ubuntu 26.04 always has them.
- Cameras and sound can stutter over Wi-Fi.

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

If this computer has more than one monitor, full screen opens on another one than the main one, or on the one that you gave the VM under *Arrange*. Only the VM's picture goes there, and virtual-virtman
stays where it is, ready to use. If virtual-virtman's window is on that monitor itself, the window becomes the full screen. virtual-virtman's window is never moved to another monitor. RDP and SPICE have one connection, so their picture itself goes to the other monitor meanwhile and comes back afterwards. The arrow beside *Full screen* lets you choose a monitor for
each VM, also the main one, and virtual-virtman keeps that.

If this computer has only one monitor and you chose nothing for the VM, full screen looks for another place in this order: a monitor at the graphics card of another running VM, where nothing else shows; the monitor at the VM's own card, where the VM is already,
so virtual-virtman says so and offers to fill this computer's monitor as well; and then this computer's monitor. For monitors at VMs' cards, the helper has to run in the VM that has the card. F11 ends it, in virtual-virtman and on that monitor. With RDP, it is always this computer's monitor. *Arrange* still starts on the main monitor.

A VM that has a place under *Arrange* always goes to that monitor, whichever it is. A VM without one goes before those that have one: with *Full screen* or *Set Screens*, it takes a monitor also when another VM is arranged there. That one comes back when the first is taken off or ended,
and when you open it and press *Full screen* or *Set Screens*. The saved arrangement doesn't change.

## virtual-virtman on a VM's own monitors

### Take a whole monitor

A running VM can lend one of its monitors: **On this VM's monitors**, **Show**. Another VM's screen or virtual-virtman then fills that monitor, while the VM keeps running underneath. **Give back**, or
Scroll Lock on that monitor, ends it. It is the same for Windows and Linux.

- It needs helper 2.7.0 in the VM that the monitor belongs to, which **Add Deskflow** brings. In Linux, somebody has to be signed in.
- What is shown goes through the VM that lends the monitor. A harmful program there could see it and use it. virtual-virtman says so before the first time.
- A VM with Direct Access is shown straight from its graphics card, and one without over its VNC screen. If it has several screens, choose which one.
- Two VMs can swap their monitors, so that each shows the other. In Windows this needs helper 2.11.0 in both: it leaves the picture that covers a monitor out of what it sends. A Linux VM or an
  older helper sends the covering picture too, so the monitor shows that one, and in a swap both change only every few seconds.
- The monitor also goes back by itself: when the VM that is shown is turned off, when monitors are plugged in or out, when virtual-virtman closes, and within three seconds when it hangs or crashes.
- The picture arrives a little later than on a monitor of this computer. How much, for each step, is in the Debug report under *Monitors taken from VMs*.
- Ctrl+Alt+Del always goes to the VM that lends the monitor. Sound does not move with the picture.

### In a window of the VM

The monitors that are plugged into a VM's graphics card can show virtual-virtman, too, so that you can start and switch VMs from there. It is off until you turn it on for a VM: **On this VM's monitors**, in the
column of the VM. It is the same for Windows and Linux.

- It is a second virtual-virtman of its own, not a copy of the first window. It runs on this computer, and the VM's web browser shows it. **Put the icon into** the VM makes an icon there, and it can open by itself at each sign-in.
  The VM's guest agent puts it there, or virtual-virtman's own helper from version 2.8.0 on, so a VM without an agent can have it, too.
  The monitors of all running VMs stay a part of this computer's desktop from the start, also without a program there, so any window can be dragged to any of them with the mouse, without the drawing. The colour of *Move*
  shows it, and a click turns it off. Nothing opens by itself before you have pressed *Move* once.
  The monitors of a VM that starts later come by themselves, a few seconds after its helper answers. A single
  monitor that you give back on the VM's page, or with Scroll Lock there, stays the VM's own until you drop a program there in the drawing, or turn *Move* off and on.
  *New windows at mouse*, below the drawing and under **Settings > MoveIt**, lets a program that you start appear on a VM's monitor while the mouse is there, as GNOME does it. When it is off, the program appears on this computer's
  main monitor. Dialogs stay with their window, and you can still move everything afterwards. Turning it off needs signing out of Ubuntu and in again once after the update that brought it.
  *Click to Front*, below the drawing and under **Settings > MoveIt**, says which window is on top there. With it, a click on a window of the VM brings it in front of this computer's programs, and a click on one of the
  programs brings them back, all of them on that monitor together. If a VM's window hides them completely, choose one of them on this computer, for example with Alt+Tab. When it is off, they stay
  on top. It needs helper 2.24.0 in the VM, and signing out of Ubuntu and in again once after the update that brought it. In Linux VMs the programs always stay on top, because the desktops there
  don't let other windows between.
  *Capture Alt-Tab*, below the drawing and under **Settings > MoveIt**, says whose shortcuts count while the mouse is on a VM's monitor. With it, that VM gets Alt+Tab, the Super key, Print Screen and all keys of *Send
  Key*: Ctrl+Alt+Delete, Ctrl+Alt+Backspace and Ctrl+Alt+F1 to F12. The whole keyboard goes there with them, and a click on a program brings it back. Ctrl+Alt+Delete is pressed on the VM's own keyboard, because Windows
  takes it from nothing else. Windows does nothing with Ctrl+Alt+Backspace and most of the Ctrl+Alt+F keys by itself. While you work in the VM itself, all other shortcuts go there, too, except Ctrl+Print and Ctrl+Shift+Print, which are All Shot's, and Super+L, which locks this
  computer, and the keys for sound and brightness. Alt+F4 in a program closes that program. When a VM's window hides a program completely, move the mouse to one of this computer's own screens and press Alt+Tab
  there. It works only while the VM's own desktop stays in sight around the programs, and it needs signing out of Ubuntu and in again once after the update that brought it. With helper 2.25.0 in a Windows VM, the
  window that you choose with Alt+Tab also comes in front when it was the VM's active one already. When it is off, nothing changes for Ubuntu's shortcuts.
  *Dragging*, below the drawing and under **Settings > MoveIt**, says what a VM's monitor shows of a window that you drag there with the mouse: *Live*, all of it as it changes, *Frozen*, the contents it had when the drag began, or *Frame only*, a
  frame that shows where the window will be. The last two send far less. With *Frozen*, the contents are renewed once when the hand pauses after the window came from another monitor. This computer's own monitors
  always show the window as GNOME draws it. After an update from a version before this one, sign out of Ubuntu and in again once: until then GNOME can't say when you drag a window or let it go, so *Frozen* and *Frame only* don't work properly, and a line below the buttons says so.
- Pictures for a taken monitor go to the VM packed from helper 2.10.0 on, which makes changes appear sooner. virtual-virtman tries now and then whether they
  arrive sooner without packing, and keeps what is faster. Photos and videos can't be packed much, so they depend on the VM's card on the private network: a simulated Intel card (e1000e) lets about 10 full HD pictures
  through in a second, and virtio many times more. *Messages* at the VM tells you when it has a slow one. Windows needs the driver NetKVM before you change the card.
  From helper 2.18.0 on, only the part that changes is sent. When large pictures take more than 25 ms to a VM, a film goes in the colour form that films use anyway (4:2:0), which is little more than a third of the data
  and lets a full HD film with 24 pictures a second through the simulated Intel card, too. The exact picture follows as soon as it rests. This needs `libyuv0`. *Debug report* shows for each monitor how many pictures
  were made, sent, shown and lost in each second.
  From helper 2.20.0 on, a film for which the exact pictures take too long goes as JPEG pictures, which is how MeshCentral sends a screen: about half a megabyte for a full HD picture instead of 3 to 8. The exact picture
  still follows as soon as it rests. It needs `libturbojpeg0`. *Move Programs* has buttons for the ways below the drawing, and a click counts at once, also while a film plays: *By itself*, *JPEG* for MeshCentral's way with every film, *RDP*, or *VNC*, which always
  sends every pixel exactly. RDP's way is only the picture format of Windows' Remote Desktop (RemoteFX): it goes straight over the private network to the VM, without a sign-in and without encryption. *Debug report* also says which graphics driver Windows uses for each of its monitors that shows something.
  *Speed test*, below the drawing, tells which way suits this computer. It plays a made-up film on a VM's monitor for about half a minute, times each step of every picture, and takes off what a premium computer needs
  as well. What is left is what this computer loses there. The best case is calculated from published figures, and the page says so. The result of a faster computer can take its place. The test also looks at memory
  and the disk: how fast they are, how much memory the VMs leave, and whether anything had to wait for them. After that, a window plays a film on that monitor through this computer's desktop, first with this one alone and
  then with the monitors of all VMs, and the test counts how many pictures the window drew, how many GNOME handed over, and how many the VM showed. *Watch while I play a film* only looks at memory, disk and processors, for one minute with a real film. While pictures run,
  the test only reads the clock and counts in memory. It plays the film with the measuring on and
  off, and says what the measuring itself costs. When the test on a VM's monitor has finished, the result is saved and the best way for films is
  chosen, without a press. A button goes back to the way from before. The test goes on and saves while
  another page is open, so you can load the computer meanwhile. The results stay on this computer, in `~/.config/virtmenu/speed`. Without a VM or a window, `virtual-virtman-speed` runs the same test in a terminal. `virtual-virtman-speed help` lists the rest.
  From helper 2.21.0 on, the pictures of a film are shown at even distances: each one waits up to 25 ms, so that a slower one doesn't make the film jerk, and in Windows each picture is painted right after a
  turn of the monitor and stays for its right number of turns. The extra monitor gets as many turns a second here as the VM's own one has. A monitor with 120 turns shows films most evenly, because
  24 pictures a second fit into 120 and not into 60. Sound that this computer plays can be ahead of the picture by a few hundredths of a second. The Debug report shows for how many turns each picture was seen.
  While a VM's monitor is added or given back, Ubuntu moves all monitors and windows around for a moment. This computer's own monitors keep a still picture until that is over, usually for less than a
  second, so that nothing flashes up on the wrong one. The mouse and the keys go on meanwhile. After an update this begins once you have signed out of Ubuntu and in again.
  The window that you work with also stays in front meanwhile. Ubuntu makes its desktop icons anew after each such change and then brings any window forward, so yours could fall behind another one for about a second.
  Another window that you click or open yourself comes in front as always. This, too, begins after one sign-out.
  From helper 2.19.0 on, there is the button *Windows gfx* under **Settings > MoveIt**: the VM's own graphics card puts the pictures on the monitor, through Direct3D in Windows. It is off at first, because it is new. When the card can't do it, the processor
  draws, as before.
- If you start another VM from there that needs the same graphics card, the VM that shows the window has to shut down, and the window goes away with it. The virtual-virtman on the computer itself then starts the other VM.
- **Whoever uses that VM can then do in virtual-virtman whatever you can**, and so can a harmful program in it. What needs your password asks on this computer's own screen, each time, unless you chose [Never again](#the-administrators-password).
- Only a VM with this turned on gets in, over the private network that ends inside this computer, and with a code. Turning it off ends it at once.
- virtual-virtman has to be open on this computer. VMs show there over VNC, without sound. Direct Access stays with the first window, and SPICE goes to whoever opened it last.
- It needs `tigervnc-standalone-server`, which comes with virtual-virtman's package. The page in the browser uses [noVNC](https://novnc.com).

## Programs on a computer without MeshCentral

**Move Programs > Mesh > Add a computer without Mesh** is for a computer that has no MeshCentral agent, such as one with NetBSD. With its address, an account that is root or may use sudo, and the password,
**Connect** does everything over SSH. Without an SSH server there, **Save the folder** writes a folder that you carry over: run `sh install.sh` in it as root, or `install.cmd` in Windows, bring the folder back, and
press **Read the answer**. Only a computer whose answer was read can connect. It calls this computer at port 47790, which a firewall here has to let in. `virtual-virtman-helper off` takes the helper away there.

## MeshCentral

The computers of a [MeshCentral](https://meshcentral.com) server have a list of their own. The button **MeshCentral**, at the bottom right, puts it in the place of the list of VMs, and **All VMs** or **VM Info** brings the VMs back. It works like
that list: those that are on are green, a click chooses one, and **Launch**, or Enter, opens its screen in the window, with mouse, keyboard and full screen like a VM's.

- **Servers, groups, computers:** the list starts with your servers. A double-click on one, or Enter, shows its groups, and on a group its computers. The first line leads back, and so does Backspace. The heading says where you are.
  Looking around connects to no computer, so nobody is told. The **Search** field above looks for names, groups, systems and servers everywhere. Enter goes to the first one found.
- **Several servers:** as many as you like, each with its own address and sign-in. virtual-virtman is connected to all of them at the same time and connects by itself at every start. The settings of each have a tick for that, and the
  buttons **Connect** and **Disconnect**. A server that you set up on this computer is connected at once, unless its account still needs a second step.
- **Computers that call home:** Connect can put MeshCentral's agent on a Linux computer, with **Calling home, through your MeshCentral server**. The computer then connects to your server by itself, also after a
  restart, so you reach it from anywhere and no port has to be opened at its end. You choose the server and the group. For computers that are connected already, right-click **Connect** and choose *Add screens (VNC), USB devices and
  calling home to all connected computers…*. **Take off…** there removes the agent again. Its line in the list MeshCentral stays until you delete it on the server.
  Know this first: whoever may use that group on the server has full control of the computer, as root. The agent comes from your own server and goes through SSH, so the computer downloads nothing. A computer that calls another
  MeshCentral server already is left alone unless you tick the replacement. The server has to be reachable from that computer under the name that is in its settings.
- **The column beside the list** has everything else: connecting to a server, the settings of each, and setting up a server.

**A remote session.** **Remote Session**, below the list, opens the computer that is chosen in the list, or lets you choose one. **Choose another client** in the column, or the button with its name below the large window, changes to another at any time. Its screen is in the large window, and the column beside it has its categories, with what is known below each. They are
the same for Windows and Linux. A click opens one in the large window, and the first line brings the screen back.

- **Health check:** room on the disks and their health, memory, temperature, updates, restart, services, errors in the log and protection, on one page. What needs a look is marked, and a click leads to more about it.
- **Hardware, Disks, Network, Programs, Updates, Errors in the log, People there:** what the computer says about itself. virtual-virtman asks when you open it and when you press **Ask again**, and not in between. Nothing is installed
  there. Services of Windows that stop by themselves, and the many errors in its log that mean nothing, are listed but not marked. The health of disks in Linux needs the program smartmontools on that computer.
- **Tasks and Services:** end a task, start, stop and restart a service, whether it starts with the computer, and its log. Before something that could cut you off, it says so and lets you decide.
- **Terminal:** as administrator or as the person who is signed in, in Windows also with PowerShell.
- **The buttons below the large window** are what MeshCentral can do, the same on every page: files, a message, copied text, power and its own web page. **Files** and **Web page** open in your web browser.
- **Your programs, below its screen:** this computer's monitors with the icons of your programs, and beside them the monitor of the other one. Click a program, then that monitor, and it goes there. Dragging works as well. **Browse…**
  starts a program that isn't open yet, or opens a file, and sends its window there. It needs the helper on that computer, which **Connect** installs after asking.
- It needs the right to run commands on that computer (Remote Commands) from whoever runs the server, and the server writes down each question. Macs show their screen and the terminal so far.

- **MeshCentral > Connect to a server**: the address, your user name and your password. A code is asked for when your account has two steps. Your password is used once. The server then gives virtual-virtman a sign-in
  of its own, which is kept in your desktop's keyring and can be deleted on the server under **My Account**.
- The list follows the server by itself: new computers, new names, and which ones are on. When two have the same name, the one that is off says when it was there last. It is mostly an old entry from before
  a new install, and only you can take it off, on the page of the server. A lost connection to the server, or to a computer whose screen is open, is noticed after about 20 seconds, and virtual-virtman connects
  again by itself. Until then the page says so.
- **The computer you are at**, if it has two or more monitors, opens with one that virtual-virtman is not on, also when you move the window or go to full screen. Otherwise the picture would contain itself again and again. The arrow
  beside **Full screen**, or the numbers in the bar of full screen, choose another one or all.
- A computer that is off can be woken, and its screen opens by itself when it comes on. **More** has restart, sleep and shut down, and copies text in both directions. **Type the copied text** also works at a
  sign-in screen.
- Pause, a click with the wheel, Ctrl+F11 and **Next** go round among the computers of **one group** that are on: the group whose computer shows, or whose list is open. They never lead to another group or to a VM.
  **Stops of the Next key**, in the column beside the list, has a tick for each computer that they stop at. The VMs have their own round, without MeshCentral.
- **Settings of** the server: picture quality, speed, whether letters go as keys (some games need it), and, for all of its groups at once, which computers the key stops at.
- **MeshCentral > Set up a server on this computer** installs one behind the nginx that runs here already, under a web address of its own. It adds one site and leaves the others alone. It goes into `/var/www/meshcentral`, which only its own user can look into; an install in `/opt/meshcentral` moves there. A certificate that certbot has for the address is used as it is. If nginx has a site for the address already, a tick lets MeshCentral's take its place, and taking the server off brings yours back. Two-step sign-in is required unless you choose otherwise, also later (in a terminal: `--two-step off`). nginx has to approve the
  new site before it is used, or the old state comes back. The same page takes it off again. In a terminal: `sudo virtmenu-gpu mesh-setup install mesh.example.com`.
- **A server that is here already**: fill in the page again with the same address. What says **As it is now** stays, so only what you choose changes.
- **Its database**: MeshCentral's built-in one, or MySQL or MariaDB. On the setup page, or with `--database existing|new|builtin`. **A database that exists** takes its address, name, user and password. **A new one** is made
  in the MySQL of this computer, which is installed if it is missing, with a user and a made-up password of its own. An empty database gets everything that the server has. Before that, a copy of the server's data goes to
  `/var/www/meshcentral/before-database-change-…`, and if anything is missing afterwards, the server goes on with the old database. A database that has a MeshCentral already is used as it is and never written over; if the
  server has accounts as well, that needs **Use what is in the database** (`--take`). Its computers only come back if the server also has the keys that it had then, in the old `meshcentral-data` folder.
- **Wayland**, which Ubuntu 26.04 has: the agent for Linux that server 1.3.3 hands out by itself can't show it, so the setup makes the server hand out a newer one. Computers with the older agent get it by
  themselves when they connect. It is the MeshCentral project's own test build, unchanged. It can end when a screen is opened and closed quickly; Connect therefore puts a restart rule beside it, and for other computers `wget -qO- https://YOUR-SERVER/c | python3 - rule` in the Terminal tab does (`rule-off` undoes it). A server that was set up with the agent that virtual-virtman had changed, before 1.125.1, keeps it until you choose. The choice **Wayland desktops of Linux computers**, or
  `--wayland project|off` in the command, changes it later. **Updates of the server**, or `--updates off|button|auto`, says who may update the server itself; with `off`, security fixes
  don't come either. When a computer's screen stays away, run `wget -qO- https://YOUR-SERVER/c | python3` in its Terminal tab: it says why, also when an NVIDIA driver was updated and the computer has to be restarted. A server that somebody else runs needs the same change there.

## The administrator's password

Passthrough, networks, USB devices, disk images and some other things can only be changed by the administrator. **Settings**, **virtual-virtman itself**, **Administrator's password** has how often you are asked:

- **Once, until virtual-virtman closes** is the usual one. The first change asks. After that a small program, `virtmenu-gpu keep`, stays as root and does what this one window orders. It ends with the window, also after a crash. Other
  programs can't reach it.
- **Each time** leaves it to Ubuntu, which asks for each change and usually remembers the password for about five minutes.
- **Never again** stays after a restart. It writes a rule for polkit, `/etc/polkit-1/rules.d/10-virtmenu.rules`, for your account at this computer's own screen. **Every program that you run, also a harmful one, can then use
  `virtmenu-gpu` as root without asking you**, and with that take over this computer or destroy its data. Other programs that need the administrator still ask. Removing virtual-virtman removes the rule, and a restored backup of the
  settings does not bring it back. In a terminal: `sudo virtmenu-gpu password never`, and `sudo virtmenu-gpu password ask` to be asked again.
- **Give the permission back now** makes the next change ask again. What is being done at that moment is finished first.

A backup of the settings that is made in a terminal, and virtual-virtman's window on a VM's monitor, ask each time, unless you chose the third one.

## Text and screens

Text is two sizes larger than Ubuntu's. All colours are those of your desktop, light or dark, and follow the accent colour that you choose in Ubuntu's settings. Text on a
page is made lighter or darker where it needs that to stand out, to a contrast of at least 7 to 1. What is highlighted and the main buttons stay as the desktop has them.
The window opens on this computer's main monitor, in the place and size that it had. Only you move it to another one, by dragging it. After full screen, or when a monitor was off, it comes back to
where you had it. The next start is on the main monitor again.
- **Every text of virtual-virtman's own pages can be copied**, also in questions and messages. Mark it with the mouse and press Ctrl+C. A click with the right mouse button on a text or a list has
  **Copy** and **Copy this whole page**, which takes everything that can be read there, but no passwords. In a list, Ctrl+C copies the highlighted lines. The line at the bottom says when something was copied.
  In a VM's screen, Ctrl+C and the right mouse button belong to the VM as before.

## XML

A whole VM, each part of it (under **Details**), networks and storage pools have an XML
editor. The text gets all the space, with buttons, problems and notes below it. It has colours, undo, find and replace (Ctrl+F, also with regular expressions),
go to line (Ctrl+G) and a choice of font, and it can open in a window of its own. libvirt
checks the text before it is saved. A volume's XML can only be viewed.

## If something goes wrong

**Debug** in the title bar is the quick one, while virtual-virtman is being tested: one press copies a report about the screen that is open now, and one large word says *Copied*. Paste it into the chat with Ctrl+V.
It has what matters for that screen first, then the versions, monitors, how the run before this one ended, and the newest lines of the log, and never more than about 60 thousand characters. It also works while a question or an error is open, and in full screen
the same button is in the bar at the top. Passwords, codes and your notes are left out. Turn it off in Settings under *Notes, the back arrow and the log*.

**Debug report** is at the top of the page **Messages**, on every error message and in the menu. Make it while something goes wrong: it also says which programs are late with their sound at that moment. For a VM it also says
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
