# What All Shot needs from the shared helper

## Must have
1. **Still pictures of every monitor that is on**, not only the one Virt Menu shows: size, position on the
   desktop, name, BGRA rows. If a monitor cannot be copied, a short text that says why (shown to the user).
2. **At the same time as Virt Menu's live picture.** All Shot must not take Virt Menu's port or disturb its
   picture. Easiest: keep All Shot's link as a second connection made by the same helper (below).
3. **Works when Virt Menu is not installed on the host.** All Shot must be able to ship the helper, make the
   network and the card, and install it alone. If both hosts are installed, one card should be enough.
4. **Idle when not asked.** No copying until a picture is wanted; the answer should start within 3 seconds.
5. **Not a trusted source.** The host end checks every length and never waits forever.

## The link All Shot uses today (please keep it, then the host side needs no change)
- The helper connects out, over TCP, from a card with one of these addresses, NN = last byte:
  - `52:54:00:61:73:NN` -> 10.213.78.1 (libvirt network `allshot`)
  - `52:54:00:76:6d:NN` -> 10.213.77.1 (Virt Menu's `virtmenu-picture`)
- Port 47900 + NN. The host listens only while it wants pictures, so refused connections are normal. The helper
  tries every 0.7 s when it has such a card, and looks for a card every 3 s otherwise.
- Helper sends `ALLSHOT1`, host answers `SHOOT..1`, helper sends messages and a final END, then closes.
- Message: 96-byte little-endian header, then `size` bytes. See `link.h`; `host-end.py` is the reader.
- Limits on the host: 16 monitors, 16384 x 8192 pixels each, 1 GiB in all, text up to 400 bytes, 30 s.

`monitors.c` (Windows: desktop duplication, with GDI as fallback) and `linux.c` (DRM/KMS through EGL) do this now.

## Replacing All Shot's older helpers
- **Windows, 1.0.0 and 1.1.0 (what the user has):** service `AllShotHelper`, folder
  `C:\Program Files\All Shot Helper`, uninstall key
  `HKLM\Software\Microsoft\Windows\CurrentVersion\Uninstall\AllShotHelper`.
  Quiet removal: `"C:\Program Files\All Shot Helper\allshot-helper.exe" uninstall /quiet` (needs admin).
  Defender flagged this file as `Trojan:Win32/Sabsik.EN.D!ml`; `!ml` means a machine-learning guess, not a known
  sample. The user has allowed it, but it may still be quarantined: if the exe is missing, remove the
  service, key and folder directly.
- **Ubuntu:** `sudo allshot-helper uninstall`.
- The 1.2.0 rebuild below was never released, so nobody has it.

## From my unreleased rebuild (`user-session-rebuild/`), take what fits
- Differences from the flagged helper: no service, no self-copy, no system rights. Runs as the signed-in
  user with a tray icon, a log and a stop entry. Installed by an ordinary MSI (`windows.wxs`, built with `wixl`) with
  no custom actions, started from the Run key.
- What it costs: no pictures of the lock screen, sign-in screen or UAC prompts, and no input there. Virt Menu
  probably needs those, so a service may have to stay. An MSI can install a service by itself (`ServiceInstall`),
  which would still get rid of the self-copying installer.
- The exe is the same on every build (`--no-insert-timestamp`); wixl's MSI is not, so publish the hash of the
  shipped MSI.
- Tested under Wine only: install, start entry, pictures, clean uninstall after the helper was closed. Uninstalling
  while it runs left the exe in place under Wine; not checked on real Windows.
- I do not know which of these things set Defender off, and nothing here has been scanned by Defender.
- Setup window: shows the installer's SHA-256 and this check, to run in the VM before opening it:
  `Get-FileHash "$((Get-Volume -FileSystemLabel ALLSHOT).DriveLetter):\Windows 11 helper.msi"`
