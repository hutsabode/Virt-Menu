# Setup Recorder

Set up a fresh Ubuntu 26.04 the way you like it once, and get a script that does it again on the next one.

## Record

On the fresh install, before you change anything:

    sudo python3 setup-recorder.py start

Then set the computer up as usual, in terminals, in Settings, in App Center. Open a new terminal for commands, because those that are open already are not written down. Restarts are fine.
When everything is as you like it:

    sudo setup-recorder

This opens the menu. **3** shows what was recorded and lets you tick or untick every single thing. **5** makes the script and stops recording.
The script is `my-setup-….sh` in your home folder. Copy it to a USB stick.

Did you begin without it? Choose **2, Start late**. It works out from Ubuntu's logs what came after the installation. That's less exact: files that programs made can be among yours,
deleted files are only suggested, and .deb files that you deleted are missing.

## Use it on a brand new install

    sudo sh my-setup-….sh

It shows its parts, lets you switch each one off, and starts when you press Enter. `--yes` doesn't ask, `--list` only shows what it would do, `--help` has the rest.
What fails is listed at the end, and everything else goes on. It can be run again. Files that it replaces are kept in `/var/backups/my-setup`.
If the account has another name there, your files and desktop settings go to the account that calls sudo.

## Change the script

    sh my-setup-….sh --unpack folder        the lists are at the top of folder/setup.sh
    sudo setup-recorder pack folder new.sh  one file again

## What is recorded

Packages with their sources and keys, .deb files that you installed yourself, snaps, Flatpaks, removed programs, files you changed or added in /etc, /usr, /opt, /srv and your home folder,
desktop settings, services, accounts and groups, default programs, time zone, name, and lines for drives.

It compares the computer before and after, and doesn't play back clicks. Commands are written down too. Those that may have done something the comparison can't see are named, and go into the script when you tick them.

## What isn't, unless you tick it

- Passwords, private keys, Wi-Fi and other sign-ins. They are recognized by place and wording, so look through the list before you give the script to others.
- Browser profiles, your own documents and downloads, and files above 200 MB.
- Virt Menu's settings in /etc/virtmenu. Its own settings backup is better for those.

Disks of virtual machines and other drives are never in it.

## The installation itself

Recording begins after Ubuntu's installer. Menu item 7 saves the answers you gave to the installer as `autoinstall.yaml`, which the installer can take again.
**An installation with that file erases the drive named in it, and may not ask first.** Read it before you use it.

## Tested

On 30 December 2026 in containers with Ubuntu 26.04 and systemd: a setup of 28 commands was recorded on one and repeated on another, and a new comparison there found the same things.
Also: another user name, a changed script, a second run, a damaged file, a late start, a package source of another company.
Snaps were tested with a stand-in for snapd, and Flatpak only as far as its sources. Not tested: a real computer with a full desktop, real snaps, installing a Flatpak, menu item 7 with a real installer's answers.
