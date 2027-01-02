# virtual-virtman

It was called Virt Menu until version 1.101.0. **If you have Virt Menu, install this over it, and don't remove Virt Menu first.** Removing it takes the passthrough away from all VMs.

A virtual machine manager for Ubuntu 26.04, Fedora and openSUSE. It sets up GPU passthrough with one or several graphics cards from its menus.

To install it, download the files from **Releases** and follow [Install](virtmenu/README.md#install).
Everything the program does is described in [virtmenu/README.md](virtmenu/README.md).

## What is where

| Folder | What it holds |
| --- | --- |
| [virtmenu](virtmenu) | The source of virtual-virtman, with its tests and the scripts that build the DEB and RPM files. The source here is version 1.125.2. |
| [allshot](allshot) | The source of All Shot, which puts every monitor and VM into one picture. |
| [meshcentral-installer](meshcentral-installer) | Sets up a MeshCentral server behind nginx. MeshCentral is a separate open source program, which the installer downloads. |
| [find-slowdown](find-slowdown) | Watches a computer for a few minutes and writes down what slows it. |
| [changes](changes) | How the project grew: one folder for each piece of work, with its notes, patches, tests and pictures. It ends with version 1.71.0. |
| [LATER.md](LATER.md) | Ideas for later that are not started. |

The patches in `changes` are a record. The ones that were released are part of the source already, so they don't have to be applied again.
Compiled copies of the helper were left out of `changes`. A `SHA256SUMS` file there can still name them.

## Build

    sh virtmenu/build.sh .        # the DEB, needs genisoimage
    sh virtmenu/build-rpm.sh .    # the RPM

`virtmenu/build-drivers.sh` and `virtmenu/build-ai.sh` make the packages with the Windows drivers and the AI model.
The helper that runs inside the VMs is in `virtmenu/helper`, and [BUILD.md](virtmenu/helper/BUILD.md) tells how to compile it.

## Test

    cd virtmenu && python3 -m pytest tests

The tests need what the program itself needs, such as GTK 3 and libvirt for Python.
