# Compiling the Virt Menu helper yourself

The helper is one small C program that runs inside a VM. It copies the VM's screen, and it plays back the mouse and the
keyboard. This folder has all of its source. Everything else it needs is part of the compiler packages named below.

You don't have to compile anything for Windows 10 and 11 or for Linux on Intel and AMD processors: the finished programs
are next to this folder on the helper disc. Compile it if you want to check or change it, or for a Linux system on which
the finished one does not start.

## Linux, inside the VM
Copy this folder from the disc to your home folder, open a terminal in the copy, and run:

    sudo apt install gcc libc6-dev linux-libc-dev libegl-dev libgles-dev libxrandr-dev libxcursor-dev    # Ubuntu and Debian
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
| `capture.c`, `stills_windows.c` | Windows: screen copying (desktop duplication), mouse and keyboard (SendInput) |
| `repeat_windows.c`, `repeat.h` | Windows: drawing the card's picture on the virtual screen when Windows does not duplicate it there |
| `tools.c`, `tools_ids.h` | Windows: the jobs of Red Hat's guest tools, whose packages lie in the folder `tools`, and the window with the choice |
| `main.c` | Windows: installing, service, finding the shared memory |

## Other systems
It works on Windows and Linux only. It does **not** work on macOS or BSD. `picture.h`, `link.c` and `stills.c` could be
used there, but somebody would first have to write these parts for that system:

1. Copying the screen into a buffer of 32-bit BGRA pixels.
2. Reading where the mouse pointer is and what it looks like.
3. Moving the mouse and pressing keys.
4. Starting when the system starts, with the rights that these need.
