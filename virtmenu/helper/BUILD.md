# Compiling the Virt Menu helper yourself

The helper is one small C program that runs inside a VM. It copies the VM's screen, and it plays back the mouse and the
keyboard. This folder has all of its source. Everything else it needs is part of the compiler packages named below.

You don't have to compile anything for Windows 10 and 11 or for Linux on Intel and AMD processors: the finished programs
are next to this folder on the helper disc. Compile it if you want to check or change it, or for a Linux system on which
the finished one does not start.

## Linux, inside the VM
Copy this folder from the disc to your home folder, open a terminal in the copy, and run:

    sudo apt install gcc libc6-dev linux-libc-dev libegl-dev libgles-dev libxrandr-dev libxcursor-dev libxext-dev    # Ubuntu and Debian
    sh build-here.sh
    sudo ./virtmenu-helper install

The script names the packages for Fedora and Arch if they are missing. The helper needs systemd to start by itself.

`build-linux.sh` makes the copy that Virt Menu ships. It uses Zig (`pip install ziglang`), so that the result also runs
on older systems.

## Windows
On Ubuntu:

    sudo apt install gcc-mingw-w64-x86-64
    sh build.sh virtmenu-helper.exe

The same source and compiler version always make the same file, so `sha256sum virtmenu-helper.exe` shows whether a copy
came from this source. The shipped one was made with Ubuntu 26.04's compiler.

In Windows itself, install [MSYS2](https://www.msys2.org), open its "MINGW64" window, and run `pacman -S mingw-w64-x86_64-gcc`,
then `sh build.sh virtmenu-helper.exe`. This way has not been tried yet.

Run the result and answer yes to the question about changes. A program that you compiled yourself is new to Windows, so
SmartScreen or Defender may ask about it.

## What is in which file
| File | Part |
|---|---|
| `picture.h` | The memory that the VM and the window share: pictures, pointer, input |
| `link.c` | The same over a private network, when memory cannot be shared |
| `split.c` | Sharing that memory out when all monitors are sent at once |
| `desk.c`, `desk.h` | Working out how the monitors of the VM stand when its desktop takes over the arrangement of the computer that shows it |
| `stills.c` | Still pictures for All Shot |
| `version.h`, `version.c` | The version, and finding it in a file |
| `share.c`, `share_linux.c`, `share_windows.c` | The computer's mouse and keyboard crossing over, and copied text |
| `linux.c` | Linux: screen copying (DRM, EGL), mouse and keyboard (uinput), service (systemd) |
| `plain.h` | Linux: pictures that lie in memory row by row, and their colours |
| `capture.c`, `stills_windows.c` | Windows: screen copying (desktop duplication), mouse and keyboard (SendInput) |
| `repeat_windows.c`, `repeat.h` | Windows: drawing the card's picture on the virtual screen when Windows does not duplicate it there |
| `show.c`, `show_windows.c`, `show_linux.c`, `show_card.c` | Showing pictures from the computer on this VM's monitors |
| `show_programs.c`, `show_programs_linux.h` | A window of its own for each of the computer's programs, in Windows and in Linux |
| `stay_on.h` | Keeps a Linux VM's screen on while it shows programs |
| `unseen.h` | What such a window shows where another one covers it |
| `jpeg.c`, `rfx.c` | Undoing films that come as JPEG pictures or in the format of Remote Desktop |
| `stb_image.h` | The JPEG decoder of Sean Barrett and others, version 2.34, unchanged and in the public domain (github.com/nothings/stb) |
| `far.c`, `far_linux.c`, `far_windows.c` | The encrypted line to another computer, see below |
| `drives.c`, `drives_linux.c`, `drives_windows.c` | Giving that computer the files of the person who is signed in here, and the bar and the question about it |
| `tools.c`, `tools_ids.h` | Windows: the jobs of Red Hat's guest tools, whose packages lie in the folder `tools`, and the window with the choice |
| `main.c` | Windows: installing, service, finding the shared memory |

## Other systems
It works on Windows and Linux only. It does **not** work on macOS or BSD. `picture.h`, `link.c` and `stills.c` could be
used there, but somebody would first have to write these parts for that system:

1. Copying the screen into a buffer of 32-bit BGRA pixels.
2. Reading where the mouse pointer is and what it looks like.
3. Moving the mouse and pressing keys.
4. Starting when the system starts, with the rights that these need.

## The encrypted line to another computer

`far.c` shows a computer's programs on a real computer over an ordinary network, so it needs TLS. All three ways of building get [Mbed TLS](https://github.com/Mbed-TLS/mbedtls) 3.6.6 (Apache 2.0) for that,
through `tls/build.sh`: it downloads the source once, checks its SHA-256, and builds only what `tls/config.h` names. The library becomes a part of the helper. Without a network, give the file by hand:
`sh tls/build.sh FOLDER mbedtls-3.6.6.tar.bz2`, and then set `TLS=FOLDER` for the build.

## The drives

`drives.c` speaks version 3 of SFTP, the protocol that `sshfs` uses on the other side, over an encrypted line of its own. Only the wish that virtual-virtman sends over the line for the windows opens it. The files are
opened by a process with the rights of the person who is signed in, never by the service. `drives_linux.c` and `drives_windows.c` hold what differs: opening, listing, links, and the places at the top, such as `Home`
and `C:`. Look only is decided here, at the top of each request that could change something.
