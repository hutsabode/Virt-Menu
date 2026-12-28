# The helper that Virt Menu and All Shot share: Linux 2.6.5, Windows 2.6.1

One program per VM serves both. It is Virt Menu's helper plus All Shot's still pictures. Both packages ship the files in
`bin/` byte for byte, so there is one SHA-256 to check (`SHA256SUMS`). Do not rebuild them for a package. Changes go
into `source/` with a new number in `version.h`, and then into both packages.

**2.6.5 (Linux only):** asks X11 desktops (XFCE, Cinnamon, MATE) for their screen layout through xrandr, and works out a screen's place from the others when it can't be measured. A VM with 2.6.4 needn't be renewed. Tested on Xorg with openbox and in a KDE VM by the multiple screens thread.

**2.6.4 (Linux only):** passes over screens that KDE lists as switched off, which made it lose the places of all others, and says in its log why places are not known. Pictures for All Shot carry the places and the size of the desktop. Tested in KDE and GNOME VMs by the multiple screens thread, not with a real NVIDIA card.

**2.6.3 (Linux only):** asks the desktop for its arrangement also when it sees only one screen, so a second one that it cannot see no longer stretches the mouse. Tested in KDE and GNOME VMs, not with a real NVIDIA card or All Shot.

**2.6.2 (Linux only):** measuring with the pointer stops as soon as the desktop has said where its screens are, and a screen that the desktop leaves out no longer spoils the places of the others. Tested in KDE and GNOME VMs.

**2.6.1:** tells the monitor's own name (inside the field for the card's name, see `picture.h`). The VNC part of 2.6.0 is gone again (kept in `source/old`): Virt Menu serves VNC itself now. Checked in a GNOME VM and under Wine. Untested on real Windows, with a real card, and with All Shot.

**2.6.0:** can send the VM's main screen over VNC (`vnc.c`), and tells how many monitors are on real graphics cards (`cards` in `picture.h`). Screens on a real card come before a simulated one. Checked in Linux VMs and under Wine. Untested on real Windows, with a real card, and with All Shot. VNC was not tested again after the `cards` change.

**2.5.2 (Linux only):** a busy desktop that misses one question no longer makes the helper forget where the screens stand, which put the mouse in wrong places. Tested in a GNOME VM as a test build, not yet with a real card.

**2.5.1 (Windows only):** a screen on which nothing moves gets its first picture right away, and screens that Windows lists but no graphics card reports
are copied too. The log lists all of Windows' screens. Untested on real Windows. All Shot was not tested with it yet.

**2.5.0:** says which monitor is the desktop's main one and can make another one that (`IN_MAIN`, `PIC_CAN_MAIN`). The change is untested on real Windows.
All Shot was not tested with it yet.

**2.4.1 (Windows only):** the mouse stays right when Windows moves its screens, for example after another main display is chosen.

**2.4.0:** the VM's virtual screen is one of the monitors, and the arrangement comes from the desktop's own settings (GNOME, KDE Plasma, Windows).
All Shot was not tested with it yet. Defender has not seen this Windows program yet.

**2.3.1 (Linux only):** `bootlog on` makes the whole start of a VM a text on the serial port. Windows stays at 2.3.0.

**2.3.0:** sends all monitors of a card at once (`split.c`, `PIC_CAN_ALL`), when Virt Menu asks for it. All Shot needs no change.
Defender has not seen this Windows program yet.

**2.2.0 (Linux only):** the picture's text console. There was no Windows 2.2.0.

**2.1.0:** the part `share` receives the computer's mouse and keyboard from Virt Menu, and copied text. All Shot needs no change.
Defender has not seen the Windows program yet.

**2.0.4 (Linux):** on a computer that is a VM itself and has a card `52:54:00:76:6d:NN`, `virtmenu-picture` is 10.213.79.0/24 with cards
`52:54:00:76:6e:NN`, because libvirt refuses the same network twice. The Windows helper only knows 10.213.77.0/24. All Shot does not know the new one yet.

## In the VM
| | Windows 11 | Ubuntu 26.04 |
|---|---|---|
| Install | `virtmenu-helper.exe install /quiet` (without `/quiet` it shows the result; asks for admin itself) | `sudo virtmenu-helper install` |
| Remove | Installed apps, or `virtmenu-helper.exe uninstall /quiet` | `sudo virtmenu-helper uninstall` |
| Program | `C:\Program Files\Virt Menu Helper\virtmenu-helper.exe` | `/usr/local/sbin/virtmenu-helper` |
| Service | `VirtMenuHelper` | `virtmenu-helper.service` |
| Log | `helper.log` next to the program | `journalctl -u virtmenu-helper` |

- The service runs two parts: `run` (live picture, mouse and keyboard) and `stills` (All Shot). They do not wait for each other.
- Installing removes All Shot's old helper (service, files, uninstall entry), also when its program is already gone.
  The same happens when the service starts.
- The newest version stays. Installing an older one over it changes nothing and still reports success.
- Uninstalling takes it away from both programs, so say that before you do it.

## All Shot's side
The link is unchanged: port 47900 + NN, `ALLSHOT1`, `SHOOT..1`, `struct msg`. It works on All Shot's own network and card
(`allshot`, 10.213.78.0/24, `52:54:00:61:73:NN`) and on Virt Menu's (`virtmenu-picture`, 10.213.77.0/24,
`52:54:00:76:6d:NN`). Either card is enough, so do not add a second one. Without Virt Menu, keep using yours.

New: answer `ALLSHOT1` with `ABOUT..1` instead of `SHOOT..1` to ask if the shared helper is there. It sends one text,
`VM-PICTURE-HELPER 2.0.1`, then the end. Older helpers close the line. No picture is taken.

**Do not ask the user to install anything when it answers.** Virt Menu does the same, see `answers()` in its `guest.py`.
The version is also in the program file itself: search the bytes for `VM-PICTURE-HELPER <n>.<n>.<n>`.

One difference to tell users: with Virt Menu's window open, this helper also passes mouse and keyboard on. All Shot
alone never sends any.

## Tested
- Wine: the released All Shot 1.1.0 helper is replaced; live picture and stills at the same time; newest version stays.
- Ubuntu 26.04 VM, one virtual monitor: the same, and stills from the kernel's display driver.
- Not tested: real Windows 11, several monitors, real graphics cards, Defender.

## 2.0.1
Ubuntu: if nothing in the VM gives the private card an address within 8 seconds, the helper does it itself. NetworkManager
can leave the added card off, and then nothing could reach the computer.

## 2.0.2 (Linux only)
- With several monitors in the VM, the mouse now lands where the window shows it. A desktop spreads our mouse over all of
  its monitors, so the helper measures where the shown one sits. The window can also choose the monitor.
- Still pictures did not change. All Shot can ship this file with its next version; there is no hurry.
- The Windows program is byte for byte the 2.0.1 one, because Defender accepts it. Leave it alone unless a fix needs it.
  `next-windows/capture.c` has the choice of monitor for the next Windows build.
- `source/BUILD.md` says how to compile it. Virt Menu's helper disc now has the source.
- Tested in an Ubuntu 26.04 VM with two test monitors: Sway stacked, side by side and scaled, KDE side by side.

## 2.0.3 (Linux only)
With NVIDIA's own driver, two graphics libraries say that they can use the card: NVIDIA's and Mesa's. The helper took the last one,
Mesa's, which cannot read NVIDIA's picture ("This card's picture format cannot be read"). Now it tries each until one has read
a picture. It also reads 16-bit pictures in linear and HDR brightness, and says a failure once instead of every second.
Tested in a VM with stand-ins for a working and a broken library. Not tested: a real NVIDIA card.
